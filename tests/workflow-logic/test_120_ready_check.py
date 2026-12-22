"""120 refuses an unsafe switch before its first approval (scripts/cutover-guard.mjs).

Eight cutovers in December 2026 moved DNS for a repository with no public/CNAME while the rule
against it was written in three documents (ledger L407, L465). These tests hold the wiring: the check
runs first, without a secret or an environment, and nothing that writes can start when it fails.
"""

from __future__ import annotations

import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_extract import load_workflow  # noqa: E402
from wf_report import harden_report_streams  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[2]
GUARD = ROOT / "scripts" / "cutover-guard.mjs"
W120 = "120-bulk-cutover-to-github-pages.yml"
W121 = "121-fleet-cutover-preflight.yml"


def _jobs(name: str) -> dict:
    return load_workflow(name)["jobs"]


def _body(job: dict) -> str:
    return "\n".join(step.get("run", "") for step in job["steps"])


def test_the_guards_own_self_test_passes():
    out = subprocess.run(
        ["node", str(GUARD), "--self-test"], capture_output=True, text=True, timeout=60
    )
    assert out.returncode == 0, out.stdout + out.stderr


def test_the_check_runs_before_any_approval_and_holds_no_secret():
    job = _jobs(W120)["ready-check"]
    assert "environment" not in job, "an environment would put an approval before the check"
    assert "needs" not in job
    assert job["permissions"] == {"contents": "read"}
    assert "secrets." not in str(job) and "azure" not in str(job).lower()
    assert "cutover-guard.mjs" in _body(job)


def test_nothing_that_writes_starts_after_a_refusal():
    jobs = _jobs(W120)
    cname, dns = jobs["cname-flip"], jobs["dns-flip"]
    assert cname["needs"] == ["ready-check"]
    # With no status function in its `if`, a failed need stops the job.
    assert "always()" not in cname["if"]
    assert "ready-check" in dns["needs"]
    assert "always()" in dns["if"] and "needs.ready-check.result == 'success'" in dns["if"]
    assert "needs.dns-flip.result == 'success'" in jobs["post-cutover-smoke"]["if"]


def test_only_a_dry_run_reports_instead_of_refusing():
    body = _body(_jobs(W120)["ready-check"])
    assert body.count("--report-only") == 1
    assert 'if [ "$IN_DRY_RUN" = true ]; then args+=(--report-only); fi' in body


def test_121_shows_the_same_answer_early_and_never_goes_red_for_it():
    job = _jobs(W121)["switch-check"]
    assert "environment" not in job
    assert "cutover-guard.mjs" in _body(job) and "--report-only" in _body(job)


def main() -> int:
    harden_report_streams()
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"  PASS {name}")
            except AssertionError as exc:
                failed += 1
                print(f"  FAIL {name}: {exc}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
