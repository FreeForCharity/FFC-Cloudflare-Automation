"""Unit tests for scripts/whmcs_ticket_reply_batch.py (the plan half of 246).

They pin that a valid batch plans verbatim (reply, status, or both), that every
malformed or unsafe entry refuses the WHOLE batch before anything is sent, that
the reply script gained a status-only path without loosening its attribution
rule, and that the workflow keeps the send job behind whmcs-prod and out of the
gate broker's policy. No network.
"""

from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_report import harden_report_streams

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "whmcs_ticket_reply_batch.py"
REPLY_PS1 = REPO_ROOT / "scripts" / "whmcs-ticket-reply.ps1"
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "246-whmcs-ticket-reply-batch.yml"
spec = importlib.util.spec_from_file_location("reply_batch", SCRIPT)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

GOOD = [
    {"ticket": "#483339", "message": "Hi,\n\nPlease text me at 520-222-8104.\n", "status": "Answered"},
    {"ticket": "#329605", "status": "Closed"},
    {"ticket": "#030333", "message": "Hello, thank you."},
]


def refuses(entries, needle):
    try:
        mod.build_plan(json.dumps(entries) if not isinstance(entries, str) else entries)
    except mod.PlanError as exc:
        assert needle in str(exc), str(exc)
        return
    raise AssertionError(f"expected a refusal mentioning {needle!r}")


def test_a_valid_batch_plans_in_order_and_verbatim():
    plan = mod.build_plan(json.dumps(GOOD))
    assert [p["ticket"] for p in plan] == ["#483339", "#329605", "#030333"]
    assert [p["n"] for p in plan] == [1, 2, 3]
    assert plan[0]["message"] == GOOD[0]["message"].strip()
    assert plan[1] == {"n": 2, "ticket": "#329605", "message": "", "status": "Closed", "note": ""}
    assert plan[2]["status"] == ""


def test_the_summary_shows_every_message_and_status():
    text = mod.summary(mod.build_plan(json.dumps(GOOD)))
    assert "3 ticket(s): 2 reply/replies, 1 without a reply, 0 staff-only note(s)" in text
    assert "ticket #483339, status after: Answered" in text
    assert "ticket #329605, status after: Closed" in text
    assert "status after: (unchanged)" in text
    assert "No reply to the client" in text
    assert GOOD[0]["message"].strip() in text


def test_malformed_batches_refuse():
    refuses("not json", "not valid JSON")
    refuses([], "non-empty")
    refuses([GOOD[1]] * 41, "at most 40")
    refuses([{"ticket": "483339", "status": "Closed"}], "leading '#'")
    refuses([{"ticket": "#48 3339", "status": "Closed"}], "leading '#'")
    refuses([{"ticket": "#1"}], "give a message, a status, an emailed date")
    refuses([{"ticket": "#1", "message": "  ", "status": ""}], "give a message, a status, an emailed date")
    refuses([{"ticket": "#1", "status": "Resolved"}], "status must be one of")
    refuses([{"ticket": "#1", "status": "closed"}], "status must be one of")
    refuses([{**GOOD[1], "client_id": "4"}], "unknown keys")
    refuses([GOOD[1], GOOD[1]], "repeats ticket #329605")
    refuses([{"ticket": "#1", "message": 5}], "message must be a string")


def test_emailed_adds_a_fixed_staff_only_note():
    plan = mod.build_plan(json.dumps([
        {"ticket": "#1", "status": "Answered", "emailed": "2026-12-20"},
        {"ticket": "#2", "emailed": "2026-12-20"},
    ]))
    note = ("Answered by direct email on 2026-12-20, outside this ticket."
            " The email is in the sender's Sent Items.")
    assert [p["note"] for p in plan] == [note, note]
    assert plan[0]["status"] == "Answered" and plan[1]["status"] == ""
    text = mod.summary(plan)
    assert "2 staff-only note(s)" in text and f"Staff-only note: {note}" in text
    # Only a real, past date gets in: no free text can reach the note or the public log.
    for bad in ("yesterday", "2026-13-01", "2026-12-20 to Pat", "20261220", 20261220, True):
        refuses([{"ticket": "#1", "emailed": bad}], "emailed must be a date")
    refuses([{"ticket": "#1", "emailed": "2999-01-01"}], "in the future")


def test_the_workflow_adds_the_note_before_the_status_and_only_as_staff():
    wf = WORKFLOW.read_text(encoding="utf-8")
    send = wf.split("Reply and set status on every ticket", 1)[1]
    note = send.index("-InternalNote -Message $note")
    assert note < send.index("$cmd += @('-Status', $status)")
    assert send.count("-InternalNote") == 1
    assert "nothing else was changed on this ticket" in send


def test_pii_and_unsafe_text_refuse():
    refuses([{"ticket": "#1", "message": "write to someone@example.org"}], "email address")
    refuses([{"ticket": "#1", "message": "call 914-555-0123"}], "phone number other than")
    refuses([{"ticket": "#1", "message": "a\x07b"}], "control or invisible")
    refuses([{"ticket": "#1", "message": "- bullet first"}], "must not start with '-'")
    mod.build_plan(json.dumps([{"ticket": "#1", "message": "Text 520-222-8104, ticket #214107."}]))


def test_cli_writes_the_plan_and_fails_closed():
    with tempfile.TemporaryDirectory() as tmp:
        out = pathlib.Path(tmp) / "plan.json"
        summ = pathlib.Path(tmp) / "summary.md"
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "REPLIES_JSON": json.dumps(GOOD)}
        r = subprocess.run([sys.executable, "-X", "utf8", str(SCRIPT), "--plan-out", str(out), "--summary", str(summ)],
                           env=env, capture_output=True, text=True, encoding="utf-8")
        assert r.returncode == 0, r.stdout + r.stderr
        assert "planned 3 entries" in r.stdout
        assert len(json.loads(out.read_text(encoding="utf-8"))) == 3
        assert "#483339" in summ.read_text(encoding="utf-8")
        out.unlink()
        env["REPLIES_JSON"] = json.dumps([{"ticket": "#1", "message": "a@b.org"}])
        r = subprocess.run([sys.executable, "-X", "utf8", str(SCRIPT), "--plan-out", str(out)],
                           env=env, capture_output=True, text=True, encoding="utf-8")
        assert r.returncode == 1
        assert "::error::" in r.stdout and "email address" in r.stdout
        assert not out.exists()


def test_reply_script_has_a_status_path_and_keeps_attribution():
    ps1 = REPLY_PS1.read_text(encoding="utf-8")
    assert "[ValidateSet('', 'Open', 'Answered', 'Customer-Reply', 'On Hold', 'In Progress', 'Closed')]" in ps1
    assert "'UpdateTicket'" in ps1
    assert "if ($Status) { $body.status = $Status }" in ps1
    assert "throw 'Give -Message, -Status, or both.'" in ps1
    # A client-visible reply still needs an admin or client to post as.
    assert "AddTicketReply needs attribution" in ps1
    assert "if ($action -eq 'AddTicketReply') {" in ps1


def test_the_workflow_gates_send_and_stays_out_of_the_broker_policy():
    wf = WORKFLOW.read_text(encoding="utf-8")
    assert "environment: whmcs-prod" in wf
    assert "if: inputs.dry_run == false" in wf
    assert "default: true" in wf
    assert "${{ inputs.replies_json }}" in wf.split("REPLIES_JSON:", 1)[1].splitlines()[0]
    assert "inputs.replies_json" not in wf.split("run-name:", 1)[1].split("\n\n", 1)[0]
    # Inputs reach the shell only through env, never interpolated into the script.
    send = wf.split("Reply and set status on every ticket", 1)[1]
    assert "${{ inputs." not in send.split("run: |", 1)[1]
    assert "$args" not in send  # PowerShell automatic variable; must not be shadowed
    policy = (REPO_ROOT / "config" / "charity-lane-gate-policy.json").read_text(encoding="utf-8")
    assert "246-whmcs-ticket-reply-batch.yml" not in policy


TESTS = [
    test_a_valid_batch_plans_in_order_and_verbatim,
    test_the_summary_shows_every_message_and_status,
    test_malformed_batches_refuse,
    test_emailed_adds_a_fixed_staff_only_note,
    test_the_workflow_adds_the_note_before_the_status_and_only_as_staff,
    test_pii_and_unsafe_text_refuse,
    test_cli_writes_the_plan_and_fails_closed,
    test_reply_script_has_a_status_path_and_keeps_attribution,
    test_the_workflow_gates_send_and_stays_out_of_the_broker_policy,
]

if __name__ == "__main__":
    harden_report_streams()
    failed = 0
    for t in TESTS:
        try:
            t()
            print(f"  PASS {t.__name__}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"  FAIL {t.__name__}: {exc}")
    sys.exit(1 if failed else 0)
