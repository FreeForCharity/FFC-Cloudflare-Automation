#!/usr/bin/env python3
"""Workflow 239 (WHMCS order batch): plan validator and the safety wiring."""
from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import tempfile

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import whmcs_order_batch as b  # noqa: E402

WF = (REPO / ".github/workflows/239-whmcs-order-batch.yml").read_text(encoding="utf-8")
PS1 = (REPO / "scripts/whmcs-order-update.ps1").read_text(encoding="utf-8")

results: list[tuple[str, bool, str]] = []


def case(fn):
    try:
        fn()
        results.append((fn.__name__, True, ""))
    except Exception as e:  # noqa: BLE001
        results.append((fn.__name__, False, f"{type(e).__name__}: {e}"))
    return fn


def raises(raw, action, text):
    try:
        b.build_plan(raw, action)
    except b.PlanError as e:
        assert text in str(e), f"wrong error: {e}"
        return
    raise AssertionError("expected PlanError")


@case
def test_mixed_separators_are_accepted_in_order():
    p = b.build_plan("881, 850\n843 842", "cancel")
    assert p == {"action": "cancel", "orders": ["881", "850", "843", "842"]}, p


@case
def test_accept_and_fraud_are_refused():
    raises("881", "accept", "action must be one of")
    raises("881", "fraud", "action must be one of")


@case
def test_bad_ids_duplicates_and_empty_are_refused():
    raises("88a", "release", "not a numeric")
    raises("0", "release", "not a numeric")
    raises("881,881", "release", "listed twice")
    raises(" , ", "release", "empty")


@case
def test_more_than_fifty_is_refused():
    raises(",".join(str(i) for i in range(1, 52)), "release", "at most 50")
    assert len(b.build_plan(",".join(str(i) for i in range(1, 51)), "release")["orders"]) == 50


@case
def test_cli_writes_plan_and_summary_and_fails_on_bad_input():
    with tempfile.TemporaryDirectory() as d:
        env = dict(os.environ, ORDER_IDS="889 884", ACTION="release")
        plan, summ = pathlib.Path(d, "p.json"), pathlib.Path(d, "s.md")
        r = subprocess.run([sys.executable, "-X", "utf8", str(REPO / "scripts/whmcs_order_batch.py"), "--plan-out", str(plan), "--summary", str(summ)],
                           env=env, capture_output=True, text=True, encoding="utf-8")
        assert r.returncode == 0, r.stdout + r.stderr
        assert "planned 2 order(s) to release" in r.stdout
        assert "| 2 | 884 |" in summ.read_text(encoding="utf-8")
        env["ACTION"] = "accept"
        r = subprocess.run([sys.executable, "-X", "utf8", str(REPO / "scripts/whmcs_order_batch.py"), "--plan-out", str(plan)],
                           env=env, capture_output=True, text=True, encoding="utf-8")
        assert r.returncode == 1 and "action must be one of" in r.stdout, r.stdout


@case
def test_workflow_is_gated_dry_run_by_default_and_fraud_only():
    assert "environment: whmcs-prod" in WF
    assert "default: true" in WF.split("dry_run:")[1][:300]
    assert "if: inputs.dry_run == false" in WF
    assert "Invoke-OrderStep $id 'release' 'Fraud'" in WF
    assert "Invoke-OrderStep $id 'cancel' 'Pending'" in WF
    # release must come before cancel, and a skipped release must stop the order
    assert WF.index("'release' 'Fraud'") < WF.index("'cancel' 'Pending'")
    assert WF.index("continue", WF.index("'release' 'Fraud'")) < WF.index("'cancel' 'Pending'")
    assert "cancel-in-progress: false" in WF
    assert "accept" not in WF.split("options:")[1].split("order_ids:")[0]


@case
def test_ps1_only_if_status_skips_before_any_write():
    i_guard = PS1.index("if ($OnlyIfStatus -and $current -ne $OnlyIfStatus)")
    i_write = PS1.index("Invoke-WhmcsApi -ApiUrl $api -Body $body")
    assert i_guard < i_write
    assert "[ValidateSet('', 'Pending', 'Fraud')]" in PS1


@case
def test_not_approvable_by_the_gate_broker():
    policy = (REPO / "config/charity-lane-gate-policy.json").read_text(encoding="utf-8")
    assert "239" not in policy


fails = [r for r in results if not r[1]]
for name, ok, msg in results:
    print(("  PASS " if ok else "  FAIL ") + name + (f": {msg}" if msg else ""))
sys.exit(1 if fails else 0)
