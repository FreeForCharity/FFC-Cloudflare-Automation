"""A run says on its own page what it will do, before anybody is asked to approve it.

On 2026-12-23 Clarke opened a waiting run and wrote: "I cant tell what the run is for or what it
is doing. It needs to eb clear in the summary view and the name". A waiting job has written no log
and no summary, so the words must come from a job that needs no approval, and from the title.

120 has its own tests (test_120_ready_check.py). These hold the seven others that hid their target.
"""

from __future__ import annotations

import pathlib
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_extract import child_env, load_workflow  # noqa: E402
from wf_report import harden_report_streams  # noqa: E402

W119 = "119-bulk-staging-cname-github-pages.yml"
W301 = "301-m365-domain-preflight.yml"
W304 = "304-m365-dkim-enable.yml"
W506 = "506-google-fleet-telemetry-reachability.yml"
W720 = "720-create-repo.yml"
W732 = "732-bulk-create-repos.yml"
W746 = "746-bulk-enable-pages.yml"
ALL = (W119, W301, W304, W506, W720, W732, W746)
# Environments that open without anybody's approval (docs/workflow-safety-and-approvals.md).
OPEN = {"github-prod-read", "google-prod-read", "cloudflare-prod-read"}
CREATE_720 = {
    "IN_REPO": "FFC-EX-x.org",
    "IN_CNAME": "",
    "IN_TEMPLATE": "FreeForCharity/T",
    "IN_VISIBILITY": "public",
    "IN_PAGES": "false",
    "IN_DOMAIN_TYPE": "apex",
    "IN_FORCE": "false",
    "IN_DRY_RUN": "false",
}


def _run(workflow: str, step_name: str, env: dict, *path: str) -> tuple[int, str, str]:
    jobs = load_workflow(workflow)["jobs"]
    body = next(
        s["run"] for j in jobs.values() for s in j["steps"] if s.get("name") == step_name
    )
    with tempfile.TemporaryDirectory() as td:
        script, summary = pathlib.Path(td) / "s.sh", pathlib.Path(td) / "summary.md"
        script.write_text(body, encoding="utf-8")
        summary.touch()
        proc = subprocess.run(
            ["bash", "-e", str(script)],
            capture_output=True,
            encoding="utf-8",
            env=child_env(*path, GITHUB_STEP_SUMMARY=str(summary), **env),
            timeout=60,
        )
        return proc.returncode, proc.stdout + proc.stderr, summary.read_text(encoding="utf-8")


def test_the_title_opens_with_live_or_not():
    for name in ALL:
        title = load_workflow(name)["run-name"]
        assert re.match(r"(\$\{\{ inputs\.\w+ && 'PREVIEW, \w+ nothing' \|\| 'LIVE' \}\}|LIVE|CHECK ONLY, changes nothing): ", title), (
            f"{name}: {title}"
        )


def test_the_plan_needs_no_approval_and_every_gated_job_waits_for_it():
    for name in ALL:
        jobs = load_workflow(name)["jobs"]
        first = next(iter(jobs))
        body = str(jobs[first])
        assert "GITHUB_STEP_SUMMARY" in body, f"{name}: its first job writes nothing to the page"
        assert jobs[first].get("environment") in OPEN | {None}, name
        assert "needs" not in jobs[first], name
        reached = {first}
        for job_id, job in jobs.items():
            needs = job.get("needs") or []
            needs = [needs] if isinstance(needs, str) else needs
            if job_id != first:
                assert set(needs) & reached, f"{name}: {job_id} can start without the plan"
                reached.add(job_id)


def test_the_plan_names_the_approval_each_job_waits_for():
    """The table is prose in a script; the gates are in the workflow. They must agree."""
    for name in (W301, W304, W720, W732, W746):
        jobs = load_workflow(name)["jobs"]
        text = str(jobs[next(iter(jobs))])
        for n, job in enumerate(jobs.values(), 1):
            assert job["name"].startswith(f"{n}. "), f"{name}: {job['name']}"
            gate = job.get("environment")
            if gate and gate not in OPEN:
                row = re.search(rf"\| {n} \| [^|]+ \| ([^|]+) \|", text)
                assert row and gate in row.group(1), f"{name}: job {n} waits for {gate}"


def test_301_and_304_say_what_they_do_and_refuse_what_is_no_domain():
    code, _, said = _run(W301, "Write the plan", {"IN_DOMAIN": "x.org"})
    assert code == 0 and said.startswith("# CHECK ONLY: this run changes nothing"), said
    code, _, said = _run(W304, "Write the plan", {"IN_DOMAIN": "x.org"})
    assert code == 0 and said.startswith("# LIVE: this run turns on DKIM email signing for x.org")
    assert "`selector1._domainkey`" in said, "a backtick ran as a command"
    for name in (W301, W304):
        for bad in ("", "x", "x.org (changes nothing)", "x.org\nPREVIEW", "$(id).org"):
            code, out, said = _run(name, "Write the plan", {"IN_DOMAIN": bad})
            assert code == 1 and "# " not in said, (name, bad, said)
            assert not bad or bad not in out + said, (name, bad)


def test_506_names_the_sites_or_the_default_list():
    step = "Write what this run does"
    code, _, said = _run(W506, step, {"IN_DOMAINS": "", "IN_DAYS": "28"})
    assert code == 0 and "**Sites:** the default list" in said, said
    code, _, said = _run(W506, step, {"IN_DOMAINS": "a.org, b.org", "IN_DAYS": "7"})
    assert code == 0 and "**Sites:** a.org, b.org\n" in said and "last 7 days" in said, said
    for env in ({"IN_DOMAINS": "a b", "IN_DAYS": "28"}, {"IN_DOMAINS": "", "IN_DAYS": "28; x"}):
        assert _run(W506, step, env)[0] == 1, env


def test_720_says_what_the_repo_will_be():
    code, _, said = _run(W720, "Write the plan", CREATE_720)
    assert code == 0 and said.startswith("# LIVE: this run creates FreeForCharity/FFC-EX-x.org")
    assert "**Website (GitHub Pages):** off" in said and "standard teams" in said, said
    preview = {**CREATE_720, "IN_DRY_RUN": "true", "IN_PAGES": "true", "IN_VISIBILITY": "private"}
    code, _, said = _run(W720, "Write the plan", {**preview, "IN_DOMAIN_TYPE": "staging"})
    assert code == 0 and said.startswith("# PREVIEW: this run creates nothing"), said
    assert "**staging.x.org** is set as its address" in said and "no team gets access" in said
    for bad in ({"IN_REPO": "x.org (dry_run=true)"}, {"IN_CNAME": "not a domain"}):
        assert _run(W720, "Write the plan", {**CREATE_720, **bad})[0] == 1, bad


def test_a_bulk_list_leaves_out_what_is_no_domain_without_repeating_it():
    step = "Parse and check each requested domain"
    for name, env in ((W732, {"IN_FORCE": "true"}), (W746, {})):
        with tempfile.TemporaryDirectory() as td:
            gh = pathlib.Path(td) / "gh"
            gh.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            gh.chmod(0o755)
            env = {**env, "IN_DOMAINS": "safe | approve me", "GITHUB_OUTPUT": f"{td}/out"}
            code, _, said = _run(name, step, env, td)
        assert code == 1 and "not a domain name" in said and "approve me" not in said, said
        assert said.startswith("# LIVE: "), f"{name}: a missing dry_run must read as live"


if __name__ == "__main__":
    harden_report_streams()
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"  PASS {name}")
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print(f"  FAIL {name}: {exc}")
    sys.exit(1 if failed else 0)
