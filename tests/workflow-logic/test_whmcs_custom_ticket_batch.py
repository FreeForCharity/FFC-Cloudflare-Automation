"""Unit tests for scripts/whmcs_custom_ticket_batch.py (the plan half of 238).

They pin that a valid batch plans verbatim, that every malformed or unsafe entry
refuses the WHOLE batch before anything is sent, and that the workflow keeps the
send job behind whmcs-prod and out of the gate broker's policy. No network.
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
SCRIPT = REPO_ROOT / "scripts" / "whmcs_custom_ticket_batch.py"
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "238-whmcs-ticket-custom-batch.yml"
spec = importlib.util.spec_from_file_location("custom_batch", SCRIPT)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

GOOD = [
    {"client_id": "446", "subject": "Re: your ticket #882136", "message": "Hello,\n\nPlease text Clarke Moyer at 520-222-8104.\n"},
    {"client_id": "254", "subject": "Re: your ticket #893076", "message": "Hello,\n\nThank you."},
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
    assert [p["client_id"] for p in plan] == ["446", "254"]
    assert [p["n"] for p in plan] == [1, 2]
    assert plan[0]["message"] == GOOD[0]["message"].strip()


def test_the_summary_shows_every_message():
    text = mod.summary(mod.build_plan(json.dumps(GOOD)))
    assert "2 ticket(s) to open" in text
    for g in GOOD:
        assert g["message"].strip() in text


def test_malformed_batches_refuse():
    refuses("not json", "not valid JSON")
    refuses([], "non-empty")
    refuses({"client_id": "1"}, "non-empty JSON array")
    refuses([GOOD[0]] * 26, "at most 25")
    refuses([{**GOOD[0], "client_id": "4a6"}], "client_id must be digits")
    refuses([{**GOOD[0], "subject": ""}], "subject must be one line")
    refuses([{**GOOD[0], "subject": "a\nb"}], "subject must be one line")
    refuses([{**GOOD[0], "message": " "}], "message must be")
    refuses([{**GOOD[0], "email": "x"}], "unknown keys")
    refuses([GOOD[0], GOOD[0]], "repeats client 446")


def test_pii_in_a_public_log_refuses():
    refuses([{**GOOD[0], "message": "write to someone@example.org"}], "email address")
    refuses([{**GOOD[0], "message": "call 914-555-0123"}], "phone number other than")
    refuses([{**GOOD[0], "subject": "(212) 555-0199"}], "phone number other than")
    for leak in ["9145550123", "914 5550123", "+44 20 7946 0958", "someone (at) example.com"]:
        try:
            mod.build_plan(json.dumps([{**GOOD[0], "message": f"reach {leak} today"}]))
        except mod.PlanError:
            continue
        raise AssertionError(f"accepted {leak!r}")
    for leak in ["(914) 555-0123", "+1 914-555-0123", "914.555.0123", "914\u00a0555\u00a00123",
                 "914\u2013555\u20130123", "914\u2011555\u20110123", "914\u00b7555\u00b70123",
                 "914 - 555 - 0123", "914  555  0123", "( 914 ) 555-0123", "914/555-0123",
                 "914-555-0123x12", "she said 9145550123 works", "paid 9145550123", "+44 (0)20 7946 0958", "0044 20 7946 0958", "555-0123"]:
        try:
            mod.build_plan(json.dumps([{**GOOD[0], "message": f"call {leak}"}]))
        except mod.PlanError as exc:
            assert "at character" in str(exc)
            continue
        raise AssertionError(f"accepted {leak!r}")
    for ok in [
        "text (520) 222-8104", "text 5202228104", "ticket #214107, through February 18, 2027",
        "Ticket #214107.\n\n1. Reply here", "Text 520-222-8104.\n\n1. Confirm the domain",
        "Text Clarke at 520-222-8104 (24/7)", "Renewal due 2026-11-30.", "Fiscal year 2026-2027",
        "order 873 placed 2026 11 30", "EIN 12-3456789", "Your invoice #1234567",
        "https://example.org/?id=12345678", "https://github.com/x/y/actions/runs/19876543210",
        "+1 (520) 222-8104", "1-520-222-8104", "$1,234.56", "run 19876543210",
        "order 12345678901", "invoice 1234567890", "Donations of $250-1000 are typical",
        "budget $500 - 2500", "We expect 100 - 1500 visitors", "See pages 120-1450", "Order 123-4567",
    ]:
        mod.build_plan(json.dumps([{**GOOD[0], "message": ok}]))


def test_placeholder_addresses_are_allowed_and_nothing_else_is():
    ok = "Use a free yourcharityname@gmail.com or yourcharityname@outlook.com address."
    plan = mod.build_plan(json.dumps([{**GOOD[0], "message": ok}]))
    assert plan[0]["message"] == ok
    # A real-looking address next to a placeholder still refuses, at its own position.
    refuses([{**GOOD[0], "message": ok + " Or write to jane@gmail.com"}], "email address")
    # The placeholder name at another provider, or another name at gmail, refuses.
    refuses([{**GOOD[0], "message": "yourcharityname@example.org"}], "email address")
    refuses([{**GOOD[0], "message": "yourcharityname2@gmail.com"}], "email address")
    refuses([{**GOOD[0], "message": "yourcharityname@gmail.com.evil.net"}], "email address")


def test_nulls_control_characters_and_leading_dashes_refuse():
    refuses([{**GOOD[0], "subject": None}], "subject must be a string")
    refuses([{**GOOD[0], "message": None}], "message must be a string")
    refuses([{**GOOD[0], "subject": "a\rb"}], "subject must be one line")
    refuses([{**GOOD[0], "message": "a\x07b"}], "control or invisible")
    refuses([{**GOOD[0], "message": "- a bullet first"}], "must not start with '-'")
    refuses([{**GOOD[0], "message": "\u2013 an en dash first"}], "must not start with '-'")
    refuses([{**GOOD[0], "message": "a \u202eevil"}], "invisible formatting")


def test_backticks_cannot_close_the_summary_fence():
    sneaky = "Hello,\n```\n<!--\nhidden text\n-->\n````"
    text = mod.summary(mod.build_plan(json.dumps([{**GOOD[0], "message": sneaky, "subject": "<!-- hide"}])))
    fence = "`````"
    assert f"{fence}text\n{sneaky}\n{fence}" in text, text
    assert "```text\n<!-- hide\n```" in text


def test_cli_writes_the_plan_and_fails_closed():
    with tempfile.TemporaryDirectory() as tmp:
        out = pathlib.Path(tmp) / "plan.json"
        summ = pathlib.Path(tmp) / "summary.md"
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "TICKETS_JSON": json.dumps(GOOD)}
        r = subprocess.run([sys.executable, "-X", "utf8", str(SCRIPT), "--plan-out", str(out), "--summary", str(summ)],
                           env=env, capture_output=True, text=True, encoding="utf-8")
        assert r.returncode == 0, r.stdout + r.stderr
        assert "planned 2 ticket(s)" in r.stdout
        assert len(json.loads(out.read_text(encoding="utf-8"))) == 2
        assert "Re: your ticket #882136" in summ.read_text(encoding="utf-8")
        out.unlink()
        env["TICKETS_JSON"] = json.dumps([{**GOOD[0], "message": "a@b.org"}])
        r = subprocess.run([sys.executable, "-X", "utf8", str(SCRIPT), "--plan-out", str(out)],
                           env=env, capture_output=True, text=True, encoding="utf-8")
        assert r.returncode == 1
        assert "::error::" in r.stdout and "email address" in r.stdout
        assert not out.exists()


def test_the_workflow_gates_send_and_stays_out_of_the_broker_policy():
    wf = WORKFLOW.read_text(encoding="utf-8")
    assert "environment: whmcs-prod" in wf
    assert "if: inputs.dry_run == false" in wf
    assert "default: true" in wf
    assert "${{ inputs.tickets_json }}" in wf.split("TICKETS_JSON:", 1)[1].splitlines()[0]
    assert "inputs.tickets_json" not in wf.split("run-name:", 1)[1].split("\n\n", 1)[0]
    policy = (REPO_ROOT / "config" / "charity-lane-gate-policy.json").read_text(encoding="utf-8")
    assert "238-whmcs-ticket-custom-batch.yml" not in policy


TESTS = [
    test_a_valid_batch_plans_in_order_and_verbatim,
    test_the_summary_shows_every_message,
    test_malformed_batches_refuse,
    test_pii_in_a_public_log_refuses,
    test_placeholder_addresses_are_allowed_and_nothing_else_is,
    test_nulls_control_characters_and_leading_dashes_refuse,
    test_backticks_cannot_close_the_summary_fence,
    test_cli_writes_the_plan_and_fails_closed,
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
