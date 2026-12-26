"""702 hardening after the 2026-12-06 night (docs/702-failure-catalogue.md).

Each test names the failure it prevents:

* the job hit the fixed 30-minute timeout (letsdanceactivities, canadatokeywest)
  -> validated `clone_timeout_minutes` / `job_timeout_minutes` inputs;
* 9 runs died at `npm ci` EUSAGE on plain-HTML repos ten minutes after a gate tap
  -> a seed step, an `npm install` fallback, and build mode in the approver's plan;
* the write PAT was at x-ratelimit-remaining=0 when approved runs started
  -> a budget check BEFORE the gate (read lane) and a wait-for-reset after it;
* `gh pr create` hit the GraphQL limit after the branch was pushed (47616159698)
  -> a REST `POST /pulls` fallback;
* force was needed for the wrong things -> repo checks name other people and
  earlier clones before the gate.
"""

from __future__ import annotations

import pathlib
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_extract import child_env, find_step, forward_slashes, load_workflow, step_run
from wf_report import harden_report_streams

WF = "702-ffc-ex-clone-deploy.yml"


def run_step(job: str, name: str, **env) -> subprocess.CompletedProcess:
    script = step_run(WF, job, name)
    with tempfile.TemporaryDirectory() as td:
        summary = pathlib.Path(td) / "summary.md"
        summary.touch()
        e = child_env(GITHUB_STEP_SUMMARY=str(summary), HOME=td, **env)
        return subprocess.run(["bash", "-c", script], env=e, capture_output=True, text=True,
                              encoding="utf-8", timeout=60, cwd=td)


def steps_of(job: str) -> list[str]:
    return [s.get("name", "") for s in load_workflow(WF)["jobs"][job]["steps"]]


# ---------------------------------------------------------------- timeouts


def test_timeout_inputs_exist_with_defaults():
    inputs = load_workflow(WF)[True]["workflow_dispatch"]["inputs"]
    assert inputs["clone_timeout_minutes"]["default"] == "20", inputs["clone_timeout_minutes"]
    assert inputs["job_timeout_minutes"]["default"] == "60", inputs["job_timeout_minutes"]


def test_the_build_job_timeout_comes_from_the_input():
    job = load_workflow(WF)["jobs"]["build"]
    assert "inputs.job_timeout_minutes" in str(job["timeout-minutes"]), job["timeout-minutes"]


def test_httrack_gets_the_clone_timeout_in_seconds():
    run = step_run(WF, "build", "Clone the live site")
    assert '--timeout "$(( ${IN_CLONE_TIMEOUT:-20} * 60 ))"' in run, run
    step = find_step(load_workflow(WF), "build", "Clone the live site")
    assert step["env"]["IN_CLONE_TIMEOUT"] == "${{ inputs.clone_timeout_minutes }}", step["env"]


def test_valid_timeouts_pass_validation():
    proc = run_step("preflight", "Validate the timeout inputs", IN_CLONE_TIMEOUT="45", IN_JOB_TIMEOUT="120")
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_bad_timeouts_are_refused_before_the_gate():
    for clone, job, why in (
        ("abc", "60", "clone_timeout_minutes must be a whole number"),
        ("20", "500", "job_timeout_minutes must be a whole number"),
        ("20", "5", "job_timeout_minutes must be a whole number"),
        ("60", "60", "must be less than job_timeout_minutes"),
        ("20", "$(id)", "job_timeout_minutes must be a whole number"),
    ):
        proc = run_step("preflight", "Validate the timeout inputs", IN_CLONE_TIMEOUT=clone, IN_JOB_TIMEOUT=job)
        assert proc.returncode != 0, (clone, job, proc.stdout)
        assert why in proc.stdout, (clone, job, proc.stdout)


def test_validation_runs_before_anything_else_in_the_preflight():
    assert steps_of("preflight")[0] == "Validate the timeout inputs", steps_of("preflight")


# ---------------------------------------------------------------- only_paths
# tribute-aviation.com: 8 real pages among 631 spam posts; sitemap seeding pulled
# all 639 and run 47626161540 timed out. only_paths forwards --only.


def test_only_paths_input_defaults_to_the_whole_site():
    inputs = load_workflow(WF)[True]["workflow_dispatch"]["inputs"]
    assert inputs["only_paths"]["default"] == "", inputs["only_paths"]


def test_only_paths_reaches_httrack_as_one_argument_and_only_when_set():
    run = step_run(WF, "build", "Clone the live site")
    assert 'args+=(--only "$IN_ONLY_PATHS")' in run, run
    assert '[ -n "${IN_ONLY_PATHS:-}" ]' in run, run
    step = find_step(load_workflow(WF), "build", "Clone the live site")
    assert step["env"]["IN_ONLY_PATHS"] == "${{ inputs.only_paths }}", step["env"]


def test_only_paths_accepts_plain_site_paths():
    for v in ("", "/,/about-us/,/contact/", "/ , /team", "/wp-content/x.pdf"):
        proc = run_step("preflight", "Validate the timeout inputs", IN_ONLY_PATHS=v)
        assert proc.returncode == 0, (v, proc.stdout + proc.stderr)


def test_only_paths_refuses_a_second_line_before_the_gate():
    # grep checks each line on its own, so "/\nhttps://evil.org/x" passed the
    # pattern and its second line reached the step summary (review of fab547d).
    for v in ("/\nhttps://evil.org/x", "/about/\r\n| force | false |", "/\n"):
        proc = run_step("preflight", "Validate the timeout inputs", IN_ONLY_PATHS=v)
        assert proc.returncode != 0, (v, proc.stdout)
        assert "only_paths must be a single line" in proc.stdout, (v, proc.stdout)


def test_only_paths_refuses_wildcards_urls_and_traversal_before_the_gate():
    for v in ("/blog/*", "https://x.org/", "about-us", "/a/../b", "/a;rm -rf /", "/$(id)"):
        proc = run_step("preflight", "Validate the timeout inputs", IN_ONLY_PATHS=v)
        assert proc.returncode != 0, (v, proc.stdout)
        assert "only_paths must be comma-separated site paths" in proc.stdout, (v, proc.stdout)


def test_the_approvers_plan_names_the_pages_copied():
    run = step_run(WF, "preflight", "Verify target state (exists, not already live)")
    assert "Pages copied" in run and "IN_ONLY_PATHS" in run, run


# ---------------------------------------------------------------- before the gate


def test_preflight_is_on_the_ungated_read_lane():
    job = load_workflow(WF)["jobs"]["preflight"]
    assert job["environment"] == "github-prod-read", job.get("environment")
    body = str(job)
    assert "read-all-cbm-ffc-copilot-mcp-github-pat" in body
    assert "wr-all-cbm" not in body, "the preflight must never load a writer credential"


def test_budget_and_repo_checks_run_before_the_approvers_plan_is_written():
    names = steps_of("preflight")
    budget = next(i for i, n in enumerate(names) if n.startswith("API budget"))
    checks = next(i for i, n in enumerate(names) if n.startswith("Repo checks"))
    verify = next(i for i, n in enumerate(names) if n.startswith("Verify target state"))
    assert budget < checks < verify, names


def test_budget_step_calls_the_script_with_a_floor_and_a_short_wait():
    run = step_run(WF, "preflight", "API budget")
    assert "clone-702-preflight.py budget" in run, run
    assert "--min 300" in run and "--wait-max-seconds 240" in run and "--expect-login clarkemoyer" in run, run


def test_repo_checks_forward_force_and_publish_build_mode():
    run = step_run(WF, "preflight", "Repo checks")
    assert "clone-702-preflight.py repo-checks" in run and '"${force[@]}"' in run, run
    assert '--output "$GITHUB_OUTPUT"' in run, run
    outputs = load_workflow(WF)["jobs"]["preflight"]["outputs"]
    assert outputs["build_mode"] == "${{ steps.repo_checks.outputs.build_mode }}", outputs


def test_the_read_pat_only_reaches_the_steps_that_need_it():
    wf = load_workflow(WF)
    users = [s["name"] for s in wf["jobs"]["preflight"]["steps"] if "READ_GH_TOKEN" in str(s.get("env", {}))]
    assert sorted(users) == sorted(
        [n for n in steps_of("preflight") if n.startswith(("API budget", "Repo checks"))]
    ), users
    verify = find_step(wf, "preflight", "Verify target state")
    assert verify["env"]["GH_TOKEN"] == "${{ github.token }}", verify["env"]


def test_the_approvers_plan_shows_build_mode_and_timeouts():
    run = step_run(WF, "preflight", "Verify target state")
    assert "| Target build mode |" in run and "| Timeouts |" in run, run


# ---------------------------------------------------------------- after the gate


def test_a_spent_budget_after_approval_is_waited_out_not_wasted():
    run = step_run(WF, "publish", "Load the GitHub PAT")
    assert "x-ratelimit-reset:" in run and 'sleep "$wait_s"' in run, run
    assert 'max_wait=600' in run and '-le "$max_wait"' in run, "the wait must be bounded"
    # The rate-limit message still fires if the wait did not help.
    assert "that is a rate limit, not a credential fault" in run, run


def test_seed_step_sits_between_checkout_and_integration_and_needs_no_credential():
    names = steps_of("build")
    i_co = names.index("Check out target FFC-EX repo (read only)")
    i_seed = names.index("Seed the Footer-only template into a plain static repo")
    i_int = names.index("Integrate clone into the Next.js app")
    assert i_co < i_seed < i_int, names
    step = find_step(load_workflow(WF), "build", "Seed the Footer-only template")
    # The publish job refuses a bundle whose .github/ differs from the default branch.
    assert "! -name .github" in step["run"] and "--exclude=./.github" in step["run"], step["run"]
    assert "env" not in step or "GH_TOKEN" not in str(step["env"]), step
    assert "https://github.com/FreeForCharity/FFC-IN-Footer_Only_Template.git" in step["run"], step["run"]


def test_seed_step_leaves_a_next_app_alone():
    with tempfile.TemporaryDirectory() as td:
        ffc = pathlib.Path(td) / "ffc-ex"
        ffc.mkdir()
        (ffc / "package.json").write_text("{}", encoding="utf-8")
        (ffc / "index.html").write_text("keep", encoding="utf-8")
        out = pathlib.Path(td) / "out.txt"
        out.touch()
        script = step_run(WF, "build", "Seed the Footer-only template")
        proc = subprocess.run(["bash", "-c", script], cwd=td, capture_output=True, text=True, encoding="utf-8",
                              env=child_env(GITHUB_OUTPUT=str(out), GITHUB_STEP_SUMMARY=str(out), RUNNER_TEMP=forward_slashes(td)))
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert (ffc / "index.html").read_text(encoding="utf-8") == "keep"
        assert "seeded=false" in out.read_text(encoding="utf-8")


def test_build_uses_npm_install_only_when_there_is_no_lockfile():
    run = step_run(WF, "build", "Verify Next.js static export builds")
    assert "elif [ -f package-lock.json ] || [ -f npm-shrinkwrap.json ]; then\n  npm ci" in run, run
    assert "npm install --no-audit --no-fund" in run, run
    assert run.index("pnpm-lock.yaml") < run.index("\n  npm ci") < run.index("npm install --no-audit"), run


def test_seeded_ffc_identity_is_flagged():
    step = find_step(load_workflow(WF), "build", "Flag FFC identity left in a seeded site.config")
    assert step["if"] == "${{ steps.seed.outputs.seeded == 'true' }}", step["if"]
    assert "46-2471893" in step["run"] and "ffcworkingsite1" in step["run"], step["run"]


def test_pr_create_falls_back_to_rest_when_graphql_is_limited():
    run = step_run(WF, "publish", "Push the branch and open a draft PR")
    assert "gh pr create" in run, run
    assert 'gh api "repos/FreeForCharity/$TARGET_REPO/pulls" --method POST --input -' in run, run
    assert "draft: true" in run, "the REST fallback must still open a DRAFT"
    assert run.index("gh pr create") < run.index("--method POST"), run
    assert "no PR could be opened" in run, run


def test_timeout_inputs_refuse_a_leading_zero():
    # Review on #1936: "08" passed a decimal [ -lt ] check, then the gated job's
    # $(( 08 * 60 )) died as an invalid octal number after the approval was spent.
    run = step_run(WF, "preflight", "Validate the timeout inputs")
    for val, ok in (("08", False), ("010", False), ("0", False), ("8", True), ("170", True)):
        env = child_env(IN_CLONE_TIMEOUT=val, IN_JOB_TIMEOUT="180")
        proc = subprocess.run(["bash", "-c", run], capture_output=True, text=True, encoding="utf-8", env=env)
        assert (proc.returncode == 0) == ok, (val, proc.stdout + proc.stderr)


def test_the_rate_limit_wait_after_the_gate_fits_inside_the_publish_job():
    job = load_workflow(WF)["jobs"]["publish"]
    step = find_step(load_workflow(WF), "publish", "Load the GitHub PAT from Key Vault")
    assert "max_wait=600" in step["run"], step["run"]
    assert int(job["timeout-minutes"]) * 60 >= 600 + 600, job["timeout-minutes"]


def test_720_checks_the_shared_budget_before_its_gate_too():
    wf = load_workflow("720-create-repo.yml")
    pre = wf["jobs"]["preflight"]
    assert pre.get("environment") == "github-prod-read", pre.get("environment")
    assert (pre.get("permissions") or {}).get("id-token") == "write", pre.get("permissions")
    names = [s.get("name", "") for s in pre["steps"]]
    # The plan comes first, so that the page says what was asked even when a check refuses it.
    assert names[:2] == ["Write the plan", "Verify target name is free"], names
    budget = [s for s in pre["steps"] if s.get("name", "").startswith("API budget")]
    assert len(budget) == 1, names
    assert "clone-702-preflight.py budget" in budget[0]["run"] and "--min 300" in budget[0]["run"], budget[0]["run"]
    assert wf["jobs"]["create-repo"].get("needs") == "preflight"
    assert "wr-all-" not in str(pre), "the ungated preflight must not load a write PAT"


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_")]

if __name__ == "__main__":
    harden_report_streams()
    failures = 0
    for t in TESTS:
        try:
            t()
            print(f"  PASS {t.__name__}")
        except AssertionError as e:
            failures += 1
            print(f"  FAIL {t.__name__}: {str(e)[:500]}")
    sys.exit(1 if failures else 0)
