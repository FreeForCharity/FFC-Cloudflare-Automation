"""Unit tests for scripts/whmcs_email_resend.py (the plan half of 245).

They pin that a valid batch plans in order, that every malformed entry refuses
the WHOLE batch before anything is sent, that recurring and admin templates can
never be re-sent, and that the workflow keeps the send job behind whmcs-prod and
out of the gate broker's policy. No network.
"""

from __future__ import annotations

import importlib.util
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_report import harden_report_streams

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "whmcs_email_resend.py"
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "245-whmcs-email-resend.yml"
POLICY = REPO_ROOT / "config" / "charity-lane-gate-policy.json"
spec = importlib.util.spec_from_file_location("email_resend", SCRIPT)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

GOOD = {"Support Ticket Opened by Admin": [337, 342], "Invoice Payment Confirmation": [9175]}


def refuses(data, needle):
    try:
        mod.build_plan(data if isinstance(data, str) else json.dumps(data))
    except mod.PlanError as exc:
        assert needle in str(exc), str(exc)
        return
    raise AssertionError(f"expected a refusal mentioning {needle!r}")


def test_a_valid_batch_plans_in_order():
    plan = mod.build_plan(json.dumps(GOOD))
    assert [(p["n"], p["template"], p["id"]) for p in plan] == [
        (1, "Support Ticket Opened by Admin", 337),
        (2, "Support Ticket Opened by Admin", 342),
        (3, "Invoice Payment Confirmation", 9175),
    ]


def test_the_summary_lists_counts_and_ids_only():
    text = mod.summary(mod.build_plan(json.dumps(GOOD)))
    assert "3 email(s)" in text
    assert "| Support Ticket Opened by Admin | ticket id | 2 | 337, 342 |" in text
    assert "@" not in text


def test_bad_json_and_wrong_shapes_refuse():
    refuses("{not json", "not valid JSON")
    refuses("[]", "non-empty JSON object")
    refuses("{}", "non-empty JSON object")
    refuses({"Client Signup Email": []}, "non-empty list")
    refuses({"Client Signup Email": "888"}, "non-empty list")


def test_recurring_and_admin_templates_are_refused():
    # Order Confirmation is a general template (id = CLIENT id): an order id would email the wrong client.
    for name in ("Order Confirmation", "Support Ticket Reply", "Credit Card Payment Due", "Credit Card Payment Failed", "First Invoice Overdue Notice", "Support Ticket Change Notification", "Escalation Rule Notification"):
        refuses({name: [1]}, "not in the allowlist")


def test_bad_ids_refuse_the_whole_batch():
    for bad in ("888", 0, -1, 1.5, True, None, 10**9):
        refuses({"Client Signup Email": [888, bad]}, "not a positive integer")


def test_a_duplicate_id_refuses_so_nobody_is_emailed_twice():
    refuses({"Client Signup Email": [888, 888]}, "listed twice")


def test_the_same_id_under_two_templates_is_allowed():
    plan = mod.build_plan(json.dumps({"Invoice Created": [9190], "Invoice Payment Confirmation": [9190]}))
    assert len(plan) == 2


def test_the_limit_is_enforced():
    refuses({"Client Signup Email": list(range(1, mod.MAX_EMAILS + 2))}, "exceed the limit")
    assert len(mod.build_plan(json.dumps({"Client Signup Email": list(range(1, mod.MAX_EMAILS + 1))}))) == mod.MAX_EMAILS


def test_the_workflow_keeps_send_behind_whmcs_prod_and_defaults_to_dry_run():
    text = WORKFLOW.read_text(encoding="utf-8")
    plan_job, send_job = text.split("\n  send:\n")
    assert "environment:" not in plan_job.split("\njobs:\n")[1]
    assert "environment: whmcs-prod\n" in send_job
    assert "if: inputs.dry_run == false" in send_job
    assert "default: true" in plan_job
    assert "action       = 'SendEmail'" in send_job
    assert "refusing to send a different set" in send_job
    # The API's own message is never echoed: it can carry a recipient address.
    assert "$resp.message" not in send_job
    # A gateway retry after WHMCS already sent would email the charity twice.
    assert "WHMCS_API_MAX_ATTEMPTS: '1'" in send_job
    assert "never use Re-run" in send_job


def test_the_workflow_is_not_in_the_gate_broker_policy():
    assert "245-whmcs-email-resend" not in POLICY.read_text(encoding="utf-8")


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
