"""Tests for workflow 759 (Repo - CodeQL Scan Switch) and its script.

Turning CodeQL default setup off leaves a repo unscanned until its own scan has
passed, so what matters here is the way back. The script runs against an
in-memory GitHub (`FakeGitHub`) that keeps each repo's default setup, and every
failure case asserts on the setup the repo ENDS with, not on a message.
"""

from __future__ import annotations

import base64
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_extract import find_step, load_workflow  # noqa: E402
from wf_report import harden_report_streams  # noqa: E402

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
WF_FILE = "759-repo-codeql-scan-switch.yml"
REPO = "FFC-IN-example.org"

_spec = importlib.util.spec_from_file_location("codeql_scan_switch", REPO_ROOT / "scripts" / "codeql-scan-switch.py")
sw = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sw)

SCAN = """name: CodeQL
on:
  pull_request:
  merge_group:
  push:
    branches: [main]
  schedule:
    - cron: '20 6 * * 1'
jobs:
  analyze:
    strategy:
      matrix:
        language: [actions, javascript-typescript]
    steps:
      - uses: github/codeql-action/init@v4
      - uses: github/codeql-action/analyze@v4
"""


class FakeGitHub:
    """Just enough of one repo: default setup, its scan workflow and one run."""

    def __init__(self, **over):
        self.info = {"visibility": "public", "archived": False, "default_branch": "main"}
        self.setup = {
            "state": "configured",
            "languages": ["actions", "javascript", "javascript-typescript", "typescript"],
            "query_suite": "extended",
            "threat_model": "remote_and_local",
            "runner_type": "standard",
        }
        self.allow_advanced = True
        self.scan = SCAN
        self.sha = "a" * 40
        self.attempt = 1
        self.conclusion = "success"  # how a repeated scan ends
        self.sticky = False  # True: the organization holds default setup on
        self.comes_back = False  # True: default setup returns while the scan runs
        self.conflicts = 0  # how many PATCH calls answer 409 first
        self.kill_on_rerun = False
        self.calls: list[tuple[str, str]] = []
        self.patches: list[dict] = []
        self.__dict__.update(over)

    def __call__(self, method, path, body=None):
        self.calls.append((method, path))
        base = f"repos/FreeForCharity/{REPO}"
        assert path.startswith(base), path
        rest = path[len(base) :]
        if method == "PATCH":
            assert rest == "/code-scanning/default-setup", rest
            if self.conflicts:
                self.conflicts -= 1
                raise sw.ApiError("HTTP 409: Conflict", 409)
            self.patches.append(body)
            if body["state"] == "configured":
                self.setup |= body
            elif not self.sticky:
                self.setup["state"] = "not-configured"
            return {}
        if method == "POST":
            assert rest == "/actions/runs/7/rerun", rest
            if self.kill_on_rerun:
                raise KeyboardInterrupt
            self.attempt += 1
            if self.comes_back:
                self.setup["state"] = "configured"
            return {}
        assert method == "GET", method
        if rest == "":
            return self.info
        if rest == "/code-scanning/default-setup":
            return dict(self.setup)
        if rest == "/code-security-configuration":
            return {"configuration": {"enforcement": "enforced", "code_scanning_options": {"allow_advanced": self.allow_advanced}}}
        if rest.startswith("/commits/"):
            return {"sha": self.sha}
        if rest.startswith("/contents/"):
            if self.scan is None:
                raise sw.ApiError("HTTP 404: Not Found", 404)
            return {"content": base64.b64encode(self.scan.encode()).decode()}
        if rest.startswith("/actions/workflows/codeql.yml/runs"):
            return {"workflow_runs": [{"id": 7, "event": "pull_request"}, {"id": 9, "event": "schedule"}]}
        if rest == "/actions/runs/7":
            return {"run_attempt": self.attempt, "status": "completed", "conclusion": self.conclusion}
        raise AssertionError(f"unexpected read {rest}")


@contextlib.contextmanager
def session(fake: FakeGitHub, mode: str = "switch", **env):
    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        saved, old_env = (sw.gh, sw.sleep), dict(os.environ)
        sw.gh, sw.sleep = fake, lambda _s: None
        os.environ.update(
            IN_ORG="FreeForCharity",
            IN_REPOS=REPO,
            IN_MODE=mode,
            IN_BRANCH="claude/codeql-on-open",
            STATE_FILE=str(root / "state.json"),
            GITHUB_OUTPUT=str(root / "out.txt"),
            GITHUB_STEP_SUMMARY=str(root / "sum.md"),
        )
        os.environ.update(env)
        try:
            yield root
        finally:
            sw.gh, sw.sleep = saved
            os.environ.clear()
            os.environ.update(old_env)


def run(fn) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = fn()
    return rc, out.getvalue()


def plan(root: pathlib.Path) -> tuple[int, str, list]:
    rc, out = run(sw.cmd_plan)
    text = (root / "out.txt").read_text(encoding="utf-8") if (root / "out.txt").exists() else ""
    ready = json.loads(text.split("ready=", 1)[1]) if "ready=" in text else []
    return rc, out, ready


def switch(fake: FakeGitHub) -> tuple[int, int, str]:
    """plan, apply, then the always() rollback. Returns (apply rc, rollback rc, log)."""
    with session(fake) as root:
        _, first, ready = plan(root)
        os.environ["IN_PLAN"] = json.dumps(ready)
        rc, second = run(sw.cmd_apply)
        back, third = run(sw.cmd_rollback)
        return rc, back, first + second + third


# --- plan ---------------------------------------------------------------------


def test_plan_is_ready_records_the_setup_and_changes_nothing():
    fake = FakeGitHub()
    with session(fake) as root:
        rc, out, ready = plan(root)
    assert rc == 0, out
    assert ready[0]["record"] == {
        "languages": ["actions", "javascript-typescript"],
        "query_suite": "extended",
        "threat_model": "remote_and_local",
        "runner_type": "standard",
    }, ready
    assert f"759-record: {REPO}" in out
    assert {m for m, _ in fake.calls} == {"GET"}, fake.calls


def _blocked(fake: FakeGitHub, words: str) -> None:
    with session(fake) as root:
        rc, out, ready = plan(root)
    assert rc == 0 and ready == [], out
    assert "blocked - " in out and words in out, out


def test_plan_blocks_a_scan_that_covers_less():
    _blocked(FakeGitHub(scan=SCAN.replace("actions, javascript", "javascript")), "does not scan actions")
    _blocked(FakeGitHub(scan=SCAN.replace("  pull_request:\n", "")), "no pull_request trigger")
    _blocked(FakeGitHub(scan=SCAN.replace("  schedule:\n    - cron: '20 6 * * 1'\n", "")), "no schedule trigger")
    _blocked(FakeGitHub(scan=SCAN + "        continue-on-error: true\n"), "continue-on-error")
    _blocked(FakeGitHub(scan=SCAN.replace("analyze@v4", "init@v4")), "does not run CodeQL")
    _blocked(FakeGitHub(scan=None), "could not read it")


def test_a_commented_out_trigger_does_not_count():
    _blocked(FakeGitHub(scan=SCAN.replace("  push:", "#  push:")), "no push trigger")


def test_plan_blocks_what_the_organization_does_not_allow():
    _blocked(FakeGitHub(allow_advanced=False), "does not allow a repo's own scan")


def test_plan_blocks_private_and_archived_repos():
    _blocked(FakeGitHub(info={"visibility": "private", "archived": False, "default_branch": "main"}), "public repos only")
    _blocked(FakeGitHub(info={"visibility": "public", "archived": True, "default_branch": "main"}), "archived")


def test_bad_inputs_fail_before_any_call():
    for env in (
        {"IN_REPOS": ""},
        {"IN_REPOS": "someone-elses-repo"},
        {"IN_REPOS": "FFC-EX-a.org/../../x"},
        {"IN_REPOS": ",".join(f"FFC-EX-a{i}.org" for i in range(6))},
        {"IN_BRANCH": "a/../../b"},
        {"IN_MODE": "off"},
    ):
        fake = FakeGitHub()
        with session(fake, **env) as root:
            rc, out, _ = plan(root)
        assert rc == 1 and "::error::" in out, (env, out)
        assert fake.calls == [], (env, fake.calls)


# --- switch -------------------------------------------------------------------


def test_a_passing_scan_leaves_default_setup_off():
    fake = FakeGitHub()
    rc, back, out = switch(fake)
    assert (rc, back) == (0, 0), out
    assert fake.setup["state"] == "not-configured"
    assert fake.patches == [{"state": "not-configured"}], fake.patches
    assert "its own scan passed" in out


def _undone(fake: FakeGitHub, words: str) -> None:
    rc, back, out = switch(fake)
    assert rc == 1 and back == 0, out
    assert words in out, out
    assert fake.setup["state"] == "configured", out
    assert fake.patches[-1] == {
        "state": "configured",
        "languages": ["actions", "javascript-typescript"],
        "query_suite": "extended",
        "threat_model": "remote_and_local",
    }, fake.patches


def test_a_failing_scan_puts_default_setup_back_as_it_was():
    _undone(FakeGitHub(conclusion="failure"), "its own scan ended as failure")


def test_a_change_the_organization_overrides_is_reported_and_undone():
    _undone(FakeGitHub(sticky=True), "did not stay off")
    _undone(FakeGitHub(comes_back=True), "came back on by itself")


def test_a_run_killed_mid_switch_is_still_undone():
    fake = FakeGitHub(kill_on_rerun=True)
    with session(fake) as root:
        _, _, ready = plan(root)
        os.environ["IN_PLAN"] = json.dumps(ready)
        try:
            run(sw.cmd_apply)
            raise AssertionError("the fake was meant to interrupt apply")
        except KeyboardInterrupt:
            pass
        assert fake.setup["state"] == "not-configured"
        rc, out = run(sw.cmd_rollback)
    assert rc == 0 and fake.setup["state"] == "configured", out


def test_a_repo_that_changed_after_the_plan_is_left_alone():
    fake = FakeGitHub()
    with session(fake) as root:
        _, _, ready = plan(root)
        os.environ["IN_PLAN"] = json.dumps(ready)
        fake.sha = "b" * 40
        rc, out = run(sw.cmd_apply)
        back, _ = run(sw.cmd_rollback)
    assert (rc, back) == (1, 0) and "changed since the plan" in out, out
    assert fake.patches == [], fake.patches


def test_a_conflict_is_retried():
    fake = FakeGitHub(conflicts=2)
    rc, _, out = switch(fake)
    assert rc == 0, out


def test_a_failed_rollback_is_loud():
    fake = FakeGitHub(conclusion="failure")
    with session(fake) as root:
        _, _, ready = plan(root)
        os.environ["IN_PLAN"] = json.dumps(ready)
        run(sw.cmd_apply)
        fake.conflicts = 99
        rc, out = run(sw.cmd_rollback)
    assert rc == 1 and "::error::" in out and "NO CodeQL scan" in out, out


# --- restore ------------------------------------------------------------------


def test_restore_turns_default_setup_on():
    fake = FakeGitHub()
    fake.setup["state"] = "not-configured"
    with session(fake, mode="restore") as root:
        _, out, ready = plan(root)
        assert [e["repo"] for e in ready] == [REPO], out
        os.environ["IN_PLAN"] = json.dumps(ready)
        rc, out = run(sw.cmd_apply)
    assert rc == 0 and fake.setup["state"] == "configured", out


# --- workflow shape -----------------------------------------------------------


def test_dry_run_is_the_default_and_never_reaches_the_gate():
    wf = load_workflow(WF_FILE)
    triggers = wf.get("on") or wf.get(True)
    assert triggers["workflow_dispatch"]["inputs"]["dry_run"]["default"] is True
    assert set(triggers) == {"workflow_dispatch"}
    assert wf["jobs"]["plan"]["environment"] == "github-prod-read"
    assert wf["jobs"]["apply"]["environment"] == "github-prod"
    assert "inputs.dry_run == false" in wf["jobs"]["apply"]["if"]
    assert wf["concurrency"]["cancel-in-progress"] is False


def test_the_way_back_always_runs_and_has_time_to():
    wf = load_workflow(WF_FILE)
    apply = wf["jobs"]["apply"]
    last = apply["steps"][-1]
    assert last["run"].endswith("codeql-scan-switch.py rollback") and last["if"] == "always()"
    step = find_step(wf, "apply", "Apply the plan")
    assert step["timeout-minutes"] < apply["timeout-minutes"]


def test_the_script_changes_only_default_setup_and_its_own_run():
    text = (REPO_ROOT / "scripts" / "codeql-scan-switch.py").read_text(encoding="utf-8")
    writes = [line.strip() for line in text.splitlines() if any(f'gh("{m}"' in line for m in ("PATCH", "POST", "PUT", "DELETE"))]
    assert len(writes) == 2, writes
    assert "/code-scanning/default-setup" in writes[0] and "/rerun" in writes[1], writes


if __name__ == "__main__":
    harden_report_streams()
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except AssertionError as exc:
                failed += 1
                print(f"FAIL {name}: {exc}")
    sys.exit(1 if failed else 0)
