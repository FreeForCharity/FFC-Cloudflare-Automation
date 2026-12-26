#!/usr/bin/env python3
"""Workflow 240 (WHMCS order status notes): plan validator and safety wiring."""
from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import tempfile

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import whmcs_status_note_plan as p  # noqa: E402

WF = (REPO / ".github/workflows/240-whmcs-status-notes.yml").read_text(encoding="utf-8")
PS1 = (REPO / "scripts/whmcs-status-note.ps1").read_text(encoding="utf-8")

results: list[tuple[str, bool, str]] = []


def case(fn):
    try:
        fn()
        results.append((fn.__name__, True, ""))
    except Exception as e:  # noqa: BLE001
        results.append((fn.__name__, False, f"{type(e).__name__}: {e}"))
    return fn


def raises(raw, text):
    try:
        p.build_plan(raw, "2026-12-05", "")
    except p.PlanError as e:
        assert text in str(e), f"wrong error: {e}"
        return
    raise AssertionError("expected PlanError")


@case
def test_line_matches_the_approved_format():
    plan = p.build_plan("881,CANCEL-INTERNATIONAL,ticket", "2026-12-05", "https://github.com/o/r/actions/runs/1")
    e = plan["entries"][0]
    assert e["line"] == (
        "[FFC status 2026-12-05] Order 881: cancelled, outside the US, ticket sent (CANCEL-INTERNATIONAL)."
        " Run https://github.com/o/r/actions/runs/1"
    ), e["line"]
    assert e["key"] in e["line"]


@case
def test_separators_and_lowercase_codes():
    plan = p.build_plan("889,fp-released;869,FRAUD-JUNK-DATA\n442,CANCEL-INTERNATIONAL", "2026-12-05", "")
    assert [e["order"] for e in plan["entries"]] == ["889", "869", "442"]
    assert plan["entries"][0]["code"] == "FP-RELEASED"
    assert plan["entries"][2]["line"].endswith("(CANCEL-INTERNATIONAL).")


@case
def test_bad_entries_are_refused():
    raises("", "empty")
    raises("88a,FP-RELEASED", "not a numeric")
    raises("881,MADE-UP", "not a known reason code")
    assert p.build_plan("46,CANCEL-UNPAID", "2026-12-06", "")["entries"][0]["line"].endswith("(CANCEL-UNPAID).")
    raises("881,FP-RELEASED;881,DECLINED", "listed twice")
    raises("881,FP-RELEASED,hello", "may only be 'ticket'")
    raises("881", "must be <order id>")
    raises(";".join(f"{i},DECLINED" for i in range(1, 52)), "at most 50")


@case
def test_host_note_says_whose_interserver_account_it_is():
    line = p.build_plan("900,HOST-OWN-INTERSERVER", "2026-12-25", "")["entries"][0]["line"]
    assert line == (
        "[FFC status 2026-12-25] Order 900: site runs on the charity's own individual InterServer account,"
        " not an FFC one (HOST-OWN-INTERSERVER)."
    ), line


@case
def test_emailed_applicant_note_names_no_one_and_claims_no_status():
    line = p.build_plan("900,EMAILED-APPLICANT", "2026-12-26", "")["entries"][0]["line"]
    assert line == (
        "[FFC status 2026-12-26] Order 900: answered by direct email, waiting on the applicant (EMAILED-APPLICANT)."
    ), line


@case
def test_free_text_cannot_reach_the_line():
    # Only the order id and a known code are taken from the input.
    for code, phrase in p.PHRASES.items():
        line = p.build_plan(f"7,{code}", "2026-12-05", "")["entries"][0]["line"]
        assert line == f"[FFC status 2026-12-05] Order 7: {phrase} ({code}).", line


@case
def test_cli_writes_plan_and_summary_and_fails_on_bad_input():
    with tempfile.TemporaryDirectory() as d:
        env = dict(os.environ, ENTRIES="889,FP-RELEASED;881,CANCEL-INTERNATIONAL,ticket")
        env.pop("GITHUB_RUN_ID", None)
        plan, summ = pathlib.Path(d, "p.json"), pathlib.Path(d, "s.md")
        cmd = [sys.executable, "-X", "utf8", str(REPO / "scripts/whmcs_status_note_plan.py"), "--plan-out", str(plan), "--summary", str(summ)]
        r = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8")
        assert r.returncode == 0, r.stdout + r.stderr
        assert "planned 2 status note(s)" in r.stdout
        assert "| 881 |" in summ.read_text(encoding="utf-8")
        env["ENTRIES"] = "881,NOPE"
        r = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8")
        assert r.returncode == 1 and "not a known reason code" in r.stdout, r.stdout


@case
def test_workflow_is_gated_and_dry_run_by_default():
    assert "environment: whmcs-prod" in WF
    assert "default: true" in WF.split("dry_run:")[1][:300]
    assert "if: inputs.dry_run == false" in WF
    assert "cancel-in-progress: false" in WF
    # inputs reach scripts only through env, never interpolated into run:
    assert "${{ inputs.entries }}" in WF.split("ENTRIES:")[1].splitlines()[0]
    assert WF.count("${{ inputs.entries }}") == 1


@case
def test_ps1_appends_and_never_changes_status():
    for banned in ("AcceptOrder", "CancelOrder", "PendingOrder", "FraudOrder", "DeleteOrder"):
        assert banned not in PS1, banned
    assert "Join-StatusNote $existing $Line" in PS1
    assert "Join-StatusNote $sNotes $Line" in PS1
    i_dedup = PS1.index("$existing.Contains($DedupKey)")
    i_write = PS1.index("$u.action = 'UpdateClient'")
    assert i_dedup < i_write
    # an unread notes box must stop the write, never be treated as empty
    i_guard = PS1.index("PSObject.Properties['notes']")
    assert i_guard < i_dedup
    assert "elseif ($null -ne $cd.notes)" not in PS1
    assert "[string]$svc.id -ne $sid" in PS1


@case
def test_not_approvable_by_the_gate_broker():
    policy = (REPO / "config/charity-lane-gate-policy.json").read_text(encoding="utf-8")
    assert "240" not in policy


fails = [r for r in results if not r[1]]
for name, ok, msg in results:
    print(("  PASS " if ok else "  FAIL ") + name + (f": {msg}" if msg else ""))
sys.exit(1 if fails else 0)
