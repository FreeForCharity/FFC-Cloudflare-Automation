"""Unit tests for the 243 WHMCS email health monitor decision logic (#1879).

The workflow's github-script step `require`s scripts/whmcs-email-health-lib.js,
so exercising that module directly tests the shipped logic. Three properties
matter more than "does it notice failures":

  1. A read that could not be evaluated, or a day with no successful send at
     all, must never render as healthy. The outage this exists for went
     unnoticed for two weeks precisely because silence looked like nothing.
  2. The repository is public and Activity Log descriptions carry recipient
     names and subjects, so nothing from a description except a reduced,
     address-free failure reason may reach the rendered issue body.
  3. The rolling-issue lookup must never select a pull request (#980).

Shape tests cover the workflow wiring the library cannot see.
"""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_extract import load_workflow
from wf_report import harden_report_streams

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
LIB = REPO_ROOT / "scripts" / "whmcs-email-health-lib.js"
WF_FILE = "243-whmcs-email-health.yml"
WF_RAW = (REPO_ROOT / ".github" / "workflows" / WF_FILE).read_text(encoding="utf-8")

NOW = "2026-12-05T21:00:00Z"
SECRET_NAME = "Pat Example"
SECRET_SUBJECT = "Your private ticket about our donor list"
SECRET_EMAIL = "pat@example.org"


def _node(expr_body: str, *argv: str):
    code = f"const l=require({json.dumps(str(LIB))});{expr_body}"
    proc = subprocess.run(
        ["node", "-e", code, *argv], capture_output=True, text=True, encoding="utf-8", timeout=60
    )
    if proc.returncode != 0:
        raise AssertionError(f"node failed: {proc.stderr}")
    return json.loads(proc.stdout)


def analyze(**kwargs) -> dict:
    kwargs.setdefault("now", NOW)
    kwargs.setdefault("failed", [])
    kwargs.setdefault("sent", [])
    return _node(
        "process.stdout.write(JSON.stringify(l.analyze(JSON.parse(process.argv[1]))));",
        json.dumps(kwargs),
    )


def render(analysis: dict) -> str:
    return _node(
        "process.stdout.write(JSON.stringify(l.renderBody(JSON.parse(process.argv[1]), process.argv[2], 'https://example.test/run')));",
        json.dumps(analysis),
        NOW,
    )


def reason(description: str) -> str:
    return _node(
        "process.stdout.write(JSON.stringify(l.reasonOf(process.argv[1])));", description
    )


def _failed(date: str, why: str = "Unauthorized") -> dict:
    return {
        "date": date,
        "description": f"Email Sending Failed - Email Sending Failed: {why} (Subject: {SECRET_SUBJECT})",
    }


def _sent(date: str) -> dict:
    return {"date": date, "description": f"Email Sent to {SECRET_NAME} ({SECRET_SUBJECT})"}


RECENT = ["2026-12-05 20:00:18", "2026-12-05 20:00:20", "2026-12-05 20:02:31"]


# --- status ----------------------------------------------------------------


def test_sends_and_no_failures_is_healthy():
    a = analyze(sent=[_sent("2026-12-05 20:00:00")])
    assert a["status"] == "healthy" and a["hasFinding"] is False


def test_the_1879_outage_failures_and_no_sends_is_an_outage():
    a = analyze(failed=[_failed(d) for d in RECENT])
    assert a["status"] == "outage" and a["hasFinding"] is True
    assert a["failures"] == 3 and a["sent"] == 0
    assert a["reasons"] == {"Unauthorized": 3}


def test_failures_beside_sends_is_degraded():
    a = analyze(failed=[_failed(d) for d in RECENT], sent=[_sent("2026-12-05 19:00:00")])
    assert a["status"] == "degraded" and a["hasFinding"] is True


def test_failures_below_the_threshold_beside_sends_are_not_a_finding():
    a = analyze(failed=[_failed(RECENT[0])], sent=[_sent("2026-12-05 19:00:00")])
    assert a["status"] == "healthy" and a["failures"] == 1


def test_no_sends_at_all_is_a_finding_not_healthy():
    # Also what an oldest-first API page would look like: rows, none recent.
    a = analyze(sent=[_sent("2015-04-14 20:33:06")], failed=[_failed("2016-01-01 00:00:00")])
    assert a["status"] == "silent" and a["hasFinding"] is True


def test_two_empty_lists_are_silent_not_healthy():
    a = analyze()
    assert a["status"] == "silent" and a["hasFinding"] is True


def test_rows_outside_the_window_are_ignored():
    a = analyze(
        failed=[_failed("2026-12-01 00:00:00")] * 5, sent=[_sent("2026-12-05 12:00:00")]
    )
    assert a["failures"] == 0 and a["status"] == "healthy"


def test_a_row_stamped_a_few_hours_ahead_still_counts():
    a = analyze(failed=[_failed("2026-12-06 01:00:00")] * 3)
    assert a["failures"] == 3


def test_a_full_page_is_reported_as_at_least():
    a = analyze(failed=[_failed(RECENT[0])] * 250)
    assert a["failuresCapped"] is True
    assert "250+" in render(a)


# --- unverifiable never reads as healthy -----------------------------------


def test_a_fetch_error_is_unverifiable_and_a_finding():
    a = analyze(fetchError="the WHMCS GetActivityLog call failed")
    assert a["status"] == "unverifiable" and a["hasFinding"] is True


def test_a_non_list_payload_is_unverifiable():
    a = analyze(failed=None, sent={"entry": []})
    assert a["status"] == "unverifiable" and a["hasFinding"] is True


def test_rows_with_no_readable_date_are_unverifiable():
    a = analyze(failed=[{"date": "", "description": "Email Sending Failed: x"}] * 3)
    assert a["status"] == "unverifiable" and a["hasFinding"] is True


def test_a_description_that_does_not_match_is_not_counted():
    a = analyze(
        failed=[{"date": RECENT[0], "description": "Client Login"}] * 5,
        sent=[_sent(RECENT[0])],
    )
    assert a["failures"] == 0


# --- privacy ---------------------------------------------------------------


def test_reason_drops_the_subject():
    assert reason(_failed(RECENT[0])["description"]) == "Unauthorized"


def test_reason_redacts_addresses_and_urls():
    r = reason(
        f"Email Sending Failed: Invalid address {SECRET_EMAIL} see https://x.test/a?b=c (Subject: s)"
    )
    assert SECRET_EMAIL not in r and "x.test" not in r and "[address]" in r


def test_reason_is_capped():
    assert len(reason("Email Sending Failed: " + "word " * 80)) <= 61


def test_the_admin_notification_shape_reduces_to_the_reason():
    d = "Admin Email Notification Sending Failed - Mailer Exception - Email Sending Failed: Unauthorized (Subject: WHMCS Cron Job Activity)"
    assert reason(d) == "Unauthorized"


def test_no_name_subject_or_address_reaches_the_issue_body():
    rows = [_failed(d, f"Invalid address {SECRET_EMAIL}") for d in RECENT]
    for a in (
        analyze(failed=rows),
        analyze(failed=rows, sent=[_sent(RECENT[0])]),
        analyze(sent=[_sent(RECENT[0])]),
    ):
        blob = render(a) + json.dumps(a)
        for secret in (SECRET_NAME, SECRET_SUBJECT, SECRET_EMAIL):
            assert secret not in blob, secret


def test_every_finding_body_carries_the_marker():
    for a in (
        analyze(failed=[_failed(d) for d in RECENT]),
        analyze(fetchError="x"),
        analyze(),
    ):
        assert render(a).startswith("<!-- whmcs-email-health-monitor -->")


# --- rolling issue lookup --------------------------------------------------


def _find(issues: list):
    return _node(
        "process.stdout.write(JSON.stringify(l.findRollingIssue(JSON.parse(process.argv[1]))));",
        json.dumps(issues),
    )


MARKER = "<!-- whmcs-email-health-monitor -->"


def test_the_lookup_finds_the_marked_issue():
    assert _find([{"number": 5, "body": f"{MARKER}\nx"}])["number"] == 5


def test_the_lookup_never_selects_a_pull_request():
    assert _find([{"number": 5, "body": MARKER, "pull_request": {"url": "u"}}]) is None


def test_the_lookup_survives_null_bodies():
    assert _find([{"number": 1, "body": None}, {"number": 2}, None]) is None


# --- workflow shape --------------------------------------------------------


def _job() -> dict:
    return load_workflow(WF_FILE)["jobs"]["monitor"]


def test_the_monitor_is_ungated_and_on_the_read_lane():
    job = _job()
    assert job["environment"] == "whmcs-prod-read"
    kv = [s for s in job["steps"] if "whmcs-secrets-from-kv" in str(s.get("uses", ""))]
    assert kv and kv[0]["with"]["scope"] == "read"


def test_the_only_whmcs_action_is_the_read_only_activity_log():
    assert WF_RAW.count("action       = '") == 1
    assert "action       = 'GetActivityLog'" in WF_RAW


def test_the_api_url_is_fixed_not_an_input():
    assert "inputs." not in WF_RAW
    assert "https://apim-ffc-gateway-prod.azure-api.net/whmcs/api.php" in WF_RAW


def test_descriptions_stay_out_of_the_workspace_and_the_artifact():
    assert "$env:RUNNER_TEMP/whmcs-email-rows.json" in WF_RAW
    uploads = [s for s in _job()["steps"] if "upload-artifact" in str(s.get("uses", ""))]
    assert uploads and uploads[0]["with"]["path"] == "whmcs-email-health.json"


def test_the_gather_step_never_prints_a_description_or_an_exception_message():
    run = next(s["run"] for s in _job()["steps"] if s.get("id") == "gather")
    for line in run.splitlines():
        if "Write-Host" in line or "Write-Warning" in line:
            assert ".description" not in line, line
            assert "Exception.Message" not in line, line


def test_the_workflow_uses_the_library_lookup():
    script = next(
        s["with"]["script"]
        for s in _job()["steps"]
        if str(s.get("uses", "")).startswith("actions/github-script")
    )
    assert "lib.findRollingIssue(" in script
    assert "includes(lib.MARKER)" not in script


def test_it_runs_daily_and_never_cancels_a_run_in_flight():
    wf = load_workflow(WF_FILE)
    on = wf.get("on") or wf.get(True)
    assert on["schedule"][0]["cron"] == "33 14 * * *"
    assert wf["concurrency"]["cancel-in-progress"] is False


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
