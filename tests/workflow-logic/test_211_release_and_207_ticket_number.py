"""Static wiring tests for two small WHMCS additions (Clarke's go, 2026-12-05).

* 211 gains `release`: a Fraud order goes back to Pending through WHMCS
  `PendingOrder`, and the script refuses it on any other status. Release must
  never accept or provision, so it may not touch `autosetup` or `AcceptOrder`.
  The gate broker's 211 rule stays accept-only, so a release is always a
  human tap.
* 207 can name a ticket by the customer-facing number (`#752689`), resolved
  with GetTicket `ticketnum` inside whmcs-ticket-reply.ps1, and gains the
  client-visible `apply_first` template ("complete the application first").

These read the files rather than run PowerShell, so they run on any host; the
behaviour they pin is a few lines each and is read here in full.
"""

from __future__ import annotations

import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_report import harden_report_streams  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[2]


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_release_is_a_choice_on_211_and_in_the_script_validate_set():
    wf = _read(".github/workflows/211-whmcs-order-update.yml")
    assert re.search(r"options:\s*\n\s*- accept\s*\n\s*- cancel\s*\n\s*- fraud\s*\n\s*- release\s*\n", wf), wf
    ps = _read("scripts/whmcs-order-update.ps1")
    assert "[ValidateSet('accept', 'cancel', 'fraud', 'release')]" in ps


def test_release_maps_to_pending_order_and_only_from_fraud():
    ps = _read("scripts/whmcs-order-update.ps1")
    assert "'release' { 'PendingOrder' }" in ps
    assert "'release' { if ($current -ne 'Fraud') { $blocked = $true } }" in ps


def test_cancel_on_a_fraud_order_is_refused_with_the_release_first_hint():
    ps = _read("scripts/whmcs-order-update.ps1")
    assert "if ($Action -eq 'cancel' -and $current -eq 'Fraud')" in ps
    assert "Run 211 with action 'release' first, then 'cancel'." in ps
    # The refusal sits after the status read and before the write.
    assert ps.index("Get-WhmcsOrderStatus -ApiUrl $api") < ps.index("$current -eq 'Fraud')") < ps.index("[void](Invoke-WhmcsApi -ApiUrl $api -Body $body)")


def test_release_never_accepts_or_runs_auto_setup():
    ps = _read("scripts/whmcs-order-update.ps1")
    # The only per-action body switch that sets autosetup is the accept branch.
    body_switch = ps[ps.index("switch ($Action) {", ps.index("$body = @{")):]
    body_switch = body_switch[: body_switch.index("if ($DryRun)")]
    assert "'release'" not in body_switch, "release must add nothing to the request body"
    assert body_switch.count("autosetup") == 1 and "'accept'" in body_switch


def test_gate_broker_rule_for_211_stays_accept_only():
    policy = json.loads(_read("config/charity-lane-gate-policy.json"))
    rules = [r for r in _rules(policy) if r.get("workflow") == "211-whmcs-order-update.yml"]
    assert rules, "expected the 211 accept-one rule"
    for r in rules:
        assert r["inputs"]["action"]["enum"] == ["accept"], r


def _rules(node):
    if isinstance(node, dict):
        if "workflow" in node:
            yield node
        for v in node.values():
            yield from _rules(v)
    elif isinstance(node, list):
        for v in node:
            yield from _rules(v)


def test_207_passes_a_hash_number_as_ticket_number_and_a_bare_number_as_id():
    wf = _read(".github/workflows/207-whmcs-ticket-respond.yml")
    assert "$rawTicket.StartsWith('#')" in wf
    assert "@('-TicketNumber', $rawTicket)" in wf
    assert "@('-TicketId', $ticketId)" in wf
    # The input reaches the step through env:, never interpolated into the script.
    assert "TICKET_ID: ${{ inputs.ticket_id }}" in wf
    run = wf[wf.index("run: |"):]
    assert "${{ inputs.ticket_id }}" not in run


def test_ticket_reply_resolves_the_number_with_get_ticket_ticketnum_and_fails_loudly():
    ps = _read("scripts/whmcs-ticket-reply.ps1")
    assert "action       = 'GetTicket'" in ps and "ticketnum    = $num" in ps
    assert "did not resolve to a ticket" in ps
    assert "Give -TicketId or -TicketNumber, not both." in ps
    # The lookup must run before the dry-run exit, so a preview proves the number resolves.
    assert ps.index("ticketnum    = $num") < ps.index("if ($DryRun)")
    # TicketId is no longer mandatory now that a number can name the ticket.
    assert not re.search(r"Mandatory = \$true\)\]\s*\n\s*\[int\]\$TicketId", ps)


def test_apply_first_template_is_client_visible_offered_by_207_and_names_both_forms():
    cfg = json.loads(_read("config/whmcs-ticket-templates.json"))
    t = cfg["templates"]["apply_first"]
    assert t["internal"] is False
    body = t["body"]
    assert "cart.php?a=add&pid=33" in body and "cart.php?a=add&pid=16" in body
    assert "domain" in body and "application" in body
    assert "@" not in body
    wf = _read(".github/workflows/207-whmcs-ticket-respond.yml")
    assert re.search(r"options:[\s\S]*- apply_first\n", wf)


TESTS = [
    test_release_is_a_choice_on_211_and_in_the_script_validate_set,
    test_release_maps_to_pending_order_and_only_from_fraud,
    test_cancel_on_a_fraud_order_is_refused_with_the_release_first_hint,
    test_release_never_accepts_or_runs_auto_setup,
    test_gate_broker_rule_for_211_stays_accept_only,
    test_207_passes_a_hash_number_as_ticket_number_and_a_bare_number_as_id,
    test_ticket_reply_resolves_the_number_with_get_ticket_ticketnum_and_fails_loudly,
    test_apply_first_template_is_client_visible_offered_by_207_and_names_both_forms,
]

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
