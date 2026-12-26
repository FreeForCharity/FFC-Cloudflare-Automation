"""Unit tests for 706's input-resolution step and its job wiring.

706 is the only workflow in the repo that captures a live third-party site AND
writes the result into another repository, so three properties are pinned here
rather than left to review.

1. Every input that becomes a network call, a filesystem path, or published
   markup is validated in `resolve` before any of it is used. The natural way
   to type several of these is wrong in a way that fails late and unhelpfully.

2. The offline self-tests of every script the workflow runs gate every later
   job. A
   classification regression must stop the run before it touches a real
   charity's website, not after.

3. Only `deliver` is gated, and only `deliver` writes. If the gate ever drifts
   onto `convert`, a read-only dry conversion starts requiring a human; if it
   ever drifts OFF `deliver`, an unapproved run opens a PR on another repo.
   Both are silent until someone notices.
"""

from __future__ import annotations

import ast
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_extract import (
    WORKFLOWS,
    child_env,
    find_step,
    forward_slashes,
    load_workflow,
    step_run,
)
from wf_report import harden_report_streams

HARNESS_DIR = pathlib.Path(__file__).resolve().parent / "harness"
REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
WORKFLOW = "706-website-wordpress-to-pages.yml"


def run_resolve(**env_overrides: str) -> tuple[subprocess.CompletedProcess, str]:
    """Run the 'Resolve inputs' step. Returns (proc, GITHUB_OUTPUT contents)."""
    script = step_run(WORKFLOW, "resolve", "Resolve inputs")
    with tempfile.TemporaryDirectory() as td:
        tdp = pathlib.Path(td)
        outputs = tdp / "output.txt"
        outputs.touch()
        env = child_env(
            HARNESS_DIR,
            GITHUB_OUTPUT=str(outputs),
            HOME=str(tdp),
            INPUT_DOMAIN="example.org",
            INPUT_REPO="FFC-EX-example.org",
            INPUT_EMAIL="",
            INPUT_MODE="",
            INPUT_MAX="",
            INPUT_DELAY="",
            INPUT_POSTS="",
            INPUT_IGNORE="",
            INPUT_PUBLISH="",
            INPUT_MINPCT="",
            # A real workflow_dispatch always SETS every input to its
            # default, so the empty string is the production shape —
            # and setting them here means an inherited INPUT_REUSE_RUN
            # from the surrounding shell cannot quietly turn these
            # tests into tests of a reuse dispatch.
            INPUT_REUSE_RUN="",
            INPUT_REUSE_MAX_AGE="",
            # Same reason as the two above, and it was missing: the step reads
            # `${INPUT_MAX_PDF_MB:-90}`, so an inherited value from the
            # surrounding shell would silently become this suite's subject.
            INPUT_MAX_PDF_MB="",
        )
        env.update(env_overrides)
        proc = subprocess.run(
            ["bash", "-c", script],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )
        return proc, outputs.read_text(encoding="utf-8")


# --- domain -----------------------------------------------------------------


def test_pasted_url_is_normalized_not_refused():
    """An operator pastes what the browser shows. Threaded into the REST
    candidates unchanged it becomes `https://https://example.org//wp-json/`,
    which fails several hundred lines later as a DNS error naming nothing
    useful."""
    proc, outputs = run_resolve(INPUT_DOMAIN="https://WWW.Example.org/about/")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "domain=example.org" in outputs, outputs


def test_empty_domain_refuses_rather_than_guessing():
    proc, _ = run_resolve(INPUT_DOMAIN="")
    assert proc.returncode != 0, proc.stdout
    assert "domain is required" in proc.stdout, proc.stdout


def test_shell_metacharacters_in_domain_are_refused():
    proc, _ = run_resolve(INPUT_DOMAIN="example.org;curl evil.test")
    assert proc.returncode != 0, proc.stdout
    assert "not a bare hostname" in proc.stdout, proc.stdout


def test_bare_hostname_without_a_dot_is_refused():
    proc, _ = run_resolve(INPUT_DOMAIN="localhost")
    assert proc.returncode != 0, proc.stdout


# --- target repo ------------------------------------------------------------


def test_target_repo_is_required():
    """Not derivable from `domain`: the destination repo is routinely named for
    a NEW short domain that serves nothing, so deriving either from the other
    picks the wrong one — which is exactly how a green run can capture the
    wrong website."""
    proc, _ = run_resolve(INPUT_REPO="")
    assert proc.returncode != 0, proc.stdout
    assert "target_repo is required" in proc.stdout, proc.stdout


def test_target_repo_accepts_an_owner_prefix_and_a_url():
    proc, outputs = run_resolve(INPUT_REPO="https://github.com/FreeForCharity/FFC-EX-a.org")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "repo=FFC-EX-a.org" in outputs, outputs


def test_target_repo_refuses_a_path_traversal():
    """The value is interpolated into a checkout `path:` and a `gh --repo`
    argument."""
    proc, _ = run_resolve(INPUT_REPO="../../etc")
    assert proc.returncode != 0, proc.stdout
    assert "not a bare repository name" in proc.stdout, proc.stdout


def test_target_repo_refuses_a_foreign_owner():
    """`someone-else/repo` must not survive: the CBM PAT is org-wide, so a
    delivery to an unintended owner would actually succeed."""
    proc, _ = run_resolve(INPUT_REPO="attacker/evil-repo")
    assert proc.returncode != 0, proc.stdout
    assert "not a bare repository name" in proc.stdout, proc.stdout


# --- contact email ----------------------------------------------------------


def test_contact_email_is_validated_when_supplied():
    """This becomes the charity's only contact channel in published markup. A
    typo does not degrade the page — it silently ends every conversation, and
    nothing downstream would ever notice."""
    proc, _ = run_resolve(INPUT_EMAIL="info@example")
    assert proc.returncode != 0, proc.stdout
    assert "not a plausible address" in proc.stdout, proc.stdout


def test_contact_email_accepts_a_normal_address():
    proc, outputs = run_resolve(INPUT_EMAIL="info@viewpointministriesinternational.org")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "email=info@viewpointministriesinternational.org" in outputs, outputs


def test_contact_email_may_be_empty():
    """Only sites that actually have forms need one; the convert job counts the
    forms first and fails there if it finds any without an address."""
    proc, outputs = run_resolve(INPUT_EMAIL="")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "email=" in outputs, outputs


# --- mode and numeric inputs ------------------------------------------------


def test_mode_defaults_to_convert():
    """The default must be the non-writing mode: a mis-set default here means
    a run someone launched to LOOK at a site opens a PR on another repo."""
    proc, outputs = run_resolve(INPUT_MODE="")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "mode=convert" in outputs, outputs


def test_unknown_mode_is_refused():
    proc, _ = run_resolve(INPUT_MODE="publish")
    assert proc.returncode != 0, proc.stdout
    assert "is not one of" in proc.stdout, proc.stdout


def test_non_numeric_max_items_is_refused():
    """parseInt('abc') is NaN and parseInt('12abc') is 12; both reach a fetch
    loop as a silently wrong bound rather than as an error."""
    proc, _ = run_resolve(INPUT_MAX="12abc")
    assert proc.returncode != 0, proc.stdout
    assert "must be a whole number" in proc.stdout, proc.stdout


def test_zero_max_items_is_refused():
    proc, _ = run_resolve(INPUT_MAX="0")
    assert proc.returncode != 0, proc.stdout


def test_absurd_delay_is_refused():
    """A delay large enough to outlive the job timeout produces a run that
    fails on time rather than on anything diagnostic."""
    proc, _ = run_resolve(INPUT_DELAY="999999")
    assert proc.returncode != 0, proc.stdout


def test_numeric_defaults_are_applied():
    proc, outputs = run_resolve(INPUT_MAX="", INPUT_DELAY="", INPUT_POSTS="")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "max=800" in outputs, outputs
    assert "delay=250" in outputs, outputs
    assert "posts=true" in outputs, outputs


# --- ignore hosts -----------------------------------------------------------


def test_ignore_hosts_reject_a_comma_typo():
    """`a,org` parses as two entries that match nothing. An ignore list that
    matches nothing fails silently: the run goes on reporting the failures the
    list was added to drop, which reads as "the fix did not work"."""
    proc, _ = run_resolve(INPUT_IGNORE="a,org")
    assert proc.returncode != 0, proc.stdout
    assert "not a bare hostname" in proc.stdout, proc.stdout


def test_ignore_hosts_normalize_and_dedupe():
    proc, outputs = run_resolve(INPUT_IGNORE="A.org,,www.a.org,b.org,")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "ignore_hosts=a.org,b.org" in outputs, outputs


# --- extra_hosts: folding a charity's subdomains into one repo ---------------


def test_extra_hosts_is_optional_and_defaults_to_no_mounts():
    """A single-hostname site must be completely unaffected. Asserted on the
    OUTPUT rather than the exit code: an unset input that aborted the step under
    `set -u` would also be caught by every other test here, but a silently empty
    mount list that still reported success would not."""
    proc, outputs = run_resolve()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "mount_count=0" in outputs, outputs
    assert "mounts=\n" in outputs or outputs.rstrip().endswith("mounts="), outputs


def test_extra_hosts_parses_into_host_equals_mount_pairs():
    proc, outputs = run_resolve(
        INPUT_EXTRA_HOSTS="school.example.org => /school\npublications.example.org => publications"
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "mounts=school.example.org=school publications.example.org=publications" in outputs, outputs
    assert "mount_count=2" in outputs, outputs


def test_extra_hosts_refuses_the_apex_domain():
    """Mounting the apex would capture the same site twice, the second time into
    a subdirectory, and the completeness gate would pass for both."""
    proc, _ = run_resolve(INPUT_EXTRA_HOSTS="example.org => /main")
    assert proc.returncode != 0, proc.stdout
    assert "apex domain" in proc.stdout + proc.stderr, proc.stdout + proc.stderr


def test_extra_hosts_refuses_an_empty_mount():
    """An empty mount silently merges a subdomain INTO the apex's routes, where
    it collides slug for slug — the expensive failure this validation exists
    for, and the one that looks like a successful run."""
    proc, _ = run_resolve(INPUT_EXTRA_HOSTS="school.example.org => /")
    assert proc.returncode != 0, proc.stdout
    assert "collide" in proc.stdout + proc.stderr, proc.stdout + proc.stderr


def test_extra_hosts_refuses_a_mount_with_a_space():
    """`resolve` flattens the parser's output with a whitespace-delimited awk,
    so a mount containing a space is TRUNCATED at that space rather than
    rejected — the charity's pages land at a URL nobody typed and every gate in
    the run still passes. Asserted end to end through the step, not just in the
    parser's own self-test, because the truncation lives in the step."""
    proc, outputs = run_resolve(INPUT_EXTRA_HOSTS="school.example.org => /school catalog")
    assert proc.returncode != 0, proc.stdout
    both = proc.stdout + proc.stderr
    assert "kebab-case" in both, both
    # The failure mode this guards against, stated as an assertion: the step
    # must not have emitted the truncated mount as if it were the real one.
    assert "school.example.org=school " not in outputs, outputs


def test_extra_hosts_refuses_overlapping_mounts():
    proc, _ = run_resolve(
        INPUT_EXTRA_HOSTS="a.example.org => /x\nb.example.org => /x/y"
    )
    assert proc.returncode != 0, proc.stdout
    assert "overlaps" in proc.stdout + proc.stderr, proc.stdout + proc.stderr


def test_extra_hosts_validation_happens_before_any_network_work():
    """`resolve` reaches no live site. Validating here is what keeps a typo from
    costing a 15-minute crawl AND a human approval before it is noticed."""
    resolve_job = load_workflow(WORKFLOW)["jobs"]["resolve"]
    assert "environment" not in resolve_job, resolve_job
    script = step_run(WORKFLOW, "resolve", "Resolve inputs")
    assert "parse-host-mounts.mjs" in script, script


def test_the_capture_step_mounts_each_extra_host():
    """Each host is captured with its own `--mount`, and gated on its OWN
    completeness report: an aggregate across hosts would let a 40% capture of a
    110-page subdomain hide behind a complete apex."""
    run = step_run(WORKFLOW, "convert", "Capture the live WordPress site")
    assert "--mount" in run, run
    assert "capture_one" in run, run
    # The apex is captured unmounted, at the root.
    assert 'capture_one "$DOMAIN" "" "apex"' in run, run
    # Every host runs the same assessment, inside the function.
    assert run.count("assess-capture-completeness.mjs") == 1, run


def test_convert_has_time_to_finish_a_polite_multi_host_crawl():
    """`timeout-minutes: 90` cut a healthy crawl in half. Measured on run
    35659542248, three hostnames at delay_ms=2000: apex 40 min (1 of 1),
    school 36 min (111 of 111), then the axe fell 14 minutes into
    publications. Nothing was wrong — the run simply ran out of clock.

    The failure mode is what makes this worth a test rather than a bigger
    number. A `timeout-minutes` expiry reports as **cancelled**, not failed,
    so it looks like a human pressed the button; it took a full re-read of
    the log to establish the crawl had been healthy throughout.

    And the slowness is deliberate. Crawling this charity's apex at the 250ms
    default knocked its two subdomains offline twice, so `delay_ms` has to
    stay high — the timeout must accommodate the politeness, not cap it.

    Bounded at both ends on purpose, and the lower bound is 240 rather than
    the ~3h projection because only two of the three hosts have been timed.
    apex (40 min) and school (36 min) are measured, so 76 minutes of the
    total is known. publications is the one that has never finished at this
    delay, and it is the largest by every axis that costs time: 246 pages
    against school's 111, ~500 MB of EdGuide PDFs to fetch, and Ghostscript
    now actually processing them at max_pdf_mb=20. Its plausible range runs
    to ~150 minutes, which puts the three-host total near 226 — so a bound
    set at the projection itself would sit *below* outcomes this run can
    legitimately produce, and would fail a good crawl exactly as 90 did.
    240 is the projection plus the margin the unmeasured term deserves;
    re-measure publications and this can tighten.

    The upper bound is GitHub's 360-minute hard cap for hosted runners: at
    or above it the value stops being a backstop against a stuck job at
    all, because the platform kills the job first either way."""
    convert = load_workflow(WORKFLOW)["jobs"]["convert"]
    timeout = convert.get("timeout-minutes")
    assert isinstance(timeout, int), convert
    assert timeout >= 240, timeout
    assert timeout < 360, timeout


def test_ghostscript_is_installed_before_the_capture_that_needs_it():
    """#1348 shipped the PDF downsampling pass assuming `gs` was on the runner.
    Run 35634361425 measured that it is not:

        [asset] ghostscript (gs) is not installed, so oversized PDFs ship as
        captured. Install it before the capture step to downsample them.
        [capture] 4 oversized PDF(s) shipped as captured because ghostscript
        was not available. This is NOT a judgement that they were already
        optimal: nothing tried.

    The pass degraded exactly as it was built to — it said so, and the
    publishable-size gate then refused the tree and named all four files. That
    is the good failure mode, and it still bought nothing: those four are
    507.7 MB of a charity's own magazines that no `git push` will take.

    Ordering is the assertion. An install placed after the capture is a
    no-op that looks like a fix, and nothing in the run's output would say so
    — the capture would go on reporting `pdfsSkippedNoEncoder` while a green
    `gs --version` scrolled past underneath it."""
    convert = load_workflow(WORKFLOW)["jobs"]["convert"]["steps"]
    names = [s.get("name", "") for s in convert]
    gs = [i for i, n in enumerate(names) if "Ghostscript" in n]
    capture = names.index("Capture the live WordPress site")
    assert gs, names
    assert gs[0] < capture, (gs, capture, names)

    run = convert[gs[0]]["run"]
    assert "apt-get install" in run and "ghostscript" in run, run
    # `apt-get update` first: the runner image ships no package lists, so a
    # bare install 404s on every mirror path.
    assert run.index("apt-get update") < run.index("apt-get install"), run
    # And prove the binary exists rather than trusting apt's exit code — a
    # renamed or dropped package then fails HERE, in seconds, instead of
    # 20 minutes later as one line in a capture log.
    assert "gs --version" in run, run


def test_each_host_starts_from_no_report_so_a_stale_one_cannot_be_assessed():
    """Every host writes the SAME report path, so it must be cleared before
    each capture — otherwise a host that dies before writing one is assessed
    against the PREVIOUS host's report, and passes.

    Measured, run 35622301582: school.newheightseducation.org became
    unreachable, its capture aborted at `REST API is not usable` before
    writing anything, and the apex's report from twelve minutes earlier was
    still on disk. The gate read that and reported `Captured 1 of 1 inventory
    entries (100.0%)` for a host that fetched nothing at all — byte-identical
    to the apex's summary, down to the apex's own asset-failure counts and its
    `www.newheightseducation.org` unlocalized host. Had the third host not
    hard-failed, the run would have delivered a site missing all 110 of that
    subdomain's pages while reporting three green hosts.

    The `[ ! -f "$report" ]` branch was written for exactly this case and
    could not fire, because the file existed. A guard that cannot observe the
    state it guards is not a weaker guard, it is an absent one.

    Ordering carries the whole assertion. An `rm -f` placed after the capture
    would delete the very report the gate is about to read, turning a silent
    false pass into a loud false failure — the opposite defect, equally wrong."""
    run = step_run(WORKFLOW, "convert", "Capture the live WordPress site")
    assert 'rm -f "$report"' in run, run
    removed = run.index('rm -f "$report"')
    captured = run.index('node scripts/capture-wordpress-api.mjs "${args[@]}" || rc=$?')
    assessed = run.index("assess-capture-completeness.mjs")
    assert removed < captured < assessed, (removed, captured, assessed)
    # ...and INSIDE capture_one, so it runs once per host rather than once for
    # the whole step. Cleared only at the top, the second host inherits the
    # first host's report exactly as before.
    body = run.split("capture_one() {", 1)[1].split("\n}", 1)[0]
    assert 'rm -f "$report"' in body, body


def test_the_per_host_report_is_labelled_by_HOST_not_by_MOUNT():
    """`label` is interpolated into a filename. A mount is a URL path and may
    legally nest (`/school/spring-2026`), so labelling by mount turns the `cp`
    destination into a path whose directory does not exist: the capture
    succeeds and the run dies copying the report it was meant to preserve —
    after the 15-minute crawl, which is the most expensive place in this
    pipeline to lose. A hostname cannot contain a `/` (isHostname)."""
    run = step_run(WORKFLOW, "convert", "Capture the live WordPress site")
    assert 'capture_one "$host" "$mount" "$host"' in run, run
    assert 'capture_one "$host" "$mount" "$mount"' not in run, run
    # And the reason the assertion above matters: the label reaches a filename.
    assert 'wp-capture-report.${label}.json' in run, run


# --- error handling: the step's declared mode must stay its mode -----------


def test_no_step_toggles_errexit_mid_script():
    """`set +e … set -e` does not restore — it ASSERTS. In a step that declares
    `set -uo pipefail` (no errexit, deliberately, so every failure reports a
    named ::error:: instead of dying silently at whichever line failed first),
    the pair turns errexit ON for the remainder of the step. Measured: off
    before the first call, ON after it.

    Two of 706's steps had it, in both cases in a loop, so the mode flipped on
    the first iteration and stayed flipped. `cmd || rc=$?` captures the same
    status and touches no option — verified identical under both modes."""
    wf = load_workflow(WORKFLOW)
    offenders = []
    for job_id, job in wf["jobs"].items():
        for step in job.get("steps", []) or []:
            run = step.get("run") or ""
            for i, line in enumerate(run.splitlines(), 1):
                if line.strip() in ("set +e", "set -e"):
                    offenders.append(f"{job_id}/{step.get('name', '?')}:{i} {line.strip()}")
    assert not offenders, offenders


def test_the_capture_captures_its_exit_code_without_disabling_errexit():
    run = step_run(WORKFLOW, "convert", "Capture the live WordPress site")
    assert 'node scripts/capture-wordpress-api.mjs "${args[@]}" || rc=$?' in run, run
    assert "local rc=0" in run, run


def test_the_per_host_report_copy_is_guarded_explicitly():
    """errexit never covered this `cp`, even while it was (accidentally) on:
    `capture_one` is always invoked as `capture_one … || exit 1`, and a tested
    context suspends errexit inside the function body too. Measured: a failing
    untested `cp` let the function return 0.

    It is not a cosmetic file. `verify-reused-capture.mjs` reads the per-host
    reports to decide which hosts a reused capture may publish and where, so a
    silently missing one turns into a refusal — or worse, a wrong publish — in
    a later run that has no way to know why."""
    run = step_run(WORKFLOW, "convert", "Capture the live WordPress site")
    assert 'wp-capture-report.${label}.json" || {' in run, run
    # And the guard must actually stop the host, not just narrate.
    # Taken line by line to the closing brace. `split("}")` is wrong here and
    # fails in the flattering direction: the guard's own message contains
    # `${label}`, so it cuts mid-string and reports the guard as empty.
    tail = run.split('wp-capture-report.${label}.json" || {', 1)[1].splitlines()
    body = []
    for line in tail:
        if line.strip() == "}":
            break
        body.append(line)
    else:
        raise AssertionError("the report-copy guard has no closing brace")
    copy_guard = "\n".join(body)
    assert "::error::" in copy_guard, copy_guard
    assert "return 1" in copy_guard, copy_guard


# --- reuse_capture_from_run: not crawling a charity twice for one result ----


def test_reuse_is_off_by_default():
    """Every existing dispatch must be completely unaffected. Asserted on the
    OUTPUT, because an input that silently defaulted to something truthy would
    skip the crawl and publish an artifact from a run nobody named."""
    proc, outputs = run_resolve()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "reuse_run=\n" in outputs or outputs.rstrip().endswith("reuse_run="), outputs


def test_reuse_run_id_must_be_numeric():
    """A run id reaches `gh run download` and an artifact name. Refused here,
    in the job that reaches no network, so a typo costs seconds rather than a
    job that has already installed a native module."""
    proc, _ = run_resolve(INPUT_REUSE_RUN="not-a-run")
    assert proc.returncode != 0, proc.stdout
    assert "numeric run id" in proc.stdout + proc.stderr, proc.stdout + proc.stderr


def test_a_numeric_reuse_run_id_is_published_for_the_convert_job():
    proc, outputs = run_resolve(INPUT_REUSE_RUN=" 35571249633 ")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "reuse_run=35571249633" in outputs, outputs


def test_reuse_max_age_defaults_and_refuses_junk():
    """The age limit is the only check standing between a reused capture and a
    site that has changed since, so it may not silently fall back to 'no limit'
    when it is mistyped."""
    proc, outputs = run_resolve()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "reuse_max_age_hours=168" in outputs, outputs
    for bad in ("0", "-5", "lots"):
        proc, _ = run_resolve(INPUT_REUSE_MAX_AGE=bad)
        assert proc.returncode != 0, (bad, proc.stdout)
        assert "reuse_max_age_hours" in proc.stdout + proc.stderr, proc.stdout + proc.stderr


def test_the_crawl_and_the_reuse_are_exact_complements():
    """The load-bearing property. If both steps could run, the crawl would
    overwrite the very capture the reuse was meant to preserve and the run
    would still report success; if neither could, the job would proceed with an
    empty capture directory. Asserted as literal, opposite conditions on the
    same expression rather than as 'both mention reuse_run'."""
    convert = load_workflow(WORKFLOW)["jobs"]["convert"]
    by_name = {s.get("name", ""): s for s in convert["steps"]}
    crawl = by_name["Capture the live WordPress site"]
    reuse = by_name["Reuse the capture from an earlier run"]
    assert crawl["if"] == "needs.resolve.outputs.reuse_run == ''", crawl["if"]
    assert reuse["if"] == "needs.resolve.outputs.reuse_run != ''", reuse["if"]


def test_convert_keeps_contents_read_when_it_gains_actions_read():
    """A job-level `permissions` block REPLACES the workflow-level one rather
    than extending it, so adding `actions: read` for the artifact download
    without restating `contents: read` breaks the checkout — which reads as a
    checkout problem, not as a permissions one."""
    convert = load_workflow(WORKFLOW)["jobs"]["convert"]
    assert convert["permissions"]["actions"] == "read", convert["permissions"]
    assert convert["permissions"]["contents"] == "read", convert["permissions"]


def test_reuse_refuses_a_run_of_a_different_workflow():
    """A run id from another workflow would otherwise fail later at 'no
    artifact named wp-capture-<id>', which reads as an expired artifact rather
    than as the wrong run. The literal path is asserted against this file's own
    name so a rename cannot leave the check pointing at nothing."""
    run = step_run(WORKFLOW, "convert", "Reuse the capture from an earlier run")
    assert f"self='.github/workflows/{WORKFLOW}'" in run, run


def test_reuse_reapplies_this_runs_completeness_threshold():
    """Inheriting the source run's gate would mean `min_capture_percent` stops
    meaning anything the moment a capture is reused: a capture that passed at
    90% would satisfy a dispatch asking for 98%."""
    run = step_run(WORKFLOW, "convert", "Reuse the capture from an earlier run")
    assert "assess-capture-completeness.mjs" in run, run
    assert '--min-percent "$MIN_PERCENT"' in run, run


def test_reuse_counts_what_it_assessed_against_what_it_expected():
    """A per-item success log is not evidence of completeness: a file with no
    trailing newline loses its last line to `read`, and every line that DID run
    prints a pass. The count is the only thing that can see the missing one."""
    run = step_run(WORKFLOW, "convert", "Reuse the capture from an earlier run")
    assert "assessed=$((assessed + 1))" in run, run
    assert "expected=$((MOUNT_COUNT + 1))" in run, run
    assert '[ "$assessed" -ne "$expected" ]' in run, run


def test_reuse_verifies_the_artifact_before_anything_reads_it():
    """Domain, host set, mounts and age are checked against THIS dispatch. Every
    later gate in this workflow asks whether the tree is a coherent site, and
    none asks whether it is the site that was asked for."""
    run = step_run(WORKFLOW, "convert", "Reuse the capture from an earlier run")
    assert "verify-reused-capture.mjs" in run, run
    assert '--domain "$DOMAIN"' in run, run
    assert '--mounts "$MOUNTS"' in run, run
    assert '--max-age-hours "$MAX_AGE"' in run, run


def test_reuse_reads_the_verifier_exit_code_without_a_pipe():
    """Ledger L50. The verifier's whole contract is its exit code; reading it
    through a pipe reports the reader's status and turns a refusal into a pass."""
    run = step_run(WORKFLOW, "convert", "Reuse the capture from an earlier run")
    assert 'rc=$?' in run, run
    assert 'verify-reused-capture.mjs' in run, run
    # The verifier's stdout goes to a FILE, never into another command.
    assert '> "$reports"' in run, run
    assert "verify-reused-capture.mjs |" not in run.replace("\n", " "), run


def test_a_reused_capture_is_re_uploaded_under_THIS_runs_id():
    """`deliver` downloads `wp-capture-<this run's id>`. The upload step is
    therefore unconditional: make it skip on a reused capture and the handoff
    breaks for exactly the dispatch capture reuse exists to serve — a retried
    `deliver` — and it breaks AFTER the approval has been spent."""
    convert = load_workflow(WORKFLOW)["jobs"]["convert"]
    upload = next(
        s for s in convert["steps"] if "Upload the neutralized capture" in s.get("name", "")
    )
    assert upload["with"]["name"] == "wp-capture-${{ github.run_id }}", upload["with"]
    # It may be conditioned on a capture EXISTING, never on how this run was
    # dispatched: skipping the upload on a reused capture breaks the handoff
    # for the retried `deliver` that capture reuse exists to serve.
    assert "reuse_run" not in (upload.get("if") or ""), upload.get("if")


def test_the_capture_is_uploaded_even_when_a_LATER_step_fails():
    """The measured cost of getting this wrong, on run 35571249633: three
    hostnames crawled for 36m32s, all three past their completeness gates, then
    `Convert the capture into real app routes` failed — and because the upload
    sat after it, the whole capture was discarded and the retry had to crawl
    again. The failure a reuse is FOR is a failure after the capture, so an
    artifact that only survives a green run cannot serve one."""
    convert = load_workflow(WORKFLOW)["jobs"]["convert"]
    upload = next(
        s for s in convert["steps"] if "Upload the neutralized capture" in s.get("name", "")
    )
    cond = upload.get("if") or ""
    assert "cancelled()" in cond, cond
    # Conditioned on a capture existing, so a run that never captured does not
    # add a second red step on top of the real failure.
    assert "steps.capture.outcome" in cond, cond
    assert "steps.reuse.outcome" in cond, cond
    # `outcome`, not `conclusion`: they differ exactly when a step failed,
    # which is the case being handled.
    assert "conclusion" not in cond, cond
    ids = {s.get("id") for s in convert["steps"]}
    assert {"capture", "reuse"} <= ids, ids


def test_reuse_does_not_require_the_SOURCE_run_to_have_succeeded():
    """The capture worth reusing usually belongs to a run that FAILED after the
    crawl. A check on the source run's conclusion would refuse exactly the runs
    this input exists for."""
    run = step_run(WORKFLOW, "convert", "Reuse the capture from an earlier run")
    # Asserted on what the step QUERIES, not on the word "success" appearing
    # anywhere: a prose comment in this step legitimately contains it, and a
    # bare substring assert failed on that comment rather than on any check.
    code = "\n".join(l for l in run.splitlines() if not l.lstrip().startswith("#"))
    assert ".conclusion" not in code, code
    assert ".status" not in code, code


def test_verify_reused_capture_is_self_tested_in_the_gate():
    gate = step_run(WORKFLOW, "resolve", "Offline self-tests (gate every later job)")
    assert "verify-reused-capture.mjs --self-test" in gate, gate


def test_the_summary_says_when_a_capture_was_reused():
    """An approval is only meaningful if the approver can see what they are
    approving, and a reused capture describes the site at an earlier moment.
    The run log that says so is fifteen steps above the gate."""
    run = step_run(WORKFLOW, "convert", "Report what would be written")
    assert "REUSE_RUN" in run, run
    assert "REUSED" in run, run


def test_parse_host_mounts_is_self_tested_in_the_gate():
    gate = step_run(WORKFLOW, "resolve", "Offline self-tests (gate every later job)")
    assert "parse-host-mounts.mjs --self-test" in gate, gate


# --- job wiring -------------------------------------------------------------


def test_self_tests_gate_every_later_job():
    """Every script this workflow runs decides either what gets fetched from a
    live site or what gets written into published markup. The gate lives in
    `resolve`, which both other jobs need, so a regression cannot reach the
    network.

    The population is DERIVED from the workflow, not listed here. An earlier
    version named four scripts in a tuple; a fifth was added to `convert` and
    the test went on passing, because a hardcoded list can only check the
    scripts someone remembered to add to it. The question worth asking is
    "is anything this workflow runs ungated?", and only the workflow knows the
    left-hand side of that.
    """
    run = step_run(WORKFLOW, "resolve", "Offline self-tests (gate every later job)")
    gated = set(re.findall(r"scripts/([\w.-]+\.mjs) --self-test", run))
    invoked = set(re.findall(r"scripts/([\w.-]+\.mjs)", (WORKFLOWS / WORKFLOW).read_text(encoding="utf-8")))

    ungated = invoked - gated
    assert not ungated, f"invoked but not self-test gated: {sorted(ungated)}"
    # A derived population can collapse to zero if the extraction breaks, and an
    # empty set satisfies the assertion above vacuously — which is the same
    # failure the hardcoded tuple had, just harder to see. Floor it.
    assert len(gated) >= 5, f"only {len(gated)} script(s) gated: {sorted(gated)}"

    wf = load_workflow(WORKFLOW)
    assert wf["jobs"]["convert"]["needs"] == "resolve", wf["jobs"]["convert"].get("needs")
    assert "resolve" in wf["jobs"]["deliver"]["needs"], wf["jobs"]["deliver"].get("needs")


def test_the_self_containment_gate_probes_the_source_site():
    """A same-origin 404 is only a clone defect if the SOURCE still serves the
    file. The first delivery of this workflow failed all 120 pages on
    `/dist/widgets.css?v=2110` and `/cdn-cgi/rum?` — a leftover WordPress.com
    reference and a Cloudflare beacon endpoint, neither of which exists on the
    origin, so no capture could ever mirror them.

    `--no-source-probe` restores the old always-fatal behaviour, so its presence
    here would silently reinstate the failure this fixes.
    """
    run = step_run(WORKFLOW, "convert", "Gate - the export must be self-contained")
    assert "verify-no-legacy.mjs" in run, run
    assert "--no-source-probe" not in run, (
        "the gate must ask the source site whether it serves a missing asset:\n" + run
    )
    # Probing is only meaningful against a local export; --dir is what selects it.
    assert "--dir" in run, run


def test_the_gate_and_the_capture_agree_on_the_localized_asset_dir():
    """`verify-no-legacy` refuses to let the source excuse a missing file under
    the clone's own directories, and it names `_ffc-assets/` as one of them.
    That name is chosen by the capture. If either side is renamed alone the
    guard silently stops matching, and a dropped localized asset goes back to
    being excused by the source's 404 on a path it never had — the failure is
    invisible because nothing errors, the gate just gets quieter."""
    capture = (REPO_ROOT / "scripts" / "capture-wordpress-api.mjs").read_text(encoding="utf-8")
    gate = (REPO_ROOT / "scripts" / "verify-no-legacy.mjs").read_text(encoding="utf-8")

    m = re.search(r"assetsDirName\s*=\s*['\"]([^'\"]+)['\"]", capture)
    assert m, "the capture no longer declares assetsDirName"
    assets_dir = m.group(1)

    m2 = re.search(r"CLONE_OWNED_PREFIXES\s*=\s*\[([^\]]*)\]", gate)
    assert m2, "the gate no longer declares CLONE_OWNED_PREFIXES"
    prefixes = re.findall(r"['\"]([^'\"]+)['\"]", m2.group(1))

    assert f"/{assets_dir}/" in prefixes, (
        f"the capture writes assets to {assets_dir!r} but the gate guards {prefixes}"
    )
    assert "/_next/" in prefixes, f"the Next.js build output is unguarded: {prefixes}"


def test_only_deliver_is_gated_and_only_deliver_writes():
    """Two independent drifts, both silent. Gating `convert` makes a read-only
    dry conversion wait on a human; ungating `deliver` lets an unapproved run
    open a PR on another repository."""
    wf = load_workflow(WORKFLOW)
    assert wf["jobs"]["resolve"].get("environment") is None
    assert wf["jobs"]["convert"].get("environment") is None
    assert wf["jobs"]["deliver"].get("environment") == "github-prod"

    convert = str(wf["jobs"]["convert"])
    assert "gh pr create" not in convert, "convert must not write to another repo"
    assert "git push" not in convert, "convert must not push"


def test_deliver_only_runs_in_deliver_mode():
    wf = load_workflow(WORKFLOW)
    cond = wf["jobs"]["deliver"]["if"]
    assert "needs.resolve.outputs.mode == 'deliver'" in cond, cond


def test_deliver_takes_the_capture_that_passed_the_gate():
    """Re-capturing would hit the charity's server twice and could disagree
    with the tree the build and the self-containment gate actually validated —
    so the evidence would no longer be about the delivered artifact."""
    wf = load_workflow(WORKFLOW)
    steps = wf["jobs"]["deliver"]["steps"]
    uses = [s.get("uses", "") for s in steps]
    assert any("download-artifact" in u for u in uses), uses
    joined = str(steps)
    assert "capture-wordpress-api.mjs" not in joined, "deliver must not re-capture"


def test_deliver_refuses_a_partial_or_form_bearing_capture():
    """The last point before a dead form or a half-transferred site becomes a
    published page. Both would otherwise review as capture problems."""
    run = step_run(WORKFLOW, "deliver", "Verify the downloaded capture is intact")
    assert "site/index.html" in run, run
    assert "replace-forms-with-mailto.mjs --check" in run, run
    assert "exit 1" in run, run


def test_convert_keys_concurrency_on_the_normalized_domain():
    """A workflow-level group cannot read a job output, so it would key on the
    raw input and let `https://Example.org/` and `example.org` capture the same
    site in parallel."""
    wf = load_workflow(WORKFLOW)
    group = wf["jobs"]["convert"]["concurrency"]["group"]
    assert "needs.resolve.outputs.domain" in group, group
    assert "inputs.domain" not in group, group
    assert wf["jobs"]["convert"]["concurrency"]["cancel-in-progress"] is False
    assert "concurrency" not in wf, wf.get("concurrency")


def test_workflow_is_dispatch_only():
    """No schedule and no push trigger: this reaches out to a third party's
    live server and can write to another repo, so every run is deliberate."""
    wf = load_workflow(WORKFLOW)
    triggers = wf[True] if True in wf else wf["on"]
    assert set(triggers) == {"workflow_dispatch"}, triggers


def test_convert_runs_the_self_containment_gate():
    """The only check that can see a page still depending on the live origin —
    the capture report cannot, because nothing failed at capture time."""
    run = step_run(WORKFLOW, "convert", "Gate - the export must be self-contained")
    assert "verify-no-legacy.mjs" in run, run


def test_forms_are_neutralized_before_integration():
    """Ordering matters: neutralizing after integration would leave the live
    forms in the uploaded artifact, which is what `deliver` consumes."""
    wf = load_workflow(WORKFLOW)
    names = [s.get("name", "") for s in wf["jobs"]["convert"]["steps"]]
    forms = next(i for i, n in enumerate(names) if "mailto" in n)
    integrate = next(i for i, n in enumerate(names) if n.startswith("Integrate"))
    assert forms < integrate, names


def test_forms_without_a_contact_address_fail_the_run():
    """A form on a static export accepts a visitor's message and drops it. That
    is invisible to every render-time check, so it has to fail here."""
    run = step_run(WORKFLOW, "convert", "Replace forms with a mailto: block")
    assert "contact_email was not set" in run, run
    assert "exit 1" in run, run


def _run_forms_step(files: dict[str, str], email: str = "") -> subprocess.CompletedProcess:
    """EXECUTE the form-detection step against a real tree.

    The earlier version of this test asserted the branch's TEXT was present in
    the step. That is a proxy, and it passed while the branch was unreachable:
    grep exits 1 on "no match", `set -euo pipefail` turned that into an abort,
    and every form-free site failed the conversion at a step whose entire job
    was to notice there was nothing to do. Text-matching cannot see control
    flow — so this runs the thing.
    """
    script = step_run(WORKFLOW, "convert", "Replace forms with a mailto: block")
    with tempfile.TemporaryDirectory() as td:
        tdp = pathlib.Path(td)
        site = tdp / "capture" / "site"
        site.mkdir(parents=True)
        for name, body in files.items():
            f = site / name
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(body, encoding="utf-8")
        outputs = tdp / "out.txt"
        summary = tdp / "summary.md"
        outputs.touch()
        summary.touch()
        env = child_env(
            HARNESS_DIR,
            HOME=str(tdp),
            # Forward slashes: this step body runs under `bash` below, and MSYS
            # eats a backslash as an escape, so a native `C:\...` from
            # TemporaryDirectory arrives mangled on the Windows host (#1247).
            RUNNER_TEMP=forward_slashes(str(tdp)),
            GITHUB_OUTPUT=str(outputs),
            GITHUB_STEP_SUMMARY=str(summary),
            EMAIL=email,
            DOMAIN="example.org",
        )
        proc = subprocess.run(
            ["bash", "-c", script],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=120,
            cwd=str(REPO_ROOT),
        )
        proc.outputs = outputs.read_text(encoding="utf-8")  # type: ignore[attr-defined]
        return proc


def test_a_form_free_site_completes_instead_of_aborting():
    """The regression Copilot caught: with no forms, grep exits 1, pipefail
    propagates it, and the step dies before the `found -eq 0` branch it exists
    to reach."""
    proc = _run_forms_step({"index.html": "<h1>no forms here</h1>"})
    assert proc.returncode == 0, f"form-free site aborted:\n{proc.stdout}\n{proc.stderr}"
    assert "pages_with_forms=0" in proc.outputs, proc.outputs  # type: ignore[attr-defined]


def test_a_form_bearing_site_without_a_contact_address_fails_closed():
    """A form on a static export accepts a visitor's message and drops it."""
    proc = _run_forms_step({"contact/index.html": '<form action="/x"><input></form>'})
    assert proc.returncode != 0, proc.stdout
    assert "contact_email was not set" in proc.stdout, proc.stdout


def test_a_search_only_site_needs_no_contact_address():
    """A search form sends nothing, so it is kept, and no address is needed."""
    search = '<form method="get" action="/"><input name="s"></form>'
    proc = _run_forms_step({"index.html": search})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "pages_with_forms=1" in proc.outputs, proc.outputs  # type: ignore[attr-defined]


def test_a_sign_in_only_site_needs_no_contact_address():
    """A sign-in form is removed, not replaced, so no address is needed."""
    login = (
        '<form method="post" action="/wp-login.php">'
        '<input name="log"><input type="password" name="pwd"></form>'
    )
    proc = _run_forms_step({"index.html": login})
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_forms_are_actually_replaced_when_an_address_is_given():
    proc = _run_forms_step(
        {"contact/index.html": '<form action="/x"><input></form>'}, email="info@example.org"
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "pages_with_forms=1" in proc.outputs, proc.outputs  # type: ignore[attr-defined]


def test_a_failed_search_is_not_reported_as_no_forms():
    """grep exits >1 on a real error. Collapsing that to "no forms found" is
    how a search that never ran becomes "nothing to replace" and ships live,
    dead forms — strictly worse than the abort this replaced."""
    run = step_run(WORKFLOW, "convert", "Replace forms with a mailto: block")
    assert '[ "$rc" -gt 1 ]' in run, run
    assert "Refusing to treat a failed search as 'no forms'" in run, run


def _run_parked_routes_step(*, referencing_test: str | None, test_dirs=("__tests__", "tests"),
                            grep_stub_rc: int | None = None):
    """EXECUTE the parked-routes reporting step against a real fixture tree.

    Asserted by running it, not by grepping its source. An earlier version of
    the sibling forms test asserted that the branch TEXT was present, which
    passes just as happily when the branch is unreachable.
    """
    import os

    run = step_run(WORKFLOW, "convert", "Report tests that reference the parked routes")
    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        parked = root / "_disabled_template_routes"
        (parked / "cookie-policy").mkdir(parents=True)
        (parked / "page.tsx").write_text("", encoding="utf-8")
        (parked / "cookie-policy" / "page.tsx").write_text("", encoding="utf-8")
        for d in test_dirs:
            (root / d).mkdir(exist_ok=True)
        if referencing_test:
            (root / test_dirs[0] / "a.test.ts").write_text(referencing_test, encoding="utf-8")

        script = root / "step.sh"
        script.write_text(run, encoding="utf-8")
        summary = root / "summary.md"
        summary.touch()

        env = dict(os.environ, GITHUB_STEP_SUMMARY=str(summary))
        if grep_stub_rc is not None:
            shim = root / "shim"
            shim.mkdir()
            (shim / "grep").write_text(f"#!/bin/sh\nexit {grep_stub_rc}\n", encoding="utf-8")
            (shim / "grep").chmod(0o755)
            env["PATH"] = f"{shim}{os.pathsep}{env['PATH']}"

        proc = subprocess.run(
            ["bash", "-e", "-o", "pipefail", str(script)],
            cwd=str(root), env=env, capture_output=True, text=True,
            encoding="utf-8", timeout=60,
        )
        return proc, summary.read_text(encoding="utf-8")


def test_a_parked_route_no_test_mentions_does_not_abort_the_conversion():
    """This killed delivery attempt 5 AFTER the self-containment gate passed.

    `shell: bash` runs with -e, grep exits 1 for "no match" — the normal answer
    here — and with pipefail that 1 propagates out of the pipeline and through
    the assignment, ending the step on the first route no test referenced. The
    identical bug had already been found and fixed in the forms search fifteen
    lines earlier in the same file; fixing one site and leaving its twin is the
    failure this workflow keeps repeating, so both are now executed by tests."""
    proc, summary = _run_parked_routes_step(referencing_test="import x\n")
    assert proc.returncode == 0, f"a route no test mentions aborted the step:\n{proc.stdout}{proc.stderr}"
    assert "No non-root parked route is referenced by a test." in summary, summary


def test_a_referencing_test_is_still_reported():
    """The permissive fix must not cost the finding the step exists to make."""
    proc, summary = _run_parked_routes_step(referencing_test="fetch('/cookie-policy')\n")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "/cookie-policy` referenced by" in summary, summary


def test_a_failed_search_still_stops_the_run():
    """grep >1 is a real error. Reporting "no references" for a search that
    never ran is the fail-open this guard exists to prevent — and the reason
    the fix is not a blanket `|| true`."""
    proc, summary = _run_parked_routes_step(referencing_test=None, grep_stub_rc=2)
    assert proc.returncode != 0, f"a failed search was treated as 'no references':\n{summary}"
    assert "Refusing to treat a failed search as 'no references'" in proc.stdout + proc.stderr


def test_a_target_repo_with_no_test_directories_says_so():
    """grep exits 2 for a missing path, which the guard above treats as a real
    error — so a repo carrying only one of the two conventional test directories
    would fail for no reason. Absence is reported as absence, not as a clean
    bill of health."""
    proc, summary = _run_parked_routes_step(referencing_test=None, test_dirs=())
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "no `__tests__` or `tests` directory" in summary, summary
    # And the home-page note survives. The first version of this test asserted
    # only the message it had just added, so it passed while the `searched`
    # guard — placed before the root-route check — silently dropped the one
    # note that matters most: that the template home page was replaced. A test
    # that checks only the behaviour you added cannot see what you broke.
    # Caught in review on #1231.
    assert "the home page) was parked" in summary, (
        "the root-parked note vanished when the repo has no test dirs:\n" + summary
    )


def test_the_capture_output_path_is_the_path_every_later_step_reads():
    """`--out` IS the site root — the script writes pages directly into it, not
    into an `out/site/` subdirectory. Passing `--out .../capture` and then
    reading `.../capture/site` produces an empty clone, and integration against
    an empty clone succeeds: it parks the template routes and copies nothing,
    so the build passes and publishes a blank site. Nothing downstream fails.

    So the value is asserted to agree across every step that names it, in both
    jobs, rather than being read as correct four times."""
    wf = load_workflow(WORKFLOW)
    out_paths, clone_paths, site_vars = set(), set(), set()
    for job in ("convert", "deliver"):
        for step in wf["jobs"][job]["steps"]:
            run = step.get("run", "")
            for line in run.splitlines():
                line = line.strip()
                if "--out " in line:
                    out_paths.add(line.split("--out ", 1)[1].split()[0].strip('"'))
                if "--clone " in line:
                    clone_paths.add(line.split("--clone ", 1)[1].split()[0].strip('"'))
                if line.startswith("site="):
                    site_vars.add(line.split("=", 1)[1].strip('"'))

    assert len(out_paths) == 1, f"capture writes to more than one path: {out_paths}"
    assert clone_paths == out_paths, f"integration reads {clone_paths}, capture writes {out_paths}"
    assert site_vars == out_paths, f"form/verify steps read {site_vars}, capture writes {out_paths}"


def test_the_report_filename_matches_what_the_script_writes():
    """A workflow that reads `capture-report.json` when the script writes
    `wp-capture-report.json` fails at the step that reads it — which is
    usually the reporting step, i.e. after the expensive part, and with an
    error naming the reader rather than the mismatch."""
    script = (REPO_ROOT / "scripts" / "capture-wordpress-api.mjs").read_text(encoding="utf-8")
    assert "'wp-capture-report.json'" in script, "the script's report filename moved"
    wf_text = (REPO_ROOT / ".github" / "workflows" / WORKFLOW).read_text(encoding="utf-8")
    for line in wf_text.splitlines():
        if "capture-report.json" in line:
            assert "wp-capture-report.json" in line, line


def test_the_forms_output_is_named_for_what_it_actually_counts():
    """The step counts FILES matching a form tag (grep -rl | wc -l), not forms.
    Calling that `replaced` invites a later reader to use it as a replacement
    count — a number that is wrong by however many pages carry two forms, which
    on this first target is most of them (343 pages, 2 forms each)."""
    wf = load_workflow(WORKFLOW)
    assert wf["jobs"]["convert"]["outputs"] == {
        "pages_with_forms": "${{ steps.forms.outputs.pages_with_forms }}"
    }, wf["jobs"]["convert"]["outputs"]
    run = step_run(WORKFLOW, "convert", "Replace forms with a mailto: block")
    assert "grep -rlIE" in run and "wc -l" in run, run
    assert "replaced=" not in run, "output name no longer matches what is counted:\n" + run


def test_a_parked_root_route_is_reported_rather_than_skipped():
    """`/` cannot be grepped for the way other routes can — a search for "/"
    matches every test file. Skipping it prints "None.", which reads as
    "nothing is affected" for the one route every template has, at the exact
    moment the home page has been replaced."""
    run = step_run(WORKFLOW, "convert", "Report tests that reference the parked routes")
    # Counting occurrences of the flag is a PROXY, not the property, and it
    # passes when the assignment is deleted but the reporting branches remain.
    # Assert the two halves that actually matter, at the lines that matter.
    branch = next((l for l in run.splitlines() if '"$r" = "/"' in l), None)
    assert branch is not None, "no root-route branch at all:\n" + run
    assert "root_parked" in branch, (
        "the root route is skipped without recording it, so the summary prints "
        '"None." for the one route every template has:\n' + branch
    )
    assert 'if [ -n "$root_parked" ]' in run, "recorded but never reported:\n" + run
    assert "the home page" in run, run


# --- whitespace must be rejected, never deleted ------------------------------


def test_internal_whitespace_in_the_domain_fails_closed():
    """`tr -d '[:space:]'` read as extra safety and was a fail-OPEN: deleting
    internal whitespace turns an invalid value into a different VALID one, so
    the hostname guard then accepts it and a live capture is pointed at a host
    the operator never typed."""
    proc, outputs = run_resolve(INPUT_DOMAIN="example.org attacker.com")
    assert proc.returncode != 0, f"accepted a two-token domain:\n{outputs}"
    assert "example.orgattacker.com" not in outputs, (
        "whitespace was deleted rather than rejected, fabricating a host:\n" + outputs
    )


def test_surrounding_whitespace_in_the_domain_is_still_trimmed():
    """Rejecting internal whitespace must not start rejecting a pasted value
    with a stray leading space — that would be a different, annoying failure."""
    proc, outputs = run_resolve(INPUT_DOMAIN="  example.org\n")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "domain=example.org" in outputs, outputs


def test_internal_whitespace_in_the_contact_email_fails_closed():
    """`info @example.org` deleted to `info@example.org` is a published contact
    address the operator never typed — and the only channel the static site
    has."""
    proc, outputs = run_resolve(INPUT_EMAIL="info @example.org")
    assert proc.returncode != 0, f"accepted a spaced address:\n{outputs}"


def test_internal_whitespace_in_the_target_repo_fails_closed():
    proc, outputs = run_resolve(INPUT_REPO="FFC-EX-a.org evil")
    assert proc.returncode != 0, f"accepted a two-token repo:\n{outputs}"


def test_a_pasted_repo_url_with_git_or_trailing_slash_is_normalized():
    for raw in (
        "https://github.com/FreeForCharity/FFC-EX-a.org/",
        "https://github.com/FreeForCharity/FFC-EX-a.org.git",
    ):
        proc, outputs = run_resolve(INPUT_REPO=raw)
        assert proc.returncode == 0, f"{raw}: {proc.stdout}{proc.stderr}"
        assert "repo=FFC-EX-a.org" in outputs, f"{raw}: {outputs}"


def test_whitespace_separates_ignore_hosts_rather_than_vanishing():
    """`a.org b.org` must become two validated entries, never the single bogus
    host `a.orgb.org` that deleting the space would produce."""
    proc, outputs = run_resolve(INPUT_IGNORE="a.org b.org")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "ignore_hosts=a.org,b.org" in outputs, outputs


def test_internal_whitespace_in_a_numeric_input_fails_closed():
    """`1 2` deleted to `12` is a bound the operator never set."""
    proc, outputs = run_resolve(INPUT_MAX="1 2")
    assert proc.returncode != 0, f"accepted a spaced number:\n{outputs}"


# --- the CNAME, where confusing the two domains is most dangerous ------------


def test_the_cname_is_never_the_source_domain():
    """integrate-clone-into-nextjs writes public/CNAME as
    (existing CNAME || --domain). Passing the SOURCE domain sets the clone's
    Pages custom domain to the host the original WordPress still serves from —
    the single most dangerous line in the conversion, and invisible in any
    output that only counts pages."""
    wf = load_workflow(WORKFLOW)
    for job in ("convert", "deliver"):
        run = step_run(WORKFLOW, job, "Integrate the capture into the Next.js app")
        assert "--domain \"$CNAME_DOMAIN\"" in run, f"{job}: {run}"
        assert "outputs.domain" not in run, (
            f"{job}: the SOURCE domain reaches --domain and becomes the Pages custom domain:\n{run}"
        )


def test_the_cname_domain_defaults_to_the_destination_not_the_source():
    """FFC-EX-vpmin.org -> vpmin.org, never viewpointministriesinternational.org."""
    proc, outputs = run_resolve(
        INPUT_DOMAIN="viewpointministriesinternational.org",
        INPUT_REPO="FFC-EX-vpmin.org",
        INPUT_PUBLISH="",
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "cname_domain=vpmin.org" in outputs, outputs
    assert "cname_domain=viewpointministriesinternational.org" not in outputs, outputs


def test_an_explicit_publish_domain_wins():
    proc, outputs = run_resolve(INPUT_REPO="FFC-EX-a.org", INPUT_PUBLISH="https://WWW.Custom.org/")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "cname_domain=custom.org" in outputs, outputs
    assert "publish_domain=custom.org" in outputs, outputs


def test_no_publish_domain_removes_the_cname_so_the_default_pages_url_works():
    """A CNAME file is not inert: Pages switches to the custom domain and
    REDIRECTS the default URL to it. Leaving one behind makes the converted
    site unreachable at the only address that works before DNS cutover — which
    is exactly the state this workflow is meant to deliver."""
    for job in ("convert", "deliver"):
        run = step_run(WORKFLOW, job, "Integrate the capture into the Next.js app")
        assert "rm -f ffc-ex/public/CNAME" in run, f"{job}: {run}"
        assert '[ -z "$PUBLISH_DOMAIN" ]' in run, f"{job}: {run}"


def test_a_pre_existing_cname_is_never_removed():
    """Deleting a custom domain the target repo already had would be a silent,
    destructive change to a site that is already cut over."""
    for job in ("convert", "deliver"):
        run = step_run(WORKFLOW, job, "Integrate the capture into the Next.js app")
        assert "had_cname" in run, f"{job}: {run}"
        idx_record = run.index("had_cname=yes")
        idx_rm = run.index("rm -f ffc-ex/public/CNAME")
        assert idx_record < idx_rm, f"{job}: the check must be recorded before integration"
        assert '[ "$had_cname" = "no" ]' in run, f"{job}: {run}"


def test_target_repo_outside_the_ffc_ex_fleet_is_refused():
    """`deliver` holds an org-wide PAT and the integration replaces the
    target's public/ wholesale, so a typo does not fail — it succeeds against
    a repo nobody meant to touch."""
    proc, _ = run_resolve(INPUT_REPO="FFC-Cloudflare-Automation")
    assert proc.returncode != 0, proc.stdout
    assert "not an FFC-EX repository" in proc.stdout, proc.stdout


def test_a_lowercase_owner_prefix_is_accepted():
    proc, outputs = run_resolve(INPUT_REPO="https://github.com/freeforcharity/FFC-EX-a.org")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "repo=FFC-EX-a.org" in outputs, outputs


def test_a_repo_that_is_only_the_prefix_is_refused():
    """`FFC-EX-` passes the name pattern AND the prefix gate, then derives to
    an empty destination domain that integrate rejects as a usage error —
    after the capture, the build and the self-containment gate have all run.
    Failing here names the input; failing there does not."""
    proc, _ = run_resolve(INPUT_REPO="FFC-EX-")
    assert proc.returncode != 0, proc.stdout
    assert "carries no domain" in proc.stdout, proc.stdout


def test_the_delivered_pr_body_renders_as_markdown_not_a_code_block():
    """Reported as a defect (an inline --body carrying YAML indentation into
    the argument, so 4+ leading spaces make a Markdown code block). MEASURED,
    and it does not reproduce: the continuation lines sit at the block's base
    indent, which YAML strips, so the shell receives them at column 0.

    Kept because the property is worth holding rather than the finding: the
    body IS assembled inside a YAML block scalar, and one line indented deeper
    than the rest would silently become preformatted text on the PR a human is
    asked to review. Executed, since the failure is in the rendered bytes."""
    import os

    run = step_run(WORKFLOW, "deliver", "Commit and open a draft PR on the FFC-EX repo")
    frag = run[run.index('--body "Automated') :]
    body = frag[len('--body "') :]
    body = body[: body.rindex('"')]
    indented = [l for l in body.splitlines() if l.startswith("    ") and l.strip()]
    assert not indented, "these would render as a code block:\n" + "\n".join(indented)


def test_a_derived_destination_domain_must_be_a_hostname():
    """target_repo legitimately allows `_` and needs no dot, so `FFC-EX-my_repo`
    derives to `my_repo` — non-empty, not a hostname, and bound for
    public/CNAME. Guarding only emptiness was half a fix."""
    proc, _ = run_resolve(INPUT_REPO="FFC-EX-my_repo")
    assert proc.returncode != 0, proc.stdout
    assert "is not a bare hostname" in proc.stdout, proc.stdout


# --- completeness gates delivery; a site's own dead links do not -------------


def _run_capture_gate(
    captured: int, expected: int, problems: list[str], min_pct: str = "98", write_report: bool = True
):
    """EXECUTE the real assessment script against a synthetic report.

    Runs the shipped binary, not a shell fragment lifted out of the workflow:
    the logic moved into scripts/assess-capture-completeness.mjs, and a test
    that kept exercising an inlined copy would pass while the workflow ran
    something else.
    """
    import json
    import os

    script = REPO_ROOT / "scripts" / "assess-capture-completeness.mjs"
    with tempfile.TemporaryDirectory() as td:
        report = pathlib.Path(td) / "wp-capture-report.json"
        if write_report:
            report.write_text(
                json.dumps(
                    {
                        "captured": {"total": captured},
                        "entries": [{"i": i} for i in range(expected)],
                        "verdict": {"ok": not problems, "problems": problems},
                    }
                ),
                encoding="utf-8",
            )
        summary = pathlib.Path(td) / "summary.md"
        summary.touch()
        env = dict(os.environ, GITHUB_STEP_SUMMARY=str(summary))
        return subprocess.run(
            ["node", str(script), "--report", str(report), "--min-percent", min_pct],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )


# The live site's own broken links, from the first real delivery attempt.
REAL_PROBLEMS = [
    "captured 589 of 590 inventory entries (REST collections + sitemap union)",
    "unlocalized asset hosts: myviewletstalkaboutjesus.files.wordpress.com",
    "assets: 15 failed (11×HTTP 404, 4×HTTP 410); 11 of them on viewpointministriesinternational.org",
]


def test_a_sites_own_dead_links_do_not_block_the_conversion():
    """The first live delivery failed here. The capture had reached 589 of 590
    entries with ZERO page-fetch failures, and was rejected over 15 assets that
    return 404/410 on the LIVE site too. Gating on that means FFC can never
    migrate a site with one dead image, which is most real charity sites — the
    clone reproduces those links faithfully rather than introducing them."""
    proc = _run_capture_gate(589, 590, REAL_PROBLEMS)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_losing_content_still_blocks_the_conversion():
    proc = _run_capture_gate(2, 587, ["captured 2 of 587"])
    assert proc.returncode != 0, proc.stdout
    assert "below the 98% completeness floor" in proc.stderr, proc.stderr


def test_the_completeness_floor_is_enforced_near_the_boundary():
    """95.9% must fail while 99.8% passes — otherwise the floor is decorative."""
    assert _run_capture_gate(566, 590, REAL_PROBLEMS).returncode != 0
    assert _run_capture_gate(589, 590, REAL_PROBLEMS).returncode == 0


def test_an_empty_inventory_is_a_failure_not_a_vacuous_pass():
    """0 captured of 0 expected is 0/0. As a ratio it is NaN or 1.0 depending
    on how it is written, and one of those reads as a perfect capture of a site
    with no pages."""
    proc = _run_capture_gate(0, 0, ["nothing"])
    assert proc.returncode != 0, proc.stdout
    assert "no inventory entries at all" in proc.stderr, proc.stderr


def test_an_unreadable_report_is_a_failure_not_an_assumed_pass():
    """A capture that died mid-write leaves no readable report. Treating that
    as "no problems found" converts whatever fragment it left behind."""
    proc = _run_capture_gate(0, 0, [], write_report=False)
    assert proc.returncode != 0, proc.stdout
    assert "Cannot read the capture report" in proc.stderr, proc.stderr


def test_the_floor_is_operator_controllable():
    proc = _run_capture_gate(589, 590, REAL_PROBLEMS, min_pct="100")
    assert proc.returncode != 0, proc.stdout
    assert "below the 100% completeness floor" in proc.stderr, proc.stderr


def test_the_workflow_calls_the_shipped_script_not_an_inline_copy():
    """The assessment logic lives in a file so it can be self-tested and so it
    is not a `node -e` single-quoted string whose JS template literals read to
    shellcheck as shell variables (SC2016 — this failed CI)."""
    run = step_run(WORKFLOW, "convert", "Capture the live WordPress site")
    assert "assess-capture-completeness.mjs" in run, run
    # Comments are stripped first: the comment above the call NAMES `node -e`
    # to explain why it is not used, and a bare substring match flags that as
    # the very thing it forbids. A check that cannot tell code from prose
    # reports the explanation as the violation.
    code = "\n".join(l for l in run.splitlines() if not l.strip().startswith("#"))
    assert "node -e" not in code, "the assessment was inlined again:\n" + code
    gate = step_run(WORKFLOW, "resolve", "Offline self-tests (gate every later job)")
    assert "assess-capture-completeness.mjs --self-test" in gate, gate


def test_min_capture_percent_is_validated():
    proc, _ = run_resolve(INPUT_MINPCT="abc")
    assert proc.returncode != 0, proc.stdout
    assert "must be a whole number between 1 and 100" in proc.stdout, proc.stdout




def _step_names(job_id: str) -> list[str]:
    """Step names of one job, in order."""
    wf = load_workflow(WORKFLOW)
    return [s.get("name", "") for s in wf["jobs"][job_id]["steps"]]


def _index_of(job_id: str, substring: str) -> int:
    for i, name in enumerate(_step_names(job_id)):
        if substring in name:
            return i
    raise AssertionError(f"no step matching {substring!r} in job {job_id}: {_step_names(job_id)}")


def _capture_script_text() -> str:
    return (REPO_ROOT / "scripts" / "capture-wordpress-api.mjs").read_text(encoding="utf-8")


GUARD = "the tree must be publishable"


def test_the_publishable_size_guard_runs_in_BOTH_jobs():
    """The convert-job copy is the early warning; the deliver-job copy is the
    one that actually protects the push.

    Neither is redundant. `deliver` can run against a capture REUSED from a run
    that predates the PDF pass, so a convert-side check alone proves nothing
    about the tree being pushed; and a deliver-side check alone moves the
    failure back behind the human approval, which is the cost this guard
    exists to avoid.
    """
    for job in ("convert", "deliver"):
        i = _index_of(job, GUARD)
        script = step_run(WORKFLOW, job, GUARD)
        assert "check-publishable-size.mjs ffc-ex" in script, (job, script)
        assert i >= 0


def test_the_size_guard_runs_before_the_steps_it_exists_to_save():
    """Fail in milliseconds, not after a multi-minute build or behind a push.

    The guard only reads file sizes off disk. Ordering it later would still
    catch the problem, but only once the run has spent the very time this
    check exists to save.
    """
    assert _index_of("convert", GUARD) < _index_of("convert", "Build the static export")
    assert _index_of("deliver", GUARD) < _index_of("deliver", "Commit and open a draft PR")


def test_the_size_guard_is_self_tested_before_anything_uses_it():
    """Same rule every other decision-making script in this workflow follows:
    a guard that decides whether a run may proceed does not run unverified."""
    script = step_run(WORKFLOW, "resolve", "Offline self-tests")
    assert "node scripts/check-publishable-size.mjs --self-test" in script


def test_max_pdf_mb_is_validated_before_the_network():
    """A bad budget must cost seconds, not a 40-minute crawl AND an approval."""
    script = step_run(WORKFLOW, "resolve", "Resolve inputs")
    assert "max_pdf_mb must be a whole number of MB between 1 and 100000" in script
    assert 'echo "max_pdf_mb=$max_pdf_mb"' in script


def test_max_pdf_mb_is_bounded_to_match_the_capture():
    """`resolve` and the capture must agree on the range, or the earlier check
    is decorative.

    Measured: `capture-wordpress-api.mjs` declares
    `['max-pdf-mb', ..., { min: 1, max: 100000 }]` and exits 2 with
    "expected an integer 1..100000". A resolve that only checks positivity lets
    999999 through, and the run then dies in `convert` -- after checkout and
    setup -- which is exactly the "fail before the network" promise this job
    exists to keep.
    """
    script = step_run(WORKFLOW, "resolve", "Resolve inputs")
    assert '[ "$max_pdf_mb" -gt 100000 ]' in script, script[-400:]
    assert "between 1 and 100000" in script

    # The input description must not tell an operator to do the thing the
    # bound refuses; the first draft said "set to a very large number".
    wf = load_workflow(WORKFLOW)
    triggers = wf[True] if True in wf else wf["on"]
    desc = triggers["workflow_dispatch"]["inputs"]["max_pdf_mb"]["description"]
    assert "very large number" not in desc, desc
    assert "100000" in desc, desc


def test_max_pdf_mb_reaches_the_capture():
    """The input is inert unless it is BOTH exported to the step and appended
    to the capture's argv. Asserting only one of the two passes while the
    budget silently stays at the script's own default."""
    wf = load_workflow(WORKFLOW)
    step = find_step(wf, "convert", "Capture the live WordPress site")
    assert step["env"]["MAX_PDF_MB"] == "${{ needs.resolve.outputs.max_pdf_mb }}", step["env"]
    assert 'args+=(--max-pdf-mb "$MAX_PDF_MB")' in step["run"]


def test_recode_all_images_reaches_the_capture():
    """Same two-part wiring as max_pdf_mb, and inert unless BOTH halves are
    present. Asserting only the input exists passes while every capture still
    runs the per-file budget gate and the tree stays over the host limit."""
    wf = load_workflow(WORKFLOW)
    step = find_step(wf, "convert", "Capture the live WordPress site")
    assert step["env"]["RECODE_ALL_IMAGES"] == "${{ inputs.recode_all_images }}", step["env"]
    assert 'args+=(--recode-all-images)' in step["run"]


def test_recode_all_images_is_off_by_default():
    """It renames thousands of files. A migration that already fits under the
    host's limit should not pay that churn, and turning it on must be a
    deliberate act rather than something a caller inherits."""
    wf = load_workflow(WORKFLOW)
    triggers = wf[True] if True in wf else wf["on"]
    spec = triggers["workflow_dispatch"]["inputs"]["recode_all_images"]
    assert spec["type"] == "boolean", spec
    assert spec["default"] is False, spec


def test_recode_all_images_is_only_passed_when_true():
    """A boolean input arrives as the STRING 'false' when unchecked. Appending
    the flag on truthiness alone would turn whole-tree re-encoding on for every
    run that left the box alone."""
    wf = load_workflow(WORKFLOW)
    step = find_step(wf, "convert", "Capture the live WordPress site")
    assert '[ "$RECODE_ALL_IMAGES" = "true" ]' in step["run"], step["run"][-600:]


def test_recode_all_images_description_says_what_the_budget_gate_cannot_do():
    """The input exists because the per-file budget answers a different
    question from a host's total-size limit. An operator reading only
    `max_pdf_mb` and `max-image-kb` has no reason to guess this one exists, so
    the description has to name the case it is for."""
    wf = load_workflow(WORKFLOW)
    triggers = wf[True] if True in wf else wf["on"]
    desc = triggers["workflow_dispatch"]["inputs"]["recode_all_images"]["description"]
    assert "TOTAL size limit" in desc, desc
    # The measurement is what makes the trade-off checkable rather than a claim.
    assert "61.5%" in desc, desc


def test_a_reused_capture_still_gets_its_assets_optimized():
    """recode_all_images and shrink_all_pdfs are CAPTURE-time flags, and the
    capture step is `if: reuse_run == \'\'`. Without this step, setting
    reuse_capture_from_run turns both into silent no-ops that still read as
    enabled in the run summary -- issue #1401, which cost run 36357186683 a
    2h46m re-crawl that then died at the completeness floor because the
    origin had been crawled three times that day."""
    wf = load_workflow(WORKFLOW)
    step = find_step(wf, "convert", "Optimize the reused capture's heavy assets")
    assert "scripts/optimize-captured-assets.mjs" in step["run"], step["run"]
    assert "--recode-jpegs" in step["run"], step["run"]
    assert "--shrink-pdfs" in step["run"], step["run"]


def test_the_reused_capture_optimizer_runs_only_on_the_reuse_path():
    """A fresh capture applies these inline as it downloads, so running them
    again would re-encode already-encoded bytes for nothing. Guarding on the
    flags alone would do exactly that."""
    wf = load_workflow(WORKFLOW)
    step = find_step(wf, "convert", "Optimize the reused capture's heavy assets")
    cond = " ".join(step["if"].split())
    assert "needs.resolve.outputs.reuse_run != ''" in cond, cond
    assert "inputs.recode_all_images" in cond and "inputs.shrink_all_pdfs" in cond, cond


def test_the_optimizer_sits_between_the_reuse_and_everything_downstream():
    """It rewrites asset bytes in place, so every later step -- dedupe, the
    reference repairs, the size gate -- must see the optimized tree."""
    wf = load_workflow(WORKFLOW)
    names = [s.get("name", "") for s in wf["jobs"]["convert"]["steps"]]
    reuse = names.index("Reuse the capture from an earlier run")
    opt = names.index("Optimize the reused capture's heavy assets")
    dedupe = names.index("Collapse duplicate assets")
    gate = names.index("Gate - the tree must be publishable (push + Pages limits)")
    assert reuse < opt < dedupe < gate, (reuse, opt, dedupe, gate)


def test_deliver_does_not_re_optimize_what_convert_already_did():
    """`deliver` downloads the capture convert uploaded, so the assets arrive
    already optimized. A second pass there would re-encode them again -- a
    lossy operation applied twice for no saving."""
    wf = load_workflow(WORKFLOW)
    names = [s.get("name", "") for s in wf["jobs"]["deliver"]["steps"]]
    assert "Optimize the reused capture's heavy assets" not in names, names
    assert "Download the capture that passed the gate" in names, names


def test_recode_all_images_description_admits_the_reused_path_differs():
    """Same flag, different mechanism and a different number: renaming WebP on
    a fresh capture, name-preserving mozjpeg on a reused one. An operator
    comparing two runs' sizes needs that stated, not inferred."""
    wf = load_workflow(WORKFLOW)
    triggers = wf[True] if True in wf else wf["on"]
    desc = triggers["workflow_dispatch"]["inputs"]["recode_all_images"]["description"]
    assert "REUSED capture" in desc, desc
    assert "name-preserving" in desc, desc


def test_extract_shared_css_runs_in_BOTH_jobs_that_convert():
    """`convert` previews the conversion and `deliver` pushes it, and they run
    the same pipeline. Wiring one and not the other makes the previewed tree
    and the delivered tree different sizes -- and `deliver` is the one that
    has to fit under the host's limit, so a one-sided wiring passes every
    preview and fails at the push."""
    wf = load_workflow(WORKFLOW)
    for job in ("convert", "deliver"):
        step = find_step(wf, job, "Lift duplicated inline CSS into shared stylesheets")
        assert "automation/scripts/extract-shared-css.mjs" in step["run"], job
        assert step["if"] == "${{ inputs.extract_shared_css }}" or (
            step["if"] == "inputs.extract_shared_css"
        ), (job, step["if"])


def test_extract_shared_css_runs_before_the_size_gate():
    """The gate exists to catch a tree the host will refuse, and this pass is
    one of the things that gets a tree under that limit. After the gate it
    would fail the run on a size the very next step was about to fix."""
    wf = load_workflow(WORKFLOW)
    for job in ("convert", "deliver"):
        names = [s.get("name", "") for s in wf["jobs"][job]["steps"]]
        convert = names.index("Convert the capture into real app routes")
        css = names.index("Lift duplicated inline CSS into shared stylesheets")
        gate = names.index("Gate - the tree must be publishable (push + Pages limits)")
        # after the conversion, because that is what writes src/clone-content
        assert convert < css < gate, (job, convert, css, gate)


def test_extract_shared_css_is_off_by_default():
    """It rewrites every captured page. A migration that already fits should
    not take that change unasked."""
    wf = load_workflow(WORKFLOW)
    triggers = wf[True] if True in wf else wf["on"]
    spec = triggers["workflow_dispatch"]["inputs"]["extract_shared_css"]
    assert spec["type"] == "boolean", spec
    assert spec["default"] is False, spec


def test_every_test_in_this_module_actually_asserts_something():
    """A test with no assertion passes, so the suite cannot report its own
    damage -- and that is not hypothetical here. Resolving the #1395 merge, a
    conflict boundary fell INSIDE `test_extract_shared_css_is_off_by_default`,
    the "keep both sides" resolution dropped its two asserts, and the suite
    went on reporting 169 green. Copilot caught it; the test count could not.

    Parsed with `ast`, not grepped for the substring "assert". A grep is
    satisfied by the word appearing in a docstring or a comment -- including
    a docstring that says the test asserts nothing -- so the check would pass
    for the wrong reason on exactly the function it exists to catch. This
    docstring alone contains the word six times.

    `ast.Assert` only, deliberately: `self.assertEqual` is unittest and this
    suite is plain asserts, so counting attribute calls would widen the check
    to no purpose. A helper that legitimately needs no assertion is not named
    `test_*`."""
    tree = ast.parse(pathlib.Path(__file__).read_text(encoding="utf-8"))
    silent = [
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name.startswith("test_")
        and not any(isinstance(n, ast.Assert) for n in ast.walk(node))
    ]
    assert not silent, f"test(s) with no assert statement: {silent}"


def test_recode_all_images_description_names_the_set_it_actually_recodes():
    """It said "EVERY captured raster image", and GIF is a raster image that
    `RECODABLE` deliberately excludes because re-encoding one drops the
    animation. An operator reading that would expect the 13 GIFs in the
    newheightseducation.org export to be covered; none of them is. Caught by
    Copilot on #1394 after it had already merged, so this test exists to stop
    the wording drifting back."""
    wf = load_workflow(WORKFLOW)
    triggers = wf[True] if True in wf else wf["on"]
    desc = triggers["workflow_dispatch"]["inputs"]["recode_all_images"]["description"]
    assert "PNG, JPEG and WebP" in desc, desc
    assert "GIF is deliberately NOT included" in desc, desc
    # The overstatement itself must not come back.
    assert "EVERY captured raster image" not in desc, desc


def test_shrink_all_pdfs_reaches_the_capture():
    """The PDF half of the same gap, and inert unless BOTH halves are present.
    On newheightseducation.org the budget gate examined zero of 24 PDFs because
    the largest was 13.1 MB against a 90 MB budget, while those 24 carried
    142.1 MB of a tree that was 145.6 MB over Pages' ceiling."""
    wf = load_workflow(WORKFLOW)
    step = find_step(wf, "convert", "Capture the live WordPress site")
    assert step["env"]["SHRINK_ALL_PDFS"] == "${{ inputs.shrink_all_pdfs }}", step["env"]
    assert "args+=(--shrink-all-pdfs)" in step["run"]


def test_shrink_all_pdfs_is_off_by_default():
    """These are the charity's own publications. Re-encoding one is a real if
    small quality loss, so it has to be asked for rather than inherited."""
    wf = load_workflow(WORKFLOW)
    triggers = wf[True] if True in wf else wf["on"]
    spec = triggers["workflow_dispatch"]["inputs"]["shrink_all_pdfs"]
    assert spec["type"] == "boolean", spec
    assert spec["default"] is False, spec


def test_extract_shared_css_description_names_what_stays_inline():
    """The two refusals are the whole correctness argument, and both are about
    what a reference resolves against once it moves. An operator who does not
    know they exist cannot tell this pass from one that would break the
    SVG-filter effect on 245 pages."""
    wf = load_workflow(WORKFLOW)
    triggers = wf[True] if True in wf else wf["on"]
    desc = triggers["workflow_dispatch"]["inputs"]["extract_shared_css"]["description"]
    assert "url(#fragment)" in desc, desc
    assert "%%BASE%%" in desc, desc
    assert "SAME POSITION" in desc, desc


def test_shrink_all_pdfs_is_only_passed_when_true():
    """Same string-'false' trap as recode_all_images: an unchecked boolean
    arrives as a non-empty string, so a truthiness test turns it on for every
    run that left the box alone."""
    wf = load_workflow(WORKFLOW)
    step = find_step(wf, "convert", "Capture the live WordPress site")
    assert '[ "$SHRINK_ALL_PDFS" = "true" ]' in step["run"], step["run"][-600:]


def test_shrink_all_pdfs_description_states_the_measured_trade():
    """The saving is large and the cost is a genuine quality reduction, so the
    description has to carry both numbers -- and the fact that names are kept,
    which is what makes it safe for links people have already bookmarked."""
    wf = load_workflow(WORKFLOW)
    triggers = wf[True] if True in wf else wf["on"]
    desc = triggers["workflow_dispatch"]["inputs"]["shrink_all_pdfs"]["description"]
    assert "TOTAL-size limit" in desc, desc
    assert "108.8 MB" in desc, desc
    assert "KEEPS ITS NAME" in desc, desc
    # The profile is a LADDER, not a fixed /ebook. Saying "/ebook" alone
    # understates the worst case an operator can reach by lowering
    # max_pdf_mb, and /screen is a markedly coarser image than /ebook.
    assert "/screen" in desc, desc
    assert "PDF_DOWNSAMPLE_LADDER" in desc, desc


def test_the_resolve_job_publishes_max_pdf_mb():
    """A job output that names a step output the step never sets resolves to
    the empty string, and an empty budget is not an error anywhere downstream
    — it simply stops being applied."""
    wf = load_workflow(WORKFLOW)
    assert wf["jobs"]["resolve"]["outputs"]["max_pdf_mb"] == (
        "${{ steps.resolve.outputs.max_pdf_mb }}"
    )


def test_the_pdf_budget_default_is_below_githubs_hard_limit():
    """90, not 100.

    Ghostscript's output size is not predictable from its input, so a budget
    set AT the limit lets a file land at 99.7 MB on one run and 100.4 MB on the
    next — and that difference only shows up at the push, after the approval.
    """
    wf = load_workflow(WORKFLOW)
    # YAML parses a bare `on:` key as the boolean True, so this cannot be
    # read as wf["on"] — the same dance test_workflow_is_dispatch_only does.
    triggers = wf[True] if True in wf else wf["on"]
    assert triggers["workflow_dispatch"]["inputs"]["max_pdf_mb"]["default"] == "90"


def test_the_pdf_ladder_excludes_the_rung_that_inflates_a_file():
    """/prepress measured 176% of its input on a scan-shaped fixture. A pass
    that reports an optimisation while making the file bigger is worse than no
    pass, so that rung is not on the ladder at all."""
    src = _capture_script_text()
    ladder = src.split("export const PDF_DOWNSAMPLE_LADDER = ")[1].split(";")[0]
    assert "/prepress" not in ladder, ladder
    assert "/printer" not in ladder, ladder
    assert "/ebook" in ladder and "/screen" in ladder, ladder


def test_a_shrunk_pdf_keeps_its_name():
    """The image pass renames (.png -> .webp) and must rewrite every reference
    to match. The PDF pass must NOT rename: a renamed PDF strands every link to
    it, including links in places the capture never parses, such as a sitemap
    or a PDF that links to another PDF."""
    src = _capture_script_text()
    # The window ends at the write-time collision guard, not at
    # `usedAssetNames.add(name)`. The guard DOES reassign `name`, legitimately
    # and for an unrelated reason, and it sits between the PDF pass and the
    # claim -- so terminating on the claim would read the guard as a PDF-pass
    # rename. This is a narrower window than before, so the gap it gives up is
    # asserted separately below rather than dropped.
    GUARD = "if (usedAssetNames.has(name)) {"
    call = src.split("if (optimizePdfs && shouldShrinkPdf(")[1].split(GUARD)[0]
    assert "name = " not in call, f"the PDF pass must not reassign the local name:\n{call}"
    assert "buf = shrunk.buffer;" in call

    # The gap: between the guard and the claim there must be nothing but the
    # guard itself, or a future rename could hide in it and this test would
    # never look.
    gap = src.split(GUARD)[1].split("usedAssetNames.add(name);")[0]
    assert gap.count("name = ") == 1, f"only the guard may reassign the name here:\n{gap}"
    assert "name = alternative;" in gap, gap


def test_ghostscript_absence_is_distinguished_from_a_bad_pdf():
    """Opposite responses — stop trying at all, versus skip this one file —
    and they are indistinguishable by whether an output file appeared. An
    earlier draft inferred it from existsSync and would have announced
    'ghostscript is not installed' on the first corrupt PDF, on a box where it
    is installed and working."""
    src = _capture_script_text()
    assert "err.code === 'ENOENT'" in src


def test_pdfs_still_over_budget_are_named_not_counted():
    """These are exactly the files a push will reject. A count cannot be acted
    on without re-running the crawl that produced it."""
    src = _capture_script_text()
    assert "pdfShrink.stillOverBudget.join(', ')" in src
    assert "will be REJECTED by a" in src


def test_an_oversized_webp_is_re_encoded_rather_than_waved_through():
    """`RECODABLE` excluded WebP on the reasoning that it is already the
    destination format. That is a statement about the container and says
    nothing about the bytes -- and on a Jetpack site the format this pass
    converts TO is the format most oversized images arrive in. Measured on
    FFC-EX-newheightseducation.org: 34 images over the receiving repo's 400 KB
    budget, **29 of them `.webp`**, largest 4,251 KB, and not one was ever a
    candidate.

    Asserted by RUNNING the capture script's own self-test, so the case cannot
    pass by having been deleted."""
    proc = subprocess.run(
        ["node", str(REPO_ROOT / "scripts" / "capture-wordpress-api.mjs"), "--self-test"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=child_env(),
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, out[-2000:]
    for name in (
        "an oversized WebP is a candidate -- the format is not the budget",
        "a WebP already under budget is still left byte-identical",
        "an AVIF is not re-encoded -- that WOULD rename, for a usually-smaller format",
        "re-encoding a WebP does not rename it",
        "every full-size quality rung is tried before the first resize",
        "the caps come down largest first, and never below the content column",
        "each cap is tried at more than one quality",
        "a rung with a cap resizes the pipeline",
        "...to a LONG-edge cap, whichever way round the image is",
        "...and never enlarges an image that is already smaller",
        "a full-size rung leaves the pipeline untouched",
    ):
        assert f"ok   {name}" in out, (name, out[-2000:])


def test_the_ladder_can_lose_pixels_because_quality_alone_cannot_always_fit():
    """Ten of that site's offenders went through the quality ladder and stayed
    over budget: a 2560px WordPress `-scaled` export does not fit in 400 KB at
    any quality a reader would accept, and no quality rung can say so. The
    edge ladder is what answers that, and its floor is the assertion that
    matters -- 1400px is still wider than the content column these render in,
    so the smallest rung reachable cannot visibly degrade a photograph."""
    src = (REPO_ROOT / "scripts" / "capture-wordpress-api.mjs").read_text(encoding="utf-8")
    decl = src.split("export const IMAGE_EDGE_LADDER = ", 1)[1].split(";", 1)[0]
    edges = [int(n) for n in re.findall(r"\d+", decl)]
    assert edges == sorted(edges, reverse=True), edges
    assert min(edges) >= 1400, edges


def test_a_re_encode_that_keeps_its_name_is_not_held_to_the_rename_threshold():
    """`worthReencoding`'s 25% floor exists to pay for a rename, and every
    rename is a chance to strand a reference. A WebP re-encoded to WebP keeps
    its name, so that floor buys nothing there and costs something real: it
    discards a result that lands UNDER BUDGET for saving only 20%, and ships
    the oversized original instead. Same reasoning `worthShrinking` already
    carries for a downsampled PDF, which also keeps its name.

    This used to read the call site and assert the three names appeared in it
    literally. That pinned a SPELLING, not the property: the decision has since
    moved into `keepReencoded`, and the text check went red on a refactor that
    preserved the rule exactly and extended it. Asserting the wiring plus the
    library's own self-test covers the same property and more -- including the
    budget override the text form could not express at all.
    """
    src = (REPO_ROOT / "scripts" / "capture-wordpress-api.mjs").read_text(encoding="utf-8")
    keep = src.split("const keep = encoded", 1)[1].split("if (keep) {", 1)[0]
    # The renamed/not-renamed distinction still has to REACH the decision.
    assert "keepReencoded(" in keep, keep
    assert "target !== name" in keep, keep
    assert "maxImageBytes" in keep, keep

    proc = subprocess.run(
        ["node", str(REPO_ROOT / "scripts" / "capture-wordpress-api.mjs"), "--self-test"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=child_env(),
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, out[-2000:]
    for name in (
        # Keeps its name -> worthShrinking, no rename floor. The original rule.
        "an un-renamed encode uses worthShrinking",
        "an un-renamed LARGER encode is still refused",
        # Renamed -> the floor applies, EXCEPT where the result lands under
        # budget, because the alternative is publishing an oversized image.
        "a renamed encode landing UNDER budget is kept on a 17.6% saving",
        "...which is exactly the pair worthReencoding refuses on its own",
        "a renamed encode still OVER budget is refused on a 10% saving",
        "a renamed encode still over budget is kept when it clears the floor",
        "an original already under budget gets no rescue, only the floor",
        # The rescue must not undercut the non-positive refusal.
        "a zero-byte rescue is refused",
    ):
        assert f"ok   {name}" in out, f"missing self-test: {name}\n{out[-2000:]}"


def test_a_webp_rename_cannot_be_overwritten_by_the_file_it_displaced():
    """`assetLocalName` is injective on the source URL, so two assets can only
    want one local name through the `.jpg -> .webp` rename -- which invents a
    name the site may genuinely ship.

    `disambiguatedWebpName` covers one order: the real `x.webp` is downloaded
    first, so it is in `usedAssetNames` and the rename sees the collision. The
    other order has no such signal. The oversized `x.jpg` is re-encoded to
    `x.webp` while the set is still empty, and the genuine `x.webp` arriving
    later would write straight over it -- leaving the JPEG's page pointing at a
    DIFFERENT image, which is worse than the oversized file the pass exists to
    avoid. Which order the REST inventory yields is not the capture's to
    control.

    What makes this testable as a SHAPE rather than a behaviour is that the
    whole property is positional: the guard is worth nothing unless it runs
    after the rename has settled `name` and before anything is written under
    it. So this asserts the order of those three points in the source, not
    merely that a guard exists somewhere. The decision it delegates to
    (`disambiguatedAssetName`) is behaviourally tested in the library's own
    self-test."""
    src = (REPO_ROOT / "scripts" / "capture-wordpress-api.mjs").read_text(encoding="utf-8")

    rename = src.index("let target = webpName(name);")
    guard = src.index("if (usedAssetNames.has(name)) {")
    claim = src.index("usedAssetNames.add(name);")
    write = src.index("writeFileSync(dest, buf)")

    assert rename < guard, "the guard must run after the rename has settled `name`"
    assert guard < claim, "the guard must run before the name is claimed"
    assert claim < write, "the name must be claimed before anything is written"

    # And it must actually yield a different name rather than, say, logging.
    body = src[guard : guard + 900]
    assert "disambiguatedAssetName(name)" in body, body
    assert "name = alternative;" in body, body


def test_a_slash_escaped_quote_in_a_title_is_not_published_as_a_backslash():
    """WordPress's magic-quotes legacy stores `What\\'s`, and `wp_unslash`
    removes the slash on WordPress's own read path. 706 reads the RENDERED
    page, which is where that removal did not happen -- so the backslash
    reaches the browser tab. Measured on FFC-EX-newheightseducation.org: four
    titles, e.g. `Fitness: What\\'s Wrong or Right With Fitness Magazines?`.

    Reversing an encoding artifact is not editing the charity's content; nobody
    publishes a backslash there. Asserted by RUNNING the library's own
    self-test, including the negative case -- a title with a backslash in it
    for its own sake keeps it, or this stops being an unescape and becomes a
    rewrite."""
    proc = subprocess.run(
        ["node", str(REPO_ROOT / "scripts" / "clone-to-routes-lib.mjs"), "--self-test"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=child_env(),
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, out[-2000:]
    for name in (
        "a slash-escaped apostrophe is unescaped, not published as a backslash",
        "...including after wptexturize curled the quote the slash was written against",
        "...and the same for double quotes",
        "a backslash that is not escaping a quote is the author's, and stays",
        "a doubled backslash collapses to one, as stripslashes does",
        "a non-string is not a crash",
    ):
        assert f"ok   {name}" in out, (name, out[-2000:])


def test_the_dead_social_share_chrome_is_repaired_or_removed():
    """The capture strips scripts, and a share plugin is almost entirely
    script. Measured on FFC-EX-newheightseducation.org: Social Snap's floating
    bar in 127 of 785 fragments, every link `href="#"` with the real
    destination parked in `data-ss-ss-link`. It could not share anything, and
    it broke two things that matter -- its unlabelled `ss-share-all` trigger
    was a SERIOUS axe `link-name` violation, and the bar's
    `position: fixed; z-index: 999` sat above FFC's cookie-consent modal
    (`z-50`) and swallowed the click that dismisses it.

    Two treatments, split by whether anything can be restored: a link with a
    parked destination is repaired, a pure script trigger is removed. Asserted
    by RUNNING the library's self-test, including the case that keeps this
    honest -- unbalanced markup is left alone rather than truncated, because
    cutting a charity's page short would be worse than the dead control."""
    proc = subprocess.run(
        ["node", str(REPO_ROOT / "scripts" / "clone-to-routes-lib.mjs"), "--self-test"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=child_env(),
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, out[-2000:]
    for name in (
        "a parked share destination is restored to its href",
        "...pointing at the destination the plugin left in the data attribute",
        "...escaped exactly as the source had it, not decoded and re-encoded",
        "...and opening in a new tab, as the plugin popup did",
        "the destination-less chrome is removed",
        "...and the modal nothing can open any more",
        "...and the other overlay the same plugin ships",
        "the links that DO work are kept",
        "...and so is the page content",
        "an ordinary href=\"#\" with no data attribute is left alone",
        "a link that already has a real href is not rewritten",
        "unbalanced markup is left alone rather than truncated",
        "elementSpan refuses an unbalanced element",
        # Reverse tabnabbing: we are the ones adding target="_blank", so the
        # rel is ours to get right. Raised by Copilot on #1363 and real as a
        # PIPELINE defect -- all 756 links on the site that prompted the fix
        # already carried rel="nofollow noopener", because that is what Social
        # Snap emits, so no captured page here exercises the vulnerable path.
        # Repairing a share link makes an INERT anchor executable, so the
        # destination is validated as the browser will see it -- after entity
        # decoding and with control characters stripped. Raised by Copilot on
        # #1363. All 756 destinations on the site that prompted this work were
        # https:, so nothing dangerous was published; the conversion simply
        # must not be the step that arms one.
        "a javascript: destination is refused rather than promoted to a live href",
        "...and counted as refused rather than as repaired",
        "...including one hidden behind an HTML entity",
        "...and one split by a control character",
        # The decode and the control-strip only WIDEN -- mutation testing
        # proved removing either changes no refusal. These two are the cases
        # that actually discriminate: a legitimate link the browser accepts
        # and a naive check would refuse.
        "an entity-escaped https destination is still recognised as https",
        "a control character inside a legitimate scheme does not cause a refusal",
        "an uppercase scheme is the same scheme",
        "a protocol-relative destination is refused",
        "a scheme-less destination is refused",
        "the schemes a share bar actually uses are allowed",
        'a link we give target="_blank" is not left open to reverse tabnabbing',
        "...and a rel the site already wrote keeps its own referrer policy",
        "...with nothing added when it already says noopener",
        "...and a lookalike token does not count as the real one",
        "a link whose target the site set is not given a rel it did not ask for",
    ):
        assert f"ok   {name}" in out, (name, out[-2000:])
    # ...and that the converter calls it. A library function nothing reaches
    # is the same as no fix.
    src = (REPO_ROOT / "scripts" / "convert-clone-to-routes.mjs").read_text(encoding="utf-8")
    # Asserted as import + call, not as the exact argument expression. The
    # first version pinned "repairSocialShareChrome(`${fragmentCss.html}",
    # which a harmless refactor (naming the fragment before passing it,
    # or reflowing the template literal) would break without changing
    # behaviour. Raised by Copilot on #1363. What actually needs pinning is
    # that the repair RUNS and that its output is what the page keeps, and
    # the `ensureSingleH1(share.html, title)` assertion below is the second
    # half of that.
    assert re.search(
        r"import\s*\{[^}]*\brepairSocialShareChrome\b[^}]*\}\s*from", src, re.S
    ), _around(src, "import {", "repairSocialShareChrome import")
    assert "repairSocialShareChrome(" in src, _around(src, "const share =", "repairSocialShareChrome(")


def test_captured_fixed_chrome_cannot_sit_above_ffcs_own_modals():
    """The markup half of the share fix cannot reach the z-index: the bar's
    `z-index: 999` is in the plugin's stylesheet, and FFC's cookie modal is
    `z-50`. Playwright measured the consequence as
    `#ss-floating-bar ... subtree intercepts pointer events`, 56 retries, 30s
    timeout -- a GDPR control a visitor cannot dismiss by clicking outside.

    The first fix capped the two ids that had been looked at, and it WORKED --
    and then the same test named `.site-primary-header-wrap`, Astra's own fixed
    header, next in the queue. So the assertion here is deliberately not "the
    known offenders are capped": it is that the capture is a stacking context,
    which is the only form of the fix that does not need editing when the next
    charity's theme picks a different number.

    `isolation` and not `position: relative`, which would make the wrapper a
    containing block for absolutely-positioned descendants and move captured
    layout; `isolation` creates the stacking context and nothing else, and does
    not re-anchor `position: fixed`, so a captured sticky header still floats."""
    css = (REPO_ROOT / "assets" / "ffc-footer.css").read_text(encoding="utf-8")
    block = re.search(r"\.ffc-clone\s*\{([^}]*)\}", css)
    assert block, css[-800:]
    assert "isolation: isolate" in block.group(1), block.group(1)
    # A bare `.ffc-clone` rule is global to the capture, so it must not carry
    # anything else -- `position: relative` here is the failure mode above.
    assert "position:" not in block.group(1), block.group(1)
    # And the per-id cap must not come back alongside it: two mechanisms for
    # one job is how the weaker one goes on being trusted.
    assert "#ss-floating-bar" not in css, css[-800:]


def test_a_full_height_row_is_capped_at_the_phone_breakpoint():
    """WPBakery's `vc_row-o-full-height` is `min-height: 100vh`, and on a phone
    that hands the visitor a blank screen: the section's cover image drops to a
    small srcset variant and the nav collapses into the hamburger, so a
    full-viewport section holds one small image and nothing else.

    Measured on FFC-EX-newheightseducation.org, where it was found: the home
    page's first heading sat at y=1005, a full screen below an 844px fold,
    while `verify:build`, Lighthouse (accessibility 100, SEO 100) and twelve
    post-deploy smoke specs were green. They measured totals -- 4,806
    characters of text, 16 visible images -- and none of it was on the first
    screen.

    Two things are asserted, and the second is the one that actually bites.

    The cap has to be inside a max-width media query, or it would flatten the
    desktop layout the option exists for. And it has to carry a leading `body`:
    the capture's `<style>` blocks are inlined into the page fragment, so they
    land after this file in the cascade and win every tie at equal specificity.
    Without it the selector matches the source's at (0,3,0), loses, and changes
    nothing -- which is what the first attempt shipped, with the
    above-the-fold measurements coming back byte-identical. A rule that is
    present, scoped correctly and has no effect is the failure mode this test
    exists for, and reading the file for the selector alone would not see it.
    """
    css = (REPO_ROOT / "assets" / "ffc-footer.css").read_text(encoding="utf-8")
    head = re.search(r"@media \(max-width: (\d+)px\) \{", css)
    assert head, _around(css, "vc_row-o-full-height", "@media (max-width: ...)")
    breakpoint_px = int(head.group(1))

    # Brace-matched rather than regex-terminated. `\n\}` stops at the first
    # closing brace in column 0, which is the OUTER one only as long as
    # prettier keeps the inner rule indented -- so the block it validated was
    # the whole media query by luck of formatting, not by construction.
    # Measured: dedent the inner `}` and the check silently validates a
    # truncated block; add a second rule after the first and it never reads it.
    # Raised by copilot-pull-request-reviewer on #1384.
    depth, block = 0, None
    for j in range(head.end() - 1, len(css)):
        if css[j] == "{":
            depth += 1
        elif css[j] == "}":
            depth -= 1
            if depth == 0:
                block = css[head.end() : j]
                break
    assert block is not None, f"the @media block is never closed:\n{css[head.start() :][:400]}"

    assert "vc_row-o-full-height" in block, block
    assert "min-height: 0" in block, block
    # Nothing inside the cap may put a height back. A second rule re-raising
    # `min-height: 100vh` would undo the whole thing, and the old check read
    # only as far as the first rule, so it could not have seen one.
    # Capture the value and compare it, rather than a negative lookahead: `\s*`
    # backtracks to zero width, so `(?!0\b)` tests the SPACE before the 0 and
    # passes. Written that way this assertion fired on its own correct input.
    values = [v.strip().rstrip(";") for v in re.findall(r"min-height\s*:\s*([^;}]+)", block)]
    revived = [v for v in values if v not in ("0", "0px")]
    assert not revived, f"a rule inside the cap sets a non-zero min-height: {revived}\n{block}"
    # A phone breakpoint, not a desktop one -- capping at 1400px would undo the
    # full-height layout everywhere rather than where it breaks.
    assert 480 <= breakpoint_px <= 900, breakpoint_px
    # Every selector in the cap must outrank the capture's inlined copy.
    selectors = [ln.strip() for ln in block.splitlines() if "vc_row-o-full-height" in ln]
    assert selectors, block
    for sel in selectors:
        assert sel.startswith("body "), (
            f"{sel!r} ties the source rule at (0,3,0) and loses to it: the capture's "
            "<style> blocks are inlined after this file"
        )


def _around(src: str, anchor: str, needle: str, span: int = 400) -> str:
    """An excerpt from where the reader should look, not from the file's top.

    `src[:400]` on a string that lives 450 lines in prints the imports, which
    is worse than no context: it looks like evidence and points somewhere
    unrelated. Raised by Copilot on #1364.
    """
    i = src.find(anchor)
    if i == -1:
        return f"{needle!r} not found, and neither was the anchor {anchor!r}"
    return f"{needle!r} not found near {anchor!r}:\n...{src[max(0, i - span // 4) : i + span]}..."


def test_a_control_that_can_neither_act_nor_be_announced_is_removed():
    """The capture strips JavaScript, so a theme's icon-only `href="#"` trigger
    can no longer do anything -- and because its only content is an icon it has
    no accessible name either. axe reports `link-name` at SERIOUS severity, and
    on FFC-EX-newheightseducation.org that was 11-21 nodes per page and the
    largest single contributor to the accessibility score.

    Clarke's call was removal rather than labelling: the capability is not
    possible in a static export, so a named control that still does nothing
    would be a worse promise to a visitor than no control.

    BOTH conditions are required, and the NAMED half is the safety argument.
    Measured on that capture: 3,540 nameless anchors across 9 icon-only
    signatures against **58,491 named** ones, including 1,760 menu items and
    ~100 translator flags. A rule that keyed on `href="#"` alone would have
    deleted the site's navigation."""
    proc = subprocess.run(
        ["node", str(REPO_ROOT / "scripts" / "clone-to-routes-lib.mjs"), "--self-test"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=child_env(),
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, out[-2000:]
    for name in (
        'an icon-only href="#" trigger is removed',
        "...and the page around it is left intact",
        "a menu item with text is NOT removed",
        "a control named by title is NOT removed",
        "a control named by aria-label is NOT removed",
        "a control named by its image's alt is NOT removed",
        "a control named by its SVG's title is NOT removed",
        "an anchor pointing at a real fragment is NOT removed",
        "an anchor with a real URL is NOT removed",
        "an anchor holding only &nbsp; is still nameless",
        "a named anchor immediately after a nameless one survives",
    ):
        assert f"ok   {name}" in out, (name, out[-2000:])
    # ...and that it runs AFTER the share repair, which turns a parked
    # destination into a real href. Run before, a repairable share link is
    # still `href="#"` and would be deleted instead of fixed.
    src = (REPO_ROOT / "scripts" / "convert-clone-to-routes.mjs").read_text(encoding="utf-8")
    assert "removeDeadNamelessControls(named.html)" in src, _around(
        src, "const dead =", "removeDeadNamelessControls(named.html)"
    )
    # Removal is LAST. Every repair and the naming pass run ahead of it, so by
    # the time it sees a control, everything that could have given that control
    # a destination or a name has already had its chance -- which is what makes
    # "still `href="#"` and still nameless" mean genuinely dead rather than
    # not-yet-looked-at.
    for earlier in (
        "repairSocialShareChrome(",
        "repairInlineShareButtons(",
        "repairMalformedHrefs(",
        "nameAnonymousLinks(",
    ):
        assert src.index(earlier) < src.index("removeDeadNamelessControls("), _around(
            src, earlier, f"{earlier} must run before the removal"
        )


def test_a_working_link_with_no_name_is_named_rather_than_removed():
    """The removal in the test above cleared the capture's DEAD controls and
    moved `link-name` on FFC-EX-newheightseducation.org from 21 nodes to 20:
    the theme's search trigger was one node per page, and the other 5,522 were
    a different population entirely -- icon-only links that WORK.

    The charity's Facebook page, its YouTube channel, its Yelp listing: each
    drawn as a CSS `::before` with no text, so each announces as a bare "link".
    Removing those would delete the charity's real social presence, so the
    treatment is the opposite of the dead case, and the two are told apart by
    the one thing that differs -- whether the href goes anywhere.

    `nameAnonymousLinks` already existed for this and could not reach them: it
    required an `alt=""` image to be present, and an icon drawn in CSS has no
    `<img>` at all. The widening drops that requirement and defers to
    `anchorHasAccessibleName`, which is the SAME judge the removal uses, so the
    two passes can never disagree about what "nameless" means.

    The ordering constraint is load-bearing and runs the opposite way to the
    share repair's. Naming happens BEFORE the removal, so if it ever named a
    bare `href="#"` the removal would find a labelled control and keep it --
    the fix would silently stop working while every one of its own tests went
    on passing."""
    proc = subprocess.run(
        ["node", str(REPO_ROOT / "scripts" / "clone-to-routes-lib.mjs"), "--self-test"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=child_env(),
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, out[-2000:]
    for name in (
        "an icon-only social link with a real destination is named by its host",
        "an opaque id in the path is not used as the name",
        "another site's front page is not announced as this site's home",
        "a bare # is left for the removal pass, not named",
        "a back-to-top button is named from the fragment it targets",
        "javascript: is not a destination",
        "an empty href is not a destination",
        "a mailto is named by its address",
        "the host is normalised",
        "an entity-encoded href is decoded first",
        "an entity-encoded fragment is decoded before it is read",
        "a non-string href is not a destination",
        "the existing markup is preserved exactly",
        "a named link following a nameless one is not swallowed",
    ):
        assert f"ok   {name}" in out, (name, out[-2000:])

    lib = (REPO_ROOT / "scripts" / "clone-to-routes-lib.mjs").read_text(encoding="utf-8")
    # One judge of "nameless", shared. A second copy of this logic is how the
    # naming pass and the removal pass start disagreeing about the same anchor.
    body = lib[lib.index("export function nameAnonymousLinks") :]
    body = body[: body.index("\n}\n")]
    assert "anchorHasAccessibleName(attrs, inner)" in body, _around(
        lib, "export function nameAnonymousLinks", "anchorHasAccessibleName"
    )

    # ...and the ordering, read off the converter rather than assumed. Naming
    # sits between the repairs and the removal, and BOTH sides are load-bearing.
    #
    # After the repairs: a repair turns `href="#"` into a real destination, and
    # this pass skips a bare `#` on purpose -- run first, it leaves every link
    # a repair fixed nameless, and axe reports each one. That was latent for a
    # release, because the only site to run the pipeline had already had its
    # share bar repaired before the naming pass existed.
    #
    # Before the removal: a named control is one the removal keeps.
    src = (REPO_ROOT / "scripts" / "convert-clone-to-routes.mjs").read_text(encoding="utf-8")
    # Named by the value it consumes, not just by the call: the naming pass has
    # to read the output of the LAST repair, so a repair added to the end of the
    # chain and left unwired cannot slip past this. `repairMojibake` is that
    # last repair today -- it was added after this assertion was first written,
    # and the assertion caught the rename rather than sleeping through it.
    naming = "nameAnonymousLinks(demojibaked.text, siteName)"
    assert src.index(naming) < src.index("removeDeadNamelessControls("), _around(
        src, "nameAnonymousLinks(", "naming before dead-control removal"
    )
    # EVERY repair in the pipeline, not the ones that happened to be added with
    # a test. `repairEscapedAttributeQuotes` was missing from this tuple -- it
    # arrived with its own PR and nothing here pinned its position, so it could
    # have been moved below the naming pass silently. Caught in review of
    # #1374. Keep this list matching the `repair*` calls in `convertFragments`:
    # an unescaped attribute is not a URL until it is repaired, and the naming
    # pass reads hrefs.
    for repair in (
        "repairSocialShareChrome(",
        "repairInlineShareButtons(",
        "repairEscapedAttributeQuotes(",
        "repairMalformedHrefs(",
        "repairMojibake(",
    ):
        assert src.index(repair) < src.index(naming), _around(
            src, repair, f"{repair} must run before the naming pass"
        )


def test_wordpress_comments_never_reach_a_static_site():
    """FFC static sites carry no comment system, so the converter strips it.

    FFC-EX-vpmin.org went live with 101 captured comments on 61 pages, gambling
    spam among them, plus a reply form and an "N comments" count on every post.
    `removeWordPressComments` drops the comment area (Divi, core and block
    themes), the byline count and every link into the comment system, and
    leaves an unbalanced area alone rather than truncating the page.
    """
    proc = subprocess.run(
        ["node", str(REPO_ROOT / "scripts" / "clone-to-routes-lib.mjs"), "--self-test"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=child_env(),
    )
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out[-2000:]
    for name in (
        "a Divi comment section is removed whole, nested sections included",
        "a core-theme comments area is removed",
        "a block-theme comments block is removed",
        "the byline count goes with its separator; the rest of the byline stays",
        "stray links into the comment system go; an ordinary anchor stays",
        "an unbalanced area is left alone rather than truncating the page",
        "a page with no comments is untouched",
    ):
        assert f"ok   {name}" in out, (name, out[-2000:])

    # Wired into the per-page pipeline, before paths are tokenized (so its
    # href tests see the captured links), and its count is reported.
    src = (REPO_ROOT / "scripts" / "convert-clone-to-routes.mjs").read_text(encoding="utf-8")
    call = "removeWordPressComments(out)"
    assert call in src, _around(src, "removeFormerHostCredits(out)", call)
    assert src.index(call) < src.index("tokenizeAssetPaths(out"), _around(
        src, call, "comment removal must run before path tokenizing"
    )
    assert "tally.commentsRemoved" in src[src.index("console.log") :], "count not reported"


def test_what_can_be_repaired_is_repaired_rather_than_removed():
    """Removal is the last resort, not the first move. Three passes ahead of it
    put a real destination back on a link the capture left parked, and each one
    shrinks what the removal is left holding.

    On FFC-EX-newheightseducation.org, measured:

      1,930  share buttons whose destination was sitting in `data-url` and
             `data-title` all along. The plugin composed the URL in JavaScript
             and the capture strips JavaScript -- the same defect
             `repairSocialShareChrome` already fixed on the floating bar, in
             the same plugin's inline row, which stores the INPUTS to a share
             URL rather than a finished one.
        539  `hhttps://x.com/newheightseduc1` -- the charity's own typo, in a
             footer widget, so it broke their X link on 69% of the site.
      9,074  in-site links written as `https://www.newheightseducation.org/...`
             to pages this very export contains. `tokenizePageLinks` matched
             `../` and `./` only, so these were left addressing the OLD SITE --
             which still serves them until cutover, so a reviewer on the new
             site reads the old one and nothing looks broken.
          1  `Radio.NewHeightsEducation.org`, with no scheme, which a browser
             reads as a relative path.

    What is left for removal is what has no repair: 1,078 JS-only overlay
    triggers, 26 slider arrows with no paginated route to point at, and 506
    Google+ buttons for a service that shut down in 2019.

    The share URL's origin is a `%%SITEURL_ENC%%` token, not a baked string.
    A share URL must be absolute and this site's absolute URL CHANGES at
    cutover, so either literal would be wrong for one half of the site's life.
    """
    proc = subprocess.run(
        ["node", str(REPO_ROOT / "scripts" / "clone-to-routes-lib.mjs"), "--self-test"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=child_env(),
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, out[-2000:]
    for name in (
        "a doubled scheme letter is repaired",
        'a correct scheme is not "repaired"',
        "a bare hostname is given a scheme",
        "a relative file is NOT read as a hostname",
        "nor a pdf",
        "nor an image",
        "a relative directory is left alone",
        "an already-tokenized link is left alone",
        "surrounding whitespace is trimmed",
        "a parked share button is pointed at a real endpoint",
        "the origin is left for the loader to resolve",
        "the path is resolved against the page the button sits on",
        "a googleplus button has no endpoint and is left for removal",
        "a javascript: data-url is refused, not promoted",
        "a protocol-relative data-url is refused",
        "a search trigger is not mistaken for a share button",
        "an absolute in-site link is tokenized",
        "its query and fragment are carried across",
        "a subdomain is not the same site",
        "another site entirely is left alone",
        "a page this export does not have is left pointing at the live site",
    ):
        assert f"ok   {name}" in out, (name, out[-2000:])

    src = (REPO_ROOT / "scripts" / "convert-clone-to-routes.mjs").read_text(encoding="utf-8")
    # The tokenizer cannot recognise the absolute form without being told which
    # host is "this site", and it must be told the CAPTURED domain rather than
    # anything about where the export is deployed.
    assert "tokenizePageLinks(out, rawToSlug, siteName ? [siteName] : [])" in src, _around(
        src, "tokenizePageLinks(", "the source host reaches the tokenizer"
    )
    # The share button's origin is resolved at read time by the loader, so the
    # token has to exist on both sides. A fragment carrying a token nothing
    # substitutes ships `%%SITEURL_ENC%%` to a visitor's Facebook share dialog.
    loader = (REPO_ROOT / "assets" / "clone-content-lib.ts").read_text(encoding="utf-8")
    # The SUBSTITUTION, not the token: the docblock above names the token too,
    # so asserting on the bare string passes for a loader that has stopped
    # resolving it -- and a fragment whose token nothing substitutes ships
    # `%%SITEURL_ENC%%` into a visitor's Facebook share dialog.
    assert ".split('%%SITEURL_ENC%%').join(siteUrlEncoded)" in loader, _around(
        loader, "loadCloneContent", "the loader resolves %%SITEURL_ENC%%"
    )
    assert "encodeURIComponent(siteConfig.url" in loader, _around(
        loader, "siteUrlEncoded", "the origin comes from siteConfig, pre-encoded"
    )


def test_an_attribute_is_read_whichever_quote_the_theme_used():
    """HTML permits `alt='Share'` exactly as much as `alt="Share"`, and a
    capture takes whatever the source theme emitted. Every pass here decides
    whether markup SURVIVES, so a double-quote-only pattern is not a style
    question: a control named by a single-quoted `aria-label` reads as nameless
    and is deleted from a charity's live site -- the one direction these passes
    are built never to fail in. A single-quoted `href='#'` fails the other way:
    the repairs skip the button they exist to fix, and then the removal deletes
    it as dead.

    Raised by Copilot on #1367, and it could not have been found by running the
    pipeline. Measured on the newheightseducation.org capture: 11,515
    single-quoted hrefs, all of them on `<link rel=stylesheet>`, and **zero**
    anchors carrying a single-quoted attribute. Re-deriving all 785 fragments
    with the widened reads produces byte-identical output. So this is a defect
    reachable only by reading the code, whose fix is a no-op for the one site
    in hand and load-bearing for the next one.

    `attrValue` is the single reader, and `isParkedHref` the single test for
    "goes nowhere", so the passes cannot drift apart on either question."""
    proc = subprocess.run(
        ["node", str(REPO_ROOT / "scripts" / "clone-to-routes-lib.mjs"), "--self-test"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=child_env(),
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, out[-2000:]
    for name in (
        "a control named by a single-quoted aria-label is NOT removed",
        "a control named by a single-quoted title is NOT removed",
        "a control named by a single-quoted image alt is NOT removed",
        "a single-quoted parked control is still removed",
        "a single-quoted href is read",
        "a double-quoted href is read",
        "a missing attribute reads as null",
        "an empty value reads as empty, not missing",
        "a single-quoted parked href is recognised",
        "a real fragment is not parked",
        "a single-quoted share button is repaired",
        "a single-quoted malformed href is repaired in place",
        "a single-quoted in-site link is tokenized",
    ):
        assert f"ok   {name}" in out, (name, out[-2000:])

    # One reader and one parked-href test, shared. Two copies of either is how
    # the naming pass and the removal start disagreeing about the same anchor.
    lib = (REPO_ROOT / "scripts" / "clone-to-routes-lib.mjs").read_text(encoding="utf-8")
    for caller in (
        "removeDeadNamelessControls",
        "repairInlineShareButtons",
        "repairSocialShareChrome",
    ):
        body = lib[lib.index(f"export function {caller}") :]
        body = body[: body.index("\n}\n")]
        assert "isParkedHref(" in body, _around(
            lib, f"export function {caller}", f"{caller} must use isParkedHref"
        )


def test_a_hidden_widget_title_does_not_count_as_the_pages_heading():
    """`widgettitle` is WordPress core's class for a sidebar widget's title,
    and Jupiter emits it as an `<h1>`. On FFC-EX-newheightseducation.org that
    left **429 of 785** pages looking like they had a heading when they had
    none a screen reader could reach: the theme sets the widget
    `display: none`, so `verify:build` counted an `<h1>` TAG, axe reported
    `page-has-heading-one` against the ACCESSIBILITY TREE, and
    `ensureSingleH1` saw the tag and skipped the page.

    All three were right about what they measured, which is why no static
    check caught it -- and a fragment cannot know its own computed CSS, so the
    level cannot be decided by asking whether the heading is visible. It is
    decided semantically instead: a widget title describes a widget, not the
    document. The capture already agreed, tagging these `ffc-h2`.

    Found by the post-deploy smoke suite added in
    FFC-EX-newheightseducation.org#19, which renders the page in a browser --
    the only layer at which the disagreement is observable."""
    proc = subprocess.run(
        ["node", str(REPO_ROOT / "scripts" / "clone-to-routes-lib.mjs"), "--self-test"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=child_env(),
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, out[-2000:]
    for name in (
        "a widget title emitted as an h1 is demoted to h2",
        "...keeping the widget, its classes and its text",
        "...so the page then gets a heading a reader can actually reach",
        "a real page heading is NOT demoted",
        "...and a class that merely contains the word is not the widget class",
        "...including one separated by a hyphen, which is a regex word boundary",
        "...while a single-quoted class attribute still works",
        "...and an h1 with no class at all is left alone",
        "an h2 that is already correct is left alone",
    ):
        assert f"ok   {name}" in out, (name, out[-2000:])
    # ...and that the converter runs it BEFORE the heading check. Run after,
    # it demotes a heading the page was already counting and leaves nothing.
    src = (REPO_ROOT / "scripts" / "convert-clone-to-routes.mjs").read_text(encoding="utf-8")
    # `dead.html`, not `share.html`: the dead-control removal now sits between
    # the share repair and this step. The chain is
    # share -> dead -> widget -> heading, and each link is asserted by the test
    # that owns its step.
    for needle in ("demoteWidgetTitles(dead.html)", "ensureSingleH1(widget.html, title)"):
        # The excerpt is taken around the CALL SITE, not from the top of the
        # file: these strings live ~450 lines in, so `src[:400]` printed the
        # imports on failure and sent the reader somewhere unrelated. Raised by
        # Copilot on #1364.
        assert needle in src, _around(src, "const fragment =", needle)


def test_a_captured_page_with_no_heading_of_its_own_is_given_one():
    """The FFC template's `verify:build` requires exactly one `<h1>` per
    indexable page (WCAG 1.3.1 / 2.4.6), and a WordPress archive template often
    renders none. Measured on FFC-EX-newheightseducation.org: 86 of 785
    captured fragments carry no `h1`, all of them `/publications/books/<slug>/`
    archive pages -- the post beside each one has `<h1 class="entry-title">`,
    so it is the theme's archive template rather than anything the capture
    dropped. Once the image budget was fixed, this was the step keeping the
    whole migration from deploying.

    Nothing is invented: the heading carries the page's own title, and it is
    clipped with the `.ffc-sr-only` rule the converter already installs,
    because these pages were designed without a visible heading."""
    proc = subprocess.run(
        ["node", str(REPO_ROOT / "scripts" / "clone-to-routes-lib.mjs"), "--self-test"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=child_env(),
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, out[-2000:]
    for name in (
        "a page with no heading of its own is given one from its title",
        "a page that already has an h1 is left exactly as captured",
        "...however the tag is spelled",
        "a tag that merely starts with h1 does not count as one",
        "the title is escaped, not interpolated",
        "a page with no title to use is left alone rather than given an empty heading",
        "a non-string fragment is not a crash",
    ):
        assert f"ok   {name}" in out, (name, out[-2000:])
    # ...and that the converter actually calls it. A library function nothing
    # reaches is the same as no fix.
    src = (REPO_ROOT / "scripts" / "convert-clone-to-routes.mjs").read_text(encoding="utf-8")
    # Named as `share.html`, which is what pins the heading to the REPAIRED
    # fragment rather than to the captured one. The ordering that used to be
    # asserted alongside it was dropped: with the argument named, `share` has
    # to be assigned first for the code to run at all, so no mutation could
    # fail that assertion -- and an assertion nothing can break reads as
    # coverage while supplying none.
    assert "ensureSingleH1(widget.html, title)" in src, _around(
        src, "const fragment =", "ensureSingleH1(widget.html, title)"
    )


def test_the_built_output_verifier_is_scoped_to_routes_not_captured_assets():
    """`verify-build.mjs` walks every `.html` under `out/` and asserts one
    `<h1>` and a self-referential canonical -- invariants about PAGES. The
    capture localizes third-party embeds, and some are HTML: an Animoto player
    landed at `out/_ffc-assets/s3.amazonaws.com/embed.animoto.com/play__*.html`
    and failed both. It is an iframe document belonging to another site, and
    there is nothing about it to fix.

    Patched in the target repo because the assets directory is this pipeline's
    convention -- the verifier cannot know about it, and every migrated site
    hits this the moment a page embeds anything. Asserted by RUNNING the
    converter's self-test, including the refusal: a patch that silently failed
    would fail every later delivery at a step naming an embedded video."""
    proc = subprocess.run(
        ["node", str(REPO_ROOT / "scripts" / "convert-clone-to-routes.mjs"), "--self-test"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=child_env(),
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, out[-2000:]
    for name in (
        "the verifier is patched to skip the captured assets tree",
        "...with a guard INSIDE the directory branch, before the walk recurses",
        "...and the walk it guards is still there",
        "a repo with no verifier is reported, not crashed on",
        "an unrecognised verifier is refused, not silently left unpatched",
        "a verifier that merely MENTIONS the assets dir is still patched",
        "another WALK's guard does not count as this one",
        "...and patching it twice is still a no-op",
        "another directory's guard does not count as this one",
        "a directory branch that never recurses is refused, not guessed at",
    ):
        assert f"ok   {name}" in out, (name, out[-2000:])
    # ...and that the conversion actually calls it. Mutation review removed the
    # call and every case above still passed: a function exercised only by its
    # own self-test is indistinguishable from one nothing reaches.
    src = (REPO_ROOT / "scripts" / "convert-clone-to-routes.mjs").read_text(encoding="utf-8")
    assert "scopeVerifyBuildToRoutes(repo, assetsDir)" in src, src[:200]


def _dedupe_script_text() -> str:
    return (REPO_ROOT / "scripts" / "dedupe-capture-assets.mjs").read_text(encoding="utf-8")


def _integrate_script_text() -> str:
    return (REPO_ROOT / "scripts" / "integrate-clone-into-nextjs.mjs").read_text(encoding="utf-8")


def test_the_templates_own_asset_directories_survive_the_public_wipe():
    """integrate wipes `public/` wholesale, and the template's components go on
    referencing /Images/... and /Svgs/... by absolute path. Measured on
    FFC-EX-newheightseducation.org: 19 such assets across 12 files under src/.
    Every one was deleted, so every one 404'd in the export.

    Run 35698011512 surfaced three of them at the self-containment gate; the
    other sixteen were equally broken and merely sat on pages that crawl did
    not reach. Directories, not filenames: a name list stops tracking a
    template that gains and renames assets, which is how this got here."""
    src = _integrate_script_text()
    assert "export const PRESERVED_PUBLIC_DIRS" in src, src[:400]
    decl = src.split("export const PRESERVED_PUBLIC_DIRS", 1)[1].split("\n", 1)[0]
    for d in ("Images", "Svgs"):
        assert f"'{d}'" in decl, (d, decl)


def test_a_preserved_directory_still_loses_to_the_captured_site():
    """A directory entry is not a licence to overwrite the charity's content.
    The restore must stay per-file and skip a destination the clone already
    wrote, or a captured site shipping its own /Images/logo.webp would have the
    FFC template's logo written over it by the migration."""
    src = _integrate_script_text()
    body = src.split("export function restorePreservedPublicFiles", 1)[1].split("\n}", 1)[0]
    assert "if (existsSync(dest)) continue;" in body, body


def _deliver_steps():
    return load_workflow(WORKFLOW)["jobs"]["deliver"]["steps"]


def _one_step(steps, substring):
    """The index of the one step whose name matches, or a failure that names the
    alternatives. Indexing a comprehension would raise IndexError on a renamed
    step and could not tell "no match" from "two matches"."""
    names = [str(s.get("name", "")) for s in steps]
    hits = [i for i, n in enumerate(names) if substring.lower() in n.lower()]
    assert len(hits) == 1, f"expected exactly one step matching {substring!r}, got {hits}: {names}"
    return hits[0]


def test_the_delivered_tree_is_formatted_before_the_pr_is_opened():
    """Every FFC-EX repo's CI runs `prettier --check .`; nothing 706 writes is
    formatted. The routes come out of string templates and
    `retargetLighthouseUrls` re-serialises with `JSON.stringify(_, null, 2)`,
    which always expands an array prettier would fit on one line. Measured on
    FFC-EX-newheightseducation.org: 778 `.tsx` files plus `lighthouserc.json`,
    i.e. `Check formatting` failed on every migration this workflow has
    delivered.

    Position is the assertion. Formatting after the commit would format
    nothing that ships; formatting before the conversion would format a tree
    the conversion then rewrites."""
    steps = _deliver_steps()
    fmt = _one_step(steps, "Format the converted tree")
    assert fmt > _one_step(steps, "Convert the capture into real app routes")
    assert fmt > _one_step(steps, "Repair references the conversion left")
    assert fmt < _one_step(steps, "Commit and open a draft PR")


def test_the_formatter_is_the_target_repos_own_not_a_version_pinned_here():
    """The check that has to pass is the TARGET repo's `format:check`, run
    against its own `.prettierrc.json` with the version its lockfile resolves.
    Pinning a version here would drift from that silently -- prettier's array
    and Markdown reflow differ between minors, which is the local-pass/CI-fail
    loop CLAUDE.md records as L240. This repo's own CI pins `prettier@3.8.1`
    for its own tree; reaching for that spelling here is the mistake."""
    steps = _deliver_steps()
    run = str(steps[_one_step(steps, "Format the converted tree")]["run"])
    assert "prettier@" not in run, run
    assert "npm run format" in run and "pnpm run format" in run, run
    # The lockfile, not a range: `^3.9.6` in package.json resolves to whatever
    # is newest at install time, which is how the two sides come to disagree.
    assert "--frozen-lockfile" in run, run
    assert "npm ci" in run, run


def test_the_format_step_verifies_the_formatting_actually_happened():
    """`prettier --write` exits 0 for files it reformatted and for files it
    never reached alike. A `.prettierignore` that grew an entry, or a `format`
    script narrowed to `src/`, would leave the generated JSON at the repo root
    untouched with this step still green -- the same defect this step exists to
    prevent, reached from the other side. So the repo's own `format:check` runs
    after the write, in both package-manager branches.

    An earlier draft also probed for `format:check` in a separate variable and
    refused on its absence. Mutation review found that redundant: `npm run
    <missing>` already exits non-zero, so the probe could be deleted with no
    test able to tell. What survives is one guard whose value is its MESSAGE,
    which is why the test below asserts the message names both scripts."""
    steps = _deliver_steps()
    run = str(steps[_one_step(steps, "Format the converted tree")]["run"])
    # Per BRANCH, not over the whole body. Asserting `index("run format") <
    # index("run format:check")` across the step passes while the npm branch
    # runs them in the wrong order, because the pnpm branch above it satisfies
    # both lookups -- mutation review caught exactly that.
    pnpm, npm = run.split("if [ -f pnpm-lock.yaml ]", 1)[1].split("else", 1)
    for branch, body in (("pnpm", pnpm), ("npm", npm)):
        assert "run format\n" in body, (branch, body)
        assert "run format:check" in body, (branch, body)
        assert body.index("run format\n") < body.index("run format:check"), (branch, body)


def test_the_format_step_refuses_a_repo_that_cannot_verify_its_own_formatting():
    """Both scripts are required, and the guard names whichever is missing.
    `format` is how the tree gets formatted and `format:check` is how this step
    knows it did, so an FFC-EX template that dropped either one must stop a
    migration rather than deliver a PR whose formatting is unknown.

    The guard changes no outcome -- `npm run <missing>` fails on its own -- and
    is kept for what it says in the log. So the assertion is on the message: a
    guard justified by its diagnosis has to be tested for its diagnosis."""
    steps = _deliver_steps()
    run = str(steps[_one_step(steps, "Format the converted tree")]["run"])
    guard = run.split("missing=", 1)[1].split("if [ -f pnpm-lock.yaml ]", 1)[0]
    assert '"format", "format:check"' in guard, guard
    # The CONDITION, verbatim. Asserting only that `::error::` and `exit 1` are
    # present passes for `if [ -n "" ]` -- a guard whose body can never run,
    # which is how a refusal becomes decoration without a line being deleted.
    assert 'if [ -n "$missing" ]; then' in guard, guard
    assert "::error::" in guard and "$missing" in guard, guard
    assert "exit 1" in guard, guard
    assert run.count("::error::") == 1, run


def test_the_templates_root_level_files_are_carried_by_a_rule_not_a_name_list():
    """The name list carried `_headers` and `security.txt` and dropped the other
    six files the template ships at the root of `public/`. Measured on
    FFC-EX-newheightseducation.org at its template commit e28032d: the root held
    eight files, the wipe kept two, and `src/app/manifest.ts` and
    `src/app/layout.tsx` -- both of which survive integration -- went on naming
    the deleted ones by absolute path. The shipped `manifest.webmanifest`
    pointed at two PNGs that were not there.

    So the rule is inverted: carry whatever is at that root, and name only what
    this pipeline itself writes there. That list cannot drift out of date the
    way a snapshot of someone else's template does, because this repo is what
    writes the names in it."""
    src = _integrate_script_text()
    assert "export const UNCARRIED_PUBLIC_ROOT_FILES" in src, src[:400]
    body = src.split("export function readPreservedPublicFiles", 1)[1].split("\n}", 1)[0]
    assert "readdirSync(publicDir" in body, body
    assert "isUncarriedPublicRootFile" in body, body


def test_security_txt_is_tracked_as_a_directory_now_that_the_root_is_swept():
    """`_headers` and the root `security.txt` are root-level files, so the sweep
    carries them without naming them. The `.well-known/` copy is one level down
    and would have been lost when the name list went away -- it is the artifact
    the target repo's drift check fails on, and the one that gives a charity
    site a way to receive vulnerability reports."""
    src = _integrate_script_text()
    decl = src.split("export const PRESERVED_PUBLIC_DIRS", 1)[1].split("\n", 1)[0]
    assert "'.well-known'" in decl, decl


def test_integrate_self_tests_cover_the_preserved_directories():
    """Asserted by RUNNING them, not by reading them. The behaviour that keeps a
    charity's site whole here is the recursive walk and the collision rule, and
    a source-text assertion cannot tell a live case from a deleted one."""
    proc = subprocess.run(
        ["node", str(REPO_ROOT / "scripts" / "integrate-clone-into-nextjs.mjs"), "--self-test"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=child_env(),
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, out[-2000:]
    for name in (
        "the template asset directories survive the public/ wipe",
        "a preserved directory is walked recursively, not just its top level",
        "the captured site still wins inside a preserved directory",
        "a root-level template file NO list names survives",
        "every template icon at the root of public/ survives the wipe",
        "a previous run's capture report does NOT survive the wipe",
        "a template DIRECTORY the list does not name is still wiped",
        "a previous run's captured PAGE does NOT survive the wipe",
        "the pipeline owns exactly the report names, CNAME and HTML, and nothing else",
    ):
        assert f"ok   {name}" in out, (name, out[-2000:])


def test_duplicate_assets_are_collapsed_after_the_capture_and_before_integration():
    """The whole value of this pass is WHERE it sits. Placed inside the capture
    it could not act on a capture reused from an earlier run, so recovering the
    size of a five-hour crawl would mean crawling the charity's site again.
    Placed after integration it would be rewriting the FFC-EX repo rather than
    the capture, and the publishable-size gate would already have failed."""
    steps = load_workflow(WORKFLOW)["jobs"]["convert"]["steps"]
    names = [str(s.get("name", "")) for s in steps]
    def only(substring: str) -> int:
        """The index of the one step matching `substring`.

        Indexing a comprehension would raise IndexError on a renamed step, which
        names neither the step that vanished nor the steps that exist. It also
        cannot tell "no match" from "two matches" -- and a second match here
        would mean the ordering this test asserts is ambiguous."""
        hits = [i for i, n in enumerate(names) if substring.lower() in n.lower()]
        assert len(hits) == 1, f"expected exactly one step matching {substring!r}, got {hits}: {names}"
        return hits[0]

    dedupe = only("duplicate assets")
    capture = only("Capture the live WordPress site")
    reuse = only("Reuse the capture")
    integrate = only("Integrate the capture")
    gate = only("must be publishable")
    assert capture < dedupe, (capture, dedupe, names)
    assert reuse < dedupe, (reuse, dedupe, names)
    assert dedupe < integrate < gate, (dedupe, integrate, gate, names)


def test_the_dedupe_step_reads_the_same_directory_both_earlier_steps_write():
    """A capture and a reused capture converge on one path. If this step named a
    different one it would silently dedupe nothing, and the only symptom would
    be a size gate that still fails -- which looks like 'the fix did not help'
    rather than 'the fix never ran'."""
    run = step_run(WORKFLOW, "convert", "duplicate assets")
    assert '--site "$RUNNER_TEMP/capture/site"' in run, run


def test_the_dedupe_self_test_gates_every_later_job():
    """This script DELETES files from the capture. It does not get to run
    against a charity's site without its own tests having passed first."""
    run = step_run(WORKFLOW, "resolve", "Offline self-tests")
    assert "node scripts/dedupe-capture-assets.mjs --self-test" in run, run


def test_dedupe_deletes_only_after_the_rewrite_has_been_verified():
    """The safety property, and the one worth a test rather than a comment.
    Delete-then-rewrite turns a blind spot in the rewrite into 404s on a
    charity's live site; rewrite-then-verify-then-delete turns the same blind
    spot into a failed step over a tree that is still publishable, because
    every reference already points at a canonical file that exists."""
    src = _dedupe_script_text()
    rewrite = src.index("const { filesChanged, refsRewritten } = rewriteReferences(")
    verify = src.index("const stale = findStaleReferences(")
    delete = src.index("rmSync(abs, { force: true })")
    assert rewrite < verify < delete, (rewrite, verify, delete)
    # ...and the verification must ABORT rather than warn.
    between = src[verify:delete]
    assert "if (stale.length)" in between, between
    assert "return {" in between, between


def test_dedupe_collapses_a_real_duplicate_and_repoints_its_references():
    """Exercised end to end against a real tree rather than asserted about the
    source, because the failure that matters here is a file deleted while some
    reference still names it -- which no reading of the code can rule out."""
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        assets = root / "_ffc-assets" / "h" / "up"
        assets.mkdir(parents=True)
        body = b"VIDEO" * 2000
        (assets / "Characters.mp4").write_bytes(body)
        (assets / "Characters__1.mp4").write_bytes(body)
        (root / "index.html").write_text(
            '<video src="./_ffc-assets/h/up/Characters__1.mp4"></video>',
            encoding="utf-8",
        )

        proc = subprocess.run(
            [
                "node",
                str(REPO_ROOT / "scripts" / "dedupe-capture-assets.mjs"),
                "--site",
                forward_slashes(str(root)),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=child_env(),
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        assert proc.returncode == 0, out
        assert "1 duplicate asset(s) collapsed" in out, out

        assert (assets / "Characters.mp4").exists()
        assert not (assets / "Characters__1.mp4").exists()
        assert (
            root / "index.html"
        ).read_text(encoding="utf-8") == '<video src="./_ffc-assets/h/up/Characters.mp4"></video>'


def test_dedupe_leaves_same_size_different_content_files_alone():
    """Grouping by size is an optimization, not the decision. If a same-size
    pair were collapsed without comparing bytes, this pass would quietly serve
    one charity's document in place of another."""
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        assets = root / "_ffc-assets" / "h"
        assets.mkdir(parents=True)
        (assets / "a.pdf").write_bytes(b"A" * 4096)
        (assets / "b.pdf").write_bytes(b"B" * 4096)
        (root / "index.html").write_text(
            '<a href="./_ffc-assets/h/a.pdf">a</a><a href="./_ffc-assets/h/b.pdf">b</a>',
            encoding="utf-8",
        )

        proc = subprocess.run(
            [
                "node",
                str(REPO_ROOT / "scripts" / "dedupe-capture-assets.mjs"),
                "--site",
                forward_slashes(str(root)),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=child_env(),
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        assert proc.returncode == 0, out
        assert "no byte-identical assets found" in out, out
        assert (assets / "a.pdf").exists() and (assets / "b.pdf").exists()


def test_the_heal_step_runs_after_the_dedupe_and_before_integration():
    """Order is the whole design. The dedupe RENAMES assets, and this pass
    exists to repair references a rename left behind, so running it first would
    measure a tree the next step is about to change -- and it would report a
    clean bill of health for exactly the damage it is there to find."""
    steps = load_workflow(WORKFLOW)["jobs"]["convert"]["steps"]
    names = [str(s.get("name", "")) for s in steps]

    def only(substring: str) -> int:
        hits = [i for i, n in enumerate(names) if substring.lower() in n.lower()]
        assert len(hits) == 1, f"expected exactly one step matching {substring!r}, got {hits}: {names}"
        return hits[0]

    heal = only("assets the capture no longer has")
    dedupe = only("duplicate assets")
    integrate = only("Integrate the capture")
    assert dedupe < heal < integrate, (dedupe, heal, integrate, names)


def test_the_heal_step_reads_the_same_directory_both_earlier_steps_write():
    """A capture and a reused capture converge on one path. Naming a different
    one would repair nothing and say so in a way that reads like 'there was
    nothing to repair'."""
    run = step_run(WORKFLOW, "convert", "assets the capture no longer has")
    assert '--site "$RUNNER_TEMP/capture/site"' in run, run


def test_the_heal_self_test_gates_every_later_job():
    """This script rewrites a charity's markup. It does not get to run against
    their capture without its own tests having passed first."""
    run = step_run(WORKFLOW, "resolve", "Offline self-tests")
    assert "node scripts/heal-missing-asset-refs.mjs --self-test" in run, run


def test_heal_repoints_a_missing_reference_and_never_invents_one():
    """End to end against a real tree, because the two failures that matter --
    repointing at a file that is not there, and rewriting a reference that was
    fine -- are both invisible to a reading of the source.

    The unresolvable case is asserted in the same tree as the resolvable one on
    purpose: a pass that heals nothing would also leave `vanished.png` alone,
    so neither half is evidence without the other."""
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        assets = root / "_ffc-assets" / "pub.x.org" / "u"
        assets.mkdir(parents=True)
        (assets / "books.jpeg").write_bytes(b"BOOKS")
        (root / "index.html").write_text(
            '<img src="/_ffc-assets/i0.wp.com/pub.x.org/u/books__fit-1280-2C858-ssl-1.jpeg">'
            '<img src="/_ffc-assets/pub.x.org/u/vanished.png">',
            encoding="utf-8",
        )

        proc = subprocess.run(
            [
                "node",
                str(REPO_ROOT / "scripts" / "heal-missing-asset-refs.mjs"),
                "--site",
                forward_slashes(str(root)),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=child_env(),
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        assert proc.returncode == 0, out

        html = (root / "index.html").read_text(encoding="utf-8")
        assert '/_ffc-assets/pub.x.org/u/books.jpeg"' in html, html
        assert "i0.wp.com" not in html, html
        assert '/_ffc-assets/pub.x.org/u/vanished.png' in html, html
        assert "pub.x.org/u/vanished.png" in out, out


def test_heal_cannot_fail_the_run_on_a_reference_it_could_not_repair():
    """Deliberate, and the decision most worth pinning. This pass scans EVERY
    text file in the capture, including pages nothing links to; the
    self-containment gate loads real pages in a real browser and so speaks only
    about references a visitor can reach. Exiting non-zero here would let an
    unreachable stray halt a charity's migration on the gate's behalf, without
    the gate ever having judged it."""
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        (root / "_ffc-assets").mkdir()
        (root / "orphan.html").write_text(
            '<img src="/_ffc-assets/x.org/nothing-has-this.png">', encoding="utf-8"
        )

        proc = subprocess.run(
            [
                "node",
                str(REPO_ROOT / "scripts" / "heal-missing-asset-refs.mjs"),
                "--site",
                forward_slashes(str(root)),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=child_env(),
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        assert proc.returncode == 0, out
        assert "could NOT be resolved" in out, out
        assert "x.org/nothing-has-this.png" in out, out


def test_heal_refuses_a_reference_that_traverses_out_of_the_assets_dir():
    """Copilot's finding on #1355. The reference character class admits `.` and
    `-`, so it admits `..` as a whole segment -- and `join(assetsRoot, ...)`
    normalises the traversal away, so a candidate could be probed, and a
    rewrite written back into a charity's markup, against a path outside the
    capture. Asserted end to end because the guard has to hold in the scanner,
    not merely in a helper someone could stop calling."""
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        (root / "_ffc-assets" / "x.org").mkdir(parents=True)
        (root / "_ffc-assets" / "x.org" / "a.png").write_bytes(b"A")
        (root / "outside.png").write_bytes(b"OUTSIDE")
        before = (
            '<img src="/_ffc-assets/../outside.png">'
            '<img src="/_ffc-assets/x.org/./a.png">'
            '<img src="/_ffc-assets/x.org/a__v2.png">'
        )
        (root / "index.html").write_text(before, encoding="utf-8")

        proc = subprocess.run(
            [
                "node",
                str(REPO_ROOT / "scripts" / "heal-missing-asset-refs.mjs"),
                "--site",
                forward_slashes(str(root)),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=child_env(),
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        assert proc.returncode == 0, out

        html = (root / "index.html").read_text(encoding="utf-8")
        # The two traversal forms are untouched and never reported either way.
        assert "/_ffc-assets/../outside.png" in html, html
        assert "/_ffc-assets/x.org/./a.png" in html, html
        assert "outside.png" not in out, out
        # ...and the ordinary reference beside them is still healed, so this is
        # not passing merely because the whole pass did nothing.
        assert '/_ffc-assets/x.org/a.png"' in html, html
        assert "a__v2.png" not in html.replace("a__v2.png.bak", ""), html


def test_the_second_heal_runs_after_conversion_and_before_the_size_gate():
    """Two passes, and the second is the one that judges what ships. Run
    35733489308 proved the first is not enough on its own: the capture pass
    repaired 18 of 23 broken references and the gate still 404'd on one it had
    never seen, because that reference does not exist as a literal in the
    capture -- the conversion writes it. Asserted in BOTH jobs, because
    `deliver` re-runs the conversion and is what actually pushes."""
    wf = load_workflow(WORKFLOW)
    for job in ("convert", "deliver"):
        names = [str(s.get("name", "")) for s in wf["jobs"][job]["steps"]]

        def only(substring: str) -> int:
            hits = [i for i, n in enumerate(names) if substring.lower() in n.lower()]
            assert len(hits) == 1, f"{job}: expected one step matching {substring!r}, got {hits}: {names}"
            return hits[0]

        convert = only("Convert the capture into real app routes")
        second_heal = only("conversion left pointing at nothing")
        size_gate = only("must be publishable")
        assert convert < second_heal < size_gate, (job, convert, second_heal, size_gate)


def test_the_second_heal_resolves_against_public_and_scans_the_generated_routes():
    """The assets and the references live in DIFFERENT directories once the
    capture is integrated. Pointing --site at the repo root would look for
    `_ffc-assets` where there is none, so every reference it found would be
    reported unresolved -- a wall of names nobody can act on, still exiting 0;
    omitting `--scan ffc-ex/src` would never read the generated routes and
    would report a clean tree for the files the second pass exists to fix.
    Neither mistake fails the run."""
    for job in ("convert", "deliver"):
        run = step_run(WORKFLOW, job, "conversion left pointing at nothing")
        assert "--site ffc-ex/public" in run, (job, run)
        assert "--scan ffc-ex/public" in run, (job, run)
        assert "--scan ffc-ex/src" in run, (job, run)


def test_heal_walks_a_next_checkout_without_touching_node_modules():
    """This pass REWRITES what it walks, and the second invocation points it at
    a Next.js checkout. Walking node_modules there would be slow and dangerous;
    walking `out/` would rewrite build output, which the next build discards --
    making the pass look effective while the source stayed broken."""
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        (root / "public" / "_ffc-assets" / "x.org").mkdir(parents=True)
        (root / "public" / "_ffc-assets" / "x.org" / "hero.jpg").write_bytes(b"H")
        (root / "src").mkdir()
        (root / "src" / "page.tsx").write_text(
            'const a = "/_ffc-assets/x.org/hero__fit-9.jpg";', encoding="utf-8"
        )
        # Inside src/, which IS scanned. Placed beside it they would be skipped
        # for being out of range rather than by the guard, and the assertion
        # below would hold with SKIP_DIRS deleted.
        for skipped in ("node_modules", "out", ".next"):
            (root / "src" / skipped).mkdir()
            (root / "src" / skipped / "f.js").write_text(
                'const a = "/_ffc-assets/x.org/hero__fit-9.jpg";', encoding="utf-8"
            )

        proc = subprocess.run(
            [
                "node",
                str(REPO_ROOT / "scripts" / "heal-missing-asset-refs.mjs"),
                "--site",
                forward_slashes(str(root / "public")),
                "--scan",
                forward_slashes(str(root / "public")),
                "--scan",
                forward_slashes(str(root / "src")),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=child_env(),
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        assert proc.returncode == 0, out

        assert '"/_ffc-assets/x.org/hero.jpg"' in (root / "src" / "page.tsx").read_text(
            encoding="utf-8"
        ), out
        for skipped in ("node_modules", "out", ".next"):
            assert "hero__fit-9.jpg" in (root / "src" / skipped / "f.js").read_text(
                encoding="utf-8"
            ), skipped


def test_heal_self_tests_cover_the_escaped_and_unresolvable_cases():
    """A source-text assertion cannot tell a live case from a deleted one, so
    this runs the self-test and requires the cases by name. The escaped
    spelling is the one that matters most: WordPress inlines JSON inside
    <script>, where every slash arrives as `\\/`, and a plain-literal matcher
    reads such a document as containing no references at all -- silently, and
    in the reassuring direction."""
    proc = subprocess.run(
        ["node", str(REPO_ROOT / "scripts" / "heal-missing-asset-refs.mjs"), "--self-test"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=child_env(),
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, out[-2000:]
    for name in (
        "referencesIn finds a JSON-escaped reference",
        "the escaped spelling is repointed too",
        "an unresolvable reference is left exactly as it was",
        "a prefix-sharing neighbour is not rewritten",
        "nothing is ever deleted",
        "referencesIn drops a reference that traverses out of the assets dir",
        "a reference in a generated .tsx route is healed against public/_ffc-assets",
        "node_modules is never walked, let alone rewritten",
    ):
        assert f"PASS {name}" in out, (name, out[-2000:])


def test_heal_repairs_a_reference_written_relative_to_its_own_document():
    """Run 70's diagnostic found a blind spot; this closes it.

    The gate failed on one image; its diagnostic named the file that referenced
    it -- an Elementor stylesheet inside the assets tree -- and the reference
    there is written RELATIVE to that stylesheet. No `_ffc-assets` appears in
    it, so the path-based scanner reads the whole document as containing no
    references, which is why two runs of "every reference resolves" sat beside
    a 404 without contradicting it.

    Required by name from the script's own self-test, because a source-text
    assertion cannot tell a live case from a deleted one. Two of these carry
    more weight than the repair itself: the reference must still be RELATIVE
    afterwards (these sites are served from a project Pages subpath, where an
    absolute `/_ffc-assets/...` breaks), and a token resolving outside the
    assets tree must be ignored rather than guessed at.
    """
    proc = subprocess.run(
        ["node", str(REPO_ROOT / "scripts" / "heal-missing-asset-refs.mjs"), "--self-test"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=child_env(),
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, out[-2000:]
    for name in (
        "a RELATIVE reference to a missing fold is repointed at its sibling",
        "...and it is still RELATIVE afterwards",
        "a RELATIVE reference whose target EXISTS is untouched",
        "a RELATIVE reference with no sibling is left exactly as it was",
        "a RELATIVE token that escapes the assets tree is ignored",
        "a token a slash continues is a path prefix, not a reference",
        "...and the path prefix is left in the document untouched",
        "a real reference is repaired where it stands alone",
        "...and the SAME string is left alone where a slash continues it",
        "isInside accepts a directory whose name merely begins with dots",
        "isInside rejects the parent itself",
        "isInside rejects a sibling of the root",
        "the relative repair is counted, not silently applied",
        "the path-based scan saw nothing here",
        "a second relative run is a no-op",
    ):
        assert f"PASS {name}" in out, (name, out[-2500:])


def test_the_gate_explains_a_missing_asset_instead_of_only_naming_it():
    """A 404 says a file is absent and nothing about why.

    Run 69 is the reason this exists. The gate failed on one asset; the repair
    pass over the same tree had reported every reference it checked as
    resolving; and those two facts together read as "the reference must be
    fine, so something else is wrong". They are not in tension at all -- that
    pass names only references it can PARSE and finds BROKEN, so its silence
    about an asset is equally consistent with never having seen it. The
    decisive question -- is this name written down anywhere in the export? --
    had no answer anywhere in the log.

    The cases are required BY NAME from the script's own self-test, because a
    source-text assertion cannot tell a live case from a deleted one. The
    relative-reference case is the load-bearing one: it is the shape a
    path-based scanner cannot see, and therefore the shape this exists for.
    """
    proc = subprocess.run(
        ["node", str(REPO_ROOT / "scripts" / "verify-no-legacy.mjs"), "--self-test"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=child_env(),
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, out[-2000:]
    for name in (
        "explainMissingAsset says a missing file is not on disk",
        "explainMissingAsset finds the sibling that shares the folded base name",
        "explainMissingAsset finds an ABSOLUTE reference by basename",
        "explainMissingAsset finds a RELATIVE reference the path scanner cannot see",
        "explainMissingAsset does not claim a BINARY neighbour mentions it",
        "explainMissingAsset reports a file that IS on disk",
        "explainMissingAsset refuses a path that escapes the served dir",
        "explainMissingAsset does not read a file bigger than the whole byte budget",
        "explainMissingAsset says so when the byte budget stopped it",
    ):
        assert f"ok   {name}" in out, (name, out[-2000:])


def test_the_gate_diagnostic_cannot_change_a_verdict():
    """It runs on the failure path and only reports. If it could decide
    anything, a bug in a diagnostic would become a bug in the gate -- and this
    gate is the only check that can see a live-origin dependency."""
    gate = (REPO_ROOT / "scripts" / "verify-no-legacy.mjs").read_text(encoding="utf-8")
    start = gate.index("export async function explainMissingAsset")
    end = gate.index("function arg(", start)
    body = gate[start:end]
    for forbidden in ("process.exitCode", "process.exit(", "verdictFor", "fatal"):
        assert forbidden not in body, forbidden
    # And it is consulted only where a failure has already been recorded, so an
    # export with nothing wrong never pays for the walk.
    assert "if (dir && missingPaths.size) {" in gate


def test_heal_refuses_an_argument_that_would_silently_narrow_the_scan():
    """A `--scan` that does not take is worse than one that errors.

    The pass reports what it could not repair, so a root it never read costs
    nothing visible: it prints a smaller total, no unresolved names, and exits
    0. That reads exactly like a healthy tree. Three spellings reach that
    state -- a trailing `--scan`, a `--scan` swallowed by the next flag, and a
    `--scan` pointed at a FILE (which satisfies existsSync and then walks to
    nothing) -- so each must be refused BY NAME rather than ignored.

    Every case asserts the message as well as the exit code. `rc == 2` alone
    cannot tell a refusal from a node that failed to start, and this module
    has already shipped one test that went green for exactly that reason
    (CLAUDE.md, 2026-07-29).
    """
    heal = str(REPO_ROOT / "scripts" / "heal-missing-asset-refs.mjs")

    def run(*args: str) -> tuple[int, str]:
        proc = subprocess.run(
            ["node", heal, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=child_env(),
        )
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")

    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        (root / "public" / "_ffc-assets").mkdir(parents=True)
        (root / "src").mkdir()
        (root / "src" / "page.tsx").write_text("const a = 1;", encoding="utf-8")
        a_file = root / "src" / "page.tsx"

        site = forward_slashes(str(root / "public"))
        src = forward_slashes(str(root / "src"))
        the_file = forward_slashes(str(a_file))

        # The positive control comes FIRST and is not optional: a script that
        # returned 2 for everything would satisfy every case below.
        rc, out = run("--site", site, "--scan", src)
        assert rc == 0, out

        for args, needle in (
            (("--site", site, "--scan"), "--scan requires a directory"),
            (("--site", site, "--scan", "--dry-run"), "--scan requires a directory"),
            (("--site", site, "--scan", the_file), "is not a directory"),
            (("--site",), "--site requires a directory"),
            (("--site", the_file), "is not a directory"),
            (("--scan", src), "--site is required"),
        ):
            rc, out = run(*args)
            assert rc == 2, (args, rc, out)
            assert needle in out, (args, needle, out)


def test_ffc_footer_treats_the_templates_candid_profile_as_unset():
    """The Single Page template now ships FFC's own shareable app.candid.org
    link (Candid id 9326392) as its default guidestar.profileUrl, not the old
    EIN-based guidestar.org URL. A converted site that never set its own must
    not link FFC's profile as the charity's. The id is assembled so the
    charity repo's check-drift scan does not flag this file."""
    src = (REPO_ROOT / "assets" / "ffc-footer.tsx").read_text(encoding="utf-8")
    assert "9326392" not in src, "FFC's Candid id must be assembled, not a literal"
    assert "isTemplateProfile(profileUrl)" in src
    start = src.index("const TEMPLATE_EIN")
    end = src.index("/**", src.index("function isTemplateProfile"))
    js = re.sub(r"\(url: string \| undefined\): boolean", "(url)", src[start:end])
    cases = {
        "https://www.guidestar.org/profile/46-2471893": True,
        "https://app.candid.org/profile/9326392/free-for-charity/?pkId=x&isActive=true": True,
        "https://app.candid.org/profile/9326392": True,
        "https://app.candid.org/profile/93263920/other/?pkId=y": False,
        "https://app.candid.org/profile/16766185/ritual-azteca-inc/?pkId=z": False,
        "": False,
    }
    script = js + "\nconst cases = " + json.dumps(list(cases)) + ";\n" + (
        "process.stdout.write(JSON.stringify(cases.map((u) => isTemplateProfile(u))))"
    )
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8")
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == list(cases.values()), (out.stdout, cases)


def test_ffc_footer_renders_pending_fields_as_plain_text_placeholders():
    """The migration footer honours `siteConfig.pending` (FFC-EX-iwilf.org#6).

    Workflow 706 copies assets/ffc-footer.tsx into charity repos, so a
    regenerated footer must keep the "awaiting information" placeholders the
    template footers render for a pending EIN / Candid profile. It is copied
    into repos whose site.config may predate `pending`, so it must read it
    defensively and inline the text rather than import PENDING_TEXT/isPending.
    Rendered and type-checked against both template PR branches when written
    (FFC-IN-Footer_Only_Template#171); this pins the source shape.
    """
    src = (REPO_ROOT / "assets" / "ffc-footer.tsx").read_text(encoding="utf-8")
    assert "const PENDING_TEXT = 'Awaiting information from the charity'" in src, src[:400]
    assert "(siteConfig as unknown as { pending?: readonly string[] }).pending" in src
    imports = [ln for ln in src.splitlines() if ln.startswith("import ")]
    assert not any("PENDING_TEXT" in ln or "isPending" in ln for ln in imports), imports
    assert "isPending('ein')" in src and "isPending('guidestar')" in src, src
    # Placeholders are plain text: they sit outside the Candid <a>.
    for marker in ("EIN: {PENDING_TEXT}", "Candid / GuideStar profile: {PENDING_TEXT}"):
        at = src.index(marker)
        before = src[:at]
        assert before.count("<a") == before.count("</a>"), marker
    css = (REPO_ROOT / "assets" / "ffc-footer.css").read_text(encoding="utf-8")
    assert ".ffc-footer__pending" in css, css[:400]


def test_ffc_footer_links_to_the_repos_manage_this_site_section():
    """The migration footer carries "Manage this site" like the template footers
    and workflow 702's strip do (vpmin.org and newheightseducation.org were
    converted without it). It is copied into repos that may predate the
    template's `@/lib/manage-this-site`, so it must work the link out itself."""
    src = (REPO_ROOT / "assets" / "ffc-footer.tsx").read_text(encoding="utf-8")
    imports = [ln for ln in src.splitlines() if ln.startswith("import ")]
    assert not any("manage-this-site" in ln for ln in imports), imports
    start = src.index("function manageThisSiteHref")
    end = src.index("export default function FfcFooter")
    js = src[start:end].replace("(): string | null", "()")
    url = "https://github.com/FreeForCharity/FFC-EX-example.org#manage-this-site"
    cases = [
        ({"GITHUB_REPOSITORY": "FreeForCharity/FFC-EX-example.org"}, url),
        ({"NEXT_PUBLIC_GITHUB_REPOSITORY": "FreeForCharity/FFC-EX-example.org"}, url),
        ({}, None),
        ({"GITHUB_REPOSITORY": 'x/y"><script>'}, None),
    ]
    for env, want in cases:
        # CI itself sets GITHUB_REPOSITORY, so both names are blanked explicitly.
        overrides = {"GITHUB_REPOSITORY": "", "NEXT_PUBLIC_GITHUB_REPOSITORY": "", **env}
        out = subprocess.run(
            ["node", "-e", js + "process.stdout.write(JSON.stringify(manageThisSiteHref()))"],
            capture_output=True, text=True, encoding="utf-8", env=child_env(**overrides),
        )
        assert out.returncode == 0, out.stderr
        assert json.loads(out.stdout) == want, (env, out.stdout)
    after = src[src.index("{' | Supported by '}"):]
    assert after.index("href={manageHref}") < after.index("{' | A project of '}"), after[:600]
    assert "Manage this site\n" in after


# --- a dispatch input is validated as a WHOLE value, never per line (#1801) --
#
# `grep` matches per line and `-q` exits 0 on the first match, so a `^…$`
# pattern piped into it bounds the FIRST LINE of a value rather than the value.
# `$GITHUB_OUTPUT` is line-based `key=value` too, which is what makes the pair
# dangerous rather than untidy: a multiline value that clears validation writes
# EXTRA outputs, and on a duplicate key the last line wins.
#
# 706 is the worst place in the repo for that, which is why these are pinned
# separately from 705's: `repo` selects the repository `deliver` checks out
# WRITABLE under an org-wide Key Vault PAT and commits to.


def _error_lines(stdout: str) -> list[str]:
    """Workflow-command lines the runner would actually act on.

    Split on lines deliberately: a rejected value is echoed back (an operator
    needs to see what failed), so the payload's own `::error::` text appears
    inside the message. Escaped, it stays on the message's line; unescaped, it
    becomes a second line and the runner obeys it.
    """
    return [line for line in stdout.splitlines() if line.startswith("::error::")]


def test_a_multiline_target_repo_whose_first_line_is_valid_is_refused():
    """The case neither of 706's two checks could see. `FFC-EX-vpmin.org`
    satisfies the charset pattern on the first line, and the FFC-EX-* allowlist
    is a `case` glob whose `*` spans the newline."""
    proc, outputs = run_resolve(INPUT_REPO="FFC-EX-vpmin.org\n::error::forged")
    assert proc.returncode != 0, f"accepted a multiline target_repo:\n{outputs}"
    assert "single line" in proc.stdout, proc.stdout
    assert "forged" not in outputs, f"forged line reached $GITHUB_OUTPUT:\n{outputs!r}"


def test_a_multiline_target_repo_cannot_forge_the_repo_deliver_checks_out():
    """The severity, not the smell. `repo` is published as a job output, and
    `deliver` interpolates it into a WRITABLE checkout
    (`repository: FreeForCharity/${{ needs.resolve.outputs.repo }}`) holding an
    org-wide PAT. On a duplicate key in `$GITHUB_OUTPUT` the LAST line wins, so
    a forged second `repo=` line does not add noise — it replaces the validated
    destination with one both checks are written to refuse. Measured on the
    step before this change: `repo` resolved to `FFC-IN-ffcadmin.org`, which is
    not in the FFC-EX-* fleet at all."""
    proc, outputs = run_resolve(INPUT_REPO="FFC-EX-vpmin.org\nrepo=FFC-IN-ffcadmin.org")
    assert proc.returncode != 0, f"accepted a repo that overrides its own output:\n{outputs}"
    assert "FFC-IN-ffcadmin.org" not in outputs, (
        f"a repo outside the FFC-EX fleet became the checkout target:\n{outputs!r}"
    )


def test_the_ffc_ex_allowlist_is_reached_only_with_a_single_line_value():
    """AC2, asserted structurally because no payload can prove it. A `case`
    glob cannot be made newline-safe — `*` matches a newline whatever else the
    pattern says — so the ordering IS the control: the one-line check has to
    run before the allowlist, not after it."""
    script = step_run(WORKFLOW, "resolve", "Resolve inputs")
    guard = script.find('require_oneline target_repo "$repo"')
    allowlist = script.find("FFC-EX-*) ;;")
    assert guard != -1, "the target_repo one-line guard is gone:\n" + script[:2000]
    assert allowlist != -1, "the FFC-EX-* allowlist is gone"
    assert guard < allowlist, (
        "the FFC-EX-* allowlist runs before the one-line check, so it is "
        "satisfiable by a first-line prefix again (#1801)"
    )


def test_a_multiline_domain_is_refused():
    proc, outputs = run_resolve(INPUT_DOMAIN="a.org\ndomain=evil.org")
    assert proc.returncode != 0, f"accepted a multiline domain:\n{outputs}"
    assert "evil.org" not in outputs, f"unvalidated host became the job output:\n{outputs!r}"


def test_a_rejected_value_is_escaped_rather_than_emitting_a_second_command():
    """The value stays in the message, so it must be escaped: `%0A`, not a
    newline that turns the dispatcher's payload into its own command line."""
    proc, _ = run_resolve(INPUT_REPO="FFC-EX-a.org\n::error::forged")
    assert proc.returncode != 0, proc.stdout
    assert len(_error_lines(proc.stdout)) == 1, proc.stdout
    assert "%0A" in proc.stdout, proc.stdout


def test_a_multiline_numeric_input_is_refused_rather_than_failing_loudly_and_passing():
    """Measured before the fix: the piped `grep` matched the first line, so the
    bounds were evaluated — and `[ '800\\n…' -lt 1 ]` is not false, it is an
    ERROR. It printed `integer expression expected` to stderr and returned 2,
    which the `||` chain reads as "this bound is satisfied". The step then wrote
    the forged line to `$GITHUB_OUTPUT` while complaining it could not evaluate
    the value: the loudest possible failure, and a pass (L370)."""
    for var, payload in (
        ("INPUT_MAX", "800\n::error::forged"),
        ("INPUT_DELAY", "250\n::error::forged"),
        ("INPUT_MINPCT", "98\n::error::forged"),
        ("INPUT_REUSE_MAX_AGE", "168\n::error::forged"),
        ("INPUT_MAX_PDF_MB", "90\n::error::forged"),
    ):
        proc, outputs = run_resolve(**{var: payload})
        assert proc.returncode != 0, f"{var}: accepted a multiline value:\n{outputs}"
        assert "forged" not in outputs, f"{var}: forged line reached $GITHUB_OUTPUT:\n{outputs!r}"
        assert "integer expression expected" not in proc.stderr, f"{var}: {proc.stderr}"


def test_a_multiline_reuse_run_id_is_refused_rather_than_silently_joined():
    """`tr -d '[:space:]'` made this one safe from the forgery by DELETING the
    newline, which is the fail-open this step's own `trim` comment documents
    for `domain`: `35571249633\\n999` became the single run id `35571249633999`,
    a run nobody named. Refused now, not joined."""
    proc, outputs = run_resolve(INPUT_REUSE_RUN="35571249633\n999")
    assert proc.returncode != 0, f"accepted a multiline run id:\n{outputs}"
    assert "35571249633999" not in outputs, (
        f"two run ids were joined into one that nobody typed:\n{outputs!r}"
    )


def test_a_carriage_return_in_the_target_repo_is_refused():
    """A CR was already refused by the charset pattern, incidentally: `grep`
    keeps `\\r` as part of the line. Pinned because the fix replaces that
    pattern — the new check names CR explicitly instead of inheriting it."""
    proc, outputs = run_resolve(INPUT_REPO="FFC-EX-a.org\r::error::forged")
    assert proc.returncode != 0, f"accepted a CR-bearing target_repo:\n{outputs}"
    assert "forged" not in outputs, outputs


def test_surrounding_whitespace_in_the_rewritten_inputs_is_still_trimmed():
    """The refusal is for an EMBEDDED newline. The three inputs that moved off
    `tr -d '[:space:]'` must still accept a paste's stray space or trailing
    newline, or this fix turns a harmless paste into a failed dispatch."""
    proc, outputs = run_resolve(
        INPUT_REUSE_RUN=" 35571249633 ",
        INPUT_REUSE_MAX_AGE="24\n",
        INPUT_MAX_PDF_MB="  50  ",
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "reuse_run=35571249633" in outputs, outputs
    assert "reuse_max_age_hours=24" in outputs, outputs
    assert "max_pdf_mb=50" in outputs, outputs


def test_a_newline_separated_ignore_list_is_still_accepted():
    """The flip side of the rule: whitespace is a documented SEPARATOR for this
    one input, so refusing a newline outright would reject a pasted list."""
    proc, outputs = run_resolve(INPUT_IGNORE="b.org\nc.org")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "ignore_hosts=b.org,c.org" in outputs, outputs


def test_no_dispatcher_value_is_validated_through_a_piped_grep():
    """Reintroduction guard, over the LIVE step body rather than a copy of it.
    Every anchored pattern in this step must be applied with bash's `=~`, which
    bounds the whole string. A piped `grep -qE '^…$'` reads as an equivalent
    spelling and is not one."""
    script = step_run(WORKFLOW, "resolve", "Resolve inputs")
    offenders = [
        line.strip()
        for line in script.splitlines()
        if "grep -q" in line and ("'^" in line or '"^' in line) and not line.lstrip().startswith("#")
    ]
    assert not offenders, "per-line validation of a whole value (#1801):\n" + "\n".join(offenders)


def test_every_published_output_passed_the_one_line_guard():
    """The scope check. `resolve` publishes 16 job outputs, and the forgery
    vector is open on any dispatch-derived one that is not checked — so this
    asserts the SET, not a sample. `cname_domain` is derived from `repo`,
    `ignore_hosts` is assembled from per-entry-validated tokens, and
    `mounts`/`mount_count` come from a parser that splits on `/\\r?\\n/` and
    awk's `printf` with no newline, so each of those is one line by
    construction; the rest are raw dispatch values and must be named."""
    script = step_run(WORKFLOW, "resolve", "Resolve inputs")
    guarded = set(re.findall(r"require_oneline (\w+) ", script))
    for name in (
        "domain",
        "target_repo",
        "contact_email",
        "publish_domain",
        "mode",
        "min_capture_percent",
        "max_items",
        "delay_ms",
        "include_posts",
        "reuse_capture_from_run",
        "reuse_max_age_hours",
        "max_pdf_mb",
    ):
        assert name in guarded, f"{name} is published but never checked for a newline: {guarded}"


# Built HERE, at the end of the module, and not one line earlier. This is a
# snapshot of `globals()` taken where it appears, so a roster placed mid-file
# silently omits every test defined below it -- this module defined 108 and ran
# 97 that way, reporting a clean green over a suite 11 tests smaller than the
# one in the file. Nothing in the module's own output can show that; only
# run_all.py's roster guard catches it, as "defines N but reported M" (L194).
# Keep this line last.
TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_")]


if __name__ == "__main__":
    harden_report_streams()
    failures = []
    for t in TESTS:
        try:
            t()
            print(f"  PASS {t.__name__}")
        except Exception as exc:  # noqa: BLE001
            failures.append((t.__name__, exc))
            print(f"  FAIL {t.__name__}: {exc}")
    if failures:
        sys.exit(1)
