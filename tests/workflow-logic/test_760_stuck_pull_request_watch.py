"""Tests for workflow 760 (Repo - Stuck Pull Request Watch) and its script.

The whole script runs against an in-memory GitHub (`FakeGitHub`) with one repo
and its hub issues, so each case shows what Clarke would get: an issue opened,
updated, left open or closed. The first case replays 2026-12-22, when a pull
request opened and CodeQL never started.
"""

from __future__ import annotations

import contextlib
import copy
import datetime as dt
import importlib.util
import io
import json
import os
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_extract import load_workflow  # noqa: E402
from wf_report import harden_report_streams  # noqa: E402

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
WF_FILE = "760-stuck-pull-request-watch.yml"
REPO = "FFC-EX-example.org"
HUB = "FreeForCharity/hub"

_spec = importlib.util.spec_from_file_location("stuck_watch", REPO_ROOT / "scripts" / "stuck-pull-request-watch.py")
watch = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(watch)

NOW = dt.datetime.now(dt.timezone.utc)
SCANNED = ["Test and Build", "CodeQL", "Analyze (actions)"]


def ago(hours: float) -> str:
    return (NOW - dt.timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


def pull(number=1, *, hours=3, author="clarkemoyer", checks=SCANNED, state="SUCCESS", suites=(), **over) -> dict:
    return {
        "number": number,
        "title": "a change",
        "url": f"https://github.com/FreeForCharity/{REPO}/pull/{number}",
        "isDraft": False,
        "createdAt": ago(hours),
        "mergeable": "MERGEABLE",
        "mergeStateStatus": "BLOCKED",
        "baseRefName": "main",
        "author": {"login": author},
        "autoMergeRequest": None,
        "mergeQueueEntry": None,
        "reviewThreads": {"nodes": []},
        "commits": {
            "nodes": [
                {
                    "commit": {
                        "oid": "a" * 40,
                        "committedDate": ago(hours),
                        "checkSuites": {"nodes": list(suites)},
                        "statusCheckRollup": {"state": state, "contexts": {"nodes": [{"name": c} for c in checks]}},
                    }
                }
            ]
        },
    } | over


class FakeGitHub:
    def __init__(self, *pulls, main_checks=SCANNED, languages=("HTML", "JavaScript"), listed=1):
        self.pulls = list(pulls)
        self.main_checks, self.languages, self.listed = main_checks, languages, listed
        self.unreadable = False
        self.issues: list[dict] = []
        self.comments: list[str] = []

    def __call__(self, method, url, payload=None):
        if url.endswith("/graphql"):
            return {"data": self.graph(payload["query"])}
        path = url.removeprefix(watch.API)
        if path.startswith(f"/repos/FreeForCharity/{REPO}/rules/branches/main"):
            checks = [{"context": "Test and Build"}]
            return [{"type": "deletion"}, {"type": "required_status_checks", "parameters": {"required_status_checks": checks}}]
        assert path.startswith(f"/repos/{HUB}/issues"), path
        if method == "GET":
            return copy.deepcopy([i for i in self.issues if i["state"] == "open"])
        if method == "POST" and path.endswith("/issues"):
            self.issues.append(payload | {"number": len(self.issues) + 1, "state": "open"})
            return self.issues[-1]
        issue = self.issues[int(path.split("/")[5]) - 1]
        if path.endswith("/comments"):
            self.comments.append(payload["body"])
        else:
            issue.update(payload)
        return {}

    def graph(self, query):
        end = {"hasNextPage": False, "endCursor": None}
        if "repositories(" in query:
            contexts = {"nodes": [{"name": c} for c in self.main_checks]}
            target = {"oid": "b" * 40, "committedDate": ago(1), "statusCheckRollup": {"contexts": contexts}}
            repo = {
                "name": REPO,
                "languages": {"nodes": [{"name": n} for n in self.languages]},
                "defaultBranchRef": {"name": "main", "target": target},
            }
            return {"organization": {"repositories": {"totalCount": self.listed, "pageInfo": end, "nodes": [repo]}}}
        if self.unreadable:
            raise watch.Unreadable("HTTP 502")
        found = {"totalCount": len(self.pulls), "pageInfo": end, "nodes": self.pulls}
        return {"repository": {"pullRequests": found}}


def run(github, *, exceptions=(), report=True) -> tuple[int, str]:
    out = io.StringIO()
    real, argv = watch.request, sys.argv
    with tempfile.TemporaryDirectory() as tmp:
        path = pathlib.Path(tmp) / "exceptions.json"
        path.write_text(json.dumps({"exceptions": list(exceptions)}), encoding="utf-8")
        os.environ.update({"GH_TOKEN": "not-a-token", "ORG": "FreeForCharity", "HUB_REPO": HUB})
        sys.argv = ["watch", "--exceptions", str(path)] + (["--report-issue"] if report else [])
        watch.request = github
        try:
            with contextlib.redirect_stdout(out):
                code = watch.main()
        finally:
            watch.request, sys.argv = real, argv
    return code, out.getvalue()


def open_issue(github):
    return next((i for i in github.issues if i["state"] == "open"), None)


def test_a_scan_that_never_started_opens_one_issue_and_recovery_closes_it():
    github = FakeGitHub(pull(checks=["Test and Build"]))
    code, _ = run(github)
    issue = open_issue(github)
    assert code == 0, "a finding must not make the run red, or 740 alerts about the alert"
    assert issue["assignees"] == ["clarkemoyer"] and "#1](https" in issue["body"] and ": CodeQL" in issue["body"], issue
    run(github)
    assert len(github.issues) == 1 and not github.comments, "the same finding must not notify twice"
    github.pulls = [pull()]
    run(github)
    assert open_issue(github) is None and "Closing" in github.comments[-1]


def test_a_required_check_that_never_started_is_named():
    github = FakeGitHub(pull(checks=["CodeQL"]))
    run(github)
    assert ": Test and Build" in open_issue(github)["body"]


def test_a_queue_that_does_not_move():
    entry = {"enqueuedAt": ago(2), "position": 1, "state": "AWAITING_CHECKS"}
    github = FakeGitHub(pull(author="github-actions", mergeQueueEntry=entry))
    run(github)
    assert "not moving" in open_issue(github)["body"]
    entry["enqueuedAt"] = ago(0.5)
    run(github)
    assert open_issue(github) is None


def test_runs_that_wait_for_approval():
    suite = {"status": "COMPLETED", "conclusion": "ACTION_REQUIRED", "workflowRun": {"workflow": {"name": "CI"}}}
    github = FakeGitHub(pull(hours=13, checks=[], suites=[suite]))
    run(github)
    body = open_issue(github)["body"]
    assert "Approve and run" in body and ": CI" in body


def test_armed_but_held_says_why():
    armed = {"enabledAt": ago(200 * 24)}
    for over, words in (
        ({"mergeable": "CONFLICTING"}, "conflicts with main"),
        ({"state": "FAILURE"}, "a check failed"),
        ({"reviewThreads": {"nodes": [{"isResolved": False}]}}, "1 open review thread"),
    ):
        github = FakeGitHub(pull(hours=201 * 24, autoMergeRequest=armed, **over))
        run(github)
        assert words in open_issue(github)["body"], (words, github.issues)


def test_waiting_for_a_person_is_not_stuck():
    old = 60 * 24
    for quiet in (
        pull(hours=old),
        pull(hours=old, state="FAILURE"),
        pull(checks=[], isDraft=True),
        pull(checks=["CodeQL"], author="dependabot"),
        pull(hours=0.5, checks=[]),
        pull(hours=old, checks=["CodeQL"]),
    ):
        github = FakeGitHub(quiet)
        code, _ = run(github)
        assert code == 0 and not github.issues, quiet


def test_an_exception_holds_until_its_date_and_606_is_listed():
    github = FakeGitHub(pull(606, checks=["Test and Build"]))
    item = {"repo": REPO, "number": 606, "reason": "kept for GitHub", "until": (NOW.date() + dt.timedelta(days=1)).isoformat()}
    _, out = run(github, exceptions=[item])
    assert not github.issues and "760-kept" in out and "kept for GitHub" in out
    run(github, exceptions=[item | {"until": (NOW.date() - dt.timedelta(days=1)).isoformat()}])
    assert "#606" in open_issue(github)["body"]
    real = watch.load_exceptions(watch.EXCEPTIONS)
    assert ("FFC-IN-freeforcharity.org", 606) in {(e["repo"], e["number"]) for e in real}


def test_an_unread_repo_is_red_and_never_closes_the_issue():
    github = FakeGitHub(pull(checks=["Test and Build"]))
    run(github)
    github.unreadable = True
    code, out = run(github)
    assert code == 1 and "::error::Could not read" in out
    assert open_issue(github), "an unread repo must not count as recovered"


def test_a_short_repo_list_is_red():
    github = FakeGitHub(pull(), listed=2)
    code, out = run(github)
    assert code == 1 and "not a clean result" in out and not github.issues


def test_a_repo_with_code_but_no_scan():
    github = FakeGitHub(main_checks=["Test and Build"])
    run(github)
    assert "No CodeQL scan" in open_issue(github)["body"]
    github = FakeGitHub(main_checks=[], languages=["PowerShell"])
    run(github)
    assert not github.issues, "CodeQL cannot read PowerShell"


def test_new_findings_get_one_comment():
    github = FakeGitHub(pull(1, checks=["CodeQL"]))
    run(github)
    github.pulls.append(pull(2, checks=["CodeQL"]))
    run(github)
    assert len(github.comments) == 1 and "#2]" in github.comments[0] and "#1]" not in github.comments[0], github.comments


def test_a_rehearsal_writes_nothing():
    github = FakeGitHub(pull(checks=[]))
    _, out = run(github, report=False)
    assert "760-stuck" in out and not github.issues


def test_only_the_scheduled_job_can_write_and_only_issues():
    wf = load_workflow(WF_FILE)
    assert wf["permissions"] == {"contents": "read"}
    jobs = wf["jobs"]
    assert "permissions" not in jobs["rehearse"] and "--report-issue" not in jobs["rehearse"]["steps"][-1]["run"]
    assert jobs["watch"]["permissions"] == {"contents": "read", "issues": "write"}
    assert "pull_request" not in jobs["watch"]["if"]
    assert not any("environment" in job for job in jobs.values())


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
            print(f"  FAIL {t.__name__}: {str(e)[:400]}")
    sys.exit(1 if failures else 0)
