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
    {"ticket": "#100001", "message": "Hi,\n\nPlease text me at 520-222-8104.\n", "status": "Answered"},
    {"ticket": "#100002", "status": "Closed"},
    {"ticket": "#100003", "message": "Hello, thank you."},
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
    assert [p["ticket"] for p in plan] == ["#100001", "#100002", "#100003"]
    assert [p["n"] for p in plan] == [1, 2, 3]
    assert plan[0]["message"] == GOOD[0]["message"].strip()
    assert plan[1] == {"n": 2, "ticket": "#100002", "message": "", "status": "Closed"}
    assert plan[2]["status"] == ""


def test_the_summary_shows_every_message_and_status():
    text = mod.summary(mod.build_plan(json.dumps(GOOD)))
    assert "3 ticket(s): 2 reply/replies, 1 status-only" in text
    assert "ticket #100001, status after: Answered" in text
    assert "ticket #100002, status after: Closed" in text
    assert "status after: (unchanged)" in text
    assert "status change only" in text
    assert GOOD[0]["message"].strip() in text


def test_malformed_batches_refuse():
    refuses("not json", "not valid JSON")
    refuses([], "non-empty")
    refuses([GOOD[1]] * 41, "at most 40")
    refuses([{"ticket": "100001", "status": "Closed"}], "leading '#'")
    refuses([{"ticket": "#48 3339", "status": "Closed"}], "leading '#'")
    refuses([{"ticket": "#1"}], "give a message, a status, or both")
    refuses([{"ticket": "#1", "message": "  ", "status": ""}], "give a message, a status, or both")
    refuses([{"ticket": "#1", "status": "Resolved"}], "status must be one of")
    refuses([{"ticket": "#1", "status": "closed"}], "status must be one of")
    refuses([{**GOOD[1], "client_id": "4"}], "unknown keys")
    refuses([GOOD[1], GOOD[1]], "repeats ticket #100002")
    refuses([{"ticket": "#1", "message": 5}], "message must be a string")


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
        assert "#100001" in summ.read_text(encoding="utf-8")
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
    # Public repo: no plain reply text as an input, in the summary or in the plan job.
    assert "replies_json:" not in wf and "REPLIES_JSON" not in wf
    assert "${{ inputs.replies_sealed }}" in wf.split("REPLIES_SEALED:", 1)[1].splitlines()[0]
    assert "inputs.replies_sealed" not in wf.split("run-name:", 1)[1].splitlines()[0]
    plan_job = wf.split("  plan:", 1)[1].split("  send:", 1)[0]
    assert "whmcs_ticket_reply_batch.py" not in plan_job and "upload-artifact" not in plan_job
    assert "wr-all-ffc-whmcs-reply-batch-key" in wf.split("  send:", 1)[1]
    # Inputs reach the shell only through env, never interpolated into the script.
    send = wf.split("Reply and set status on every ticket", 1)[1]
    assert "${{ inputs." not in send.split("run: |", 1)[1]
    assert "$args" not in send  # PowerShell automatic variable; must not be shadowed
    policy = (REPO_ROOT / "config" / "charity-lane-gate-policy.json").read_text(encoding="utf-8")
    assert "246-whmcs-ticket-reply-batch.yml" not in policy


SEAL = REPO_ROOT / "scripts" / "whmcs_reply_batch_seal.py"


def _seal_mod():
    spec2 = importlib.util.spec_from_file_location("reply_batch_seal", SEAL)
    m = importlib.util.module_from_spec(spec2)
    spec2.loader.exec_module(m)
    return m


def _keypair(d: str):
    out = subprocess.run([sys.executable, str(REPO_ROOT / "scripts" / "whmcs-ticket-thread-decrypt.py"), "keygen",
                          "--out", os.path.join(d, "k.pem"), "--bits", "3072"], capture_output=True, text=True, encoding="utf-8", check=True,
                         env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    return out.stdout.strip(), os.path.join(d, "k.pem")


def test_sealed_batch_round_trips_and_publishes_only_count_and_fingerprint():
    s = _seal_mod()
    with tempfile.TemporaryDirectory() as d:
        line, pem = _keypair(d)
        raw = json.dumps(GOOD).encode("utf-8")
        sealed = s.seal(raw, line)
        assert sealed["batch_count"] == 3 and len(sealed["batch_sha256"]) == 64
        # salted: the public fingerprint is not a plain hash of the batch
        assert sealed["batch_sha256"] != __import__("hashlib").sha256(raw).hexdigest()
        assert "520-222-8104" not in sealed["replies_sealed"] and "#100001" not in sealed["replies_sealed"]
        info = s.inspect(sealed["replies_sealed"], "3", sealed["batch_sha256"], line)
        assert info["count"] == 3, info
        plan = s.open_sealed(sealed["replies_sealed"], "3", sealed["batch_sha256"], s.crypto._load_key(pem))
        assert plan == mod.build_plan(raw.decode("utf-8")), plan


def test_sealed_batch_refuses_a_wrong_fingerprint_count_or_key():
    s = _seal_mod()
    with tempfile.TemporaryDirectory() as d:
        line, pem = _keypair(d)
        other_line, _ = _keypair(tempfile.mkdtemp())
        sealed = s.seal(json.dumps(GOOD).encode("utf-8"), line)
        bad = [
            lambda: s.inspect(sealed["replies_sealed"], "3", "0" * 64, line),
            lambda: s.inspect(sealed["replies_sealed"], "2", sealed["batch_sha256"], line),
            lambda: s.inspect(sealed["replies_sealed"], "3", sealed["batch_sha256"], other_line),
            lambda: s.open_sealed(sealed["replies_sealed"], "3", "1" * 64, s.crypto._load_key(pem)),
            lambda: s.inspect("not-a-batch", "3", sealed["batch_sha256"], line),
        ]
        for f in bad:
            try:
                f()
            except s.SealError:
                continue
            raise AssertionError("expected a refusal")
        # A batch that would fail the text checks is refused before it is sealed.
        try:
            s.seal(json.dumps([{"ticket": "#1", "message": "write a@b.org"}]).encode("utf-8"), line)
        except s.batch.PlanError:
            pass
        else:
            raise AssertionError("expected a plan refusal")


TESTS = [
    test_sealed_batch_round_trips_and_publishes_only_count_and_fingerprint,
    test_sealed_batch_refuses_a_wrong_fingerprint_count_or_key,
    test_a_valid_batch_plans_in_order_and_verbatim,
    test_the_summary_shows_every_message_and_status,
    test_malformed_batches_refuse,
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
