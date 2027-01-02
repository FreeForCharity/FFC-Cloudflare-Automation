"""Workflow 120 takes a site out of the new volunteers' group as it goes live (#2190).

Runs the shipped step text with fake `az` and `gh`. What matters: the right repository is sent, the
domain is connected right after, and no failure here can stop a go-live halfway.
"""

from __future__ import annotations

import pathlib
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_extract import child_env, load_workflow, step_run
from wf_report import harden_report_streams

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
WORKFLOW = "120-bulk-cutover-to-github-pages.yml"
JOB = "post-cutover-smoke"
STEP = "Take the site out of the pre-published group"
TEAM = "orgs/FreeForCharity/teams/pre-published-sites/repos/FreeForCharity/FFC-EX-"

AZ = '#!/usr/bin/env bash\n[ "$AZ_FAILS" = 1 ] && exit 1\necho team-secret\n'
# Like the real one, `gh` puts its error on stdout and exits 1.
GH = """#!/usr/bin/env bash
echo "$GH_TOKEN $*" >> "$CALLS"
case "$*" in
  *-gone.org) echo 'gh: Not Found (HTTP 404)'; exit 1 ;;
  *-denied.org) echo 'gh: Must have admin rights (HTTP 403)'; exit 1 ;;
esac
"""


def run_step(domains: str, az_fails: str = "0") -> tuple[int, str, list[str]]:
    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        for name, body in (("az", AZ), ("gh", GH)):
            (root / name).write_text(body, encoding="utf-8")
            (root / name).chmod(0o755)
        calls = root / "calls"
        calls.touch()
        env = child_env(
            root, root, IN_DOMAINS=domains, CALLS=str(calls), AZ_FAILS=az_fails, GH_TOKEN="repo-secret"
        )
        proc = subprocess.run(
            ["bash", "-e", "-c", step_run(WORKFLOW, JOB, STEP)],
            env=env,
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )
        return proc.returncode, proc.stdout, calls.read_text(encoding="utf-8").splitlines()


def test_each_domain_leaves_the_group_with_the_team_credential():
    rc, out, calls = run_step("one.org, two.org")
    assert rc == 0, out
    assert calls == [f"team-secret api -X DELETE {TEAM}{d}" for d in ("one.org", "two.org")], calls
    assert "::add-mask::team-secret" in out and "::warning::" not in out, out


def test_a_site_or_group_that_is_not_there_is_quiet():
    rc, out, _ = run_step("was-gone.org")
    assert rc == 0 and "::warning::" not in out and "was not in" in out, out


def test_a_refusal_warns_and_the_go_live_carries_on():
    rc, out, calls = run_step("is-denied.org,two.org")
    assert rc == 0 and len(calls) == 2, (rc, calls)
    assert "::warning::is-denied.org may still be in" in out and "761" in out, out


def test_no_credential_warns_and_the_go_live_carries_on():
    rc, out, calls = run_step("one.org", az_fails="1")
    assert rc == 0 and calls == [] and "::warning::" in out, (rc, calls, out)


def test_it_runs_just_before_the_domain_is_connected_and_never_in_a_preview():
    job = load_workflow(WORKFLOW)["jobs"][JOB]
    names = [s.get("name") or "" for s in job["steps"]]
    assert names.index("Bind Pages custom domain + cert kick (post-DNS)") == names.index(STEP) + 1
    assert "inputs.dry_run != true" in job["if"] and "if" not in job["steps"][names.index(STEP)]


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_")]

if __name__ == "__main__":
    harden_report_streams()
    failures = 0
    for t in TESTS:
        try:
            t()
            print(f"  PASS {t.__name__}")
        except AssertionError as exc:
            failures += 1
            print(f"  FAIL {t.__name__}: {exc}")
    sys.exit(1 if failures else 0)
