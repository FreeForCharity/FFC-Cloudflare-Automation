"""Workflow 131 (DNS - Switch Nameservers) and scripts/nameserver-switch-check.py.

The nameserver change is the step visitors and mail see. Pinned here, against fake DNS and a fake
Cloudflare: a domain that would lose a record stops the run before any approval, and one whose
answers changed while the run waited is left alone.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import pathlib
import sys
import tempfile

import yaml

from wf_report import harden_report_streams

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "nameserver-switch-check.py"
WORKFLOW = ROOT / ".github" / "workflows" / "131-switch-nameservers.yml"

_spec = importlib.util.spec_from_file_location("ns_switch", SCRIPT)
sw = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sw)

D = "one.example.org"
OLD, NEW = "ns.old-host.net", "ns1.ffc.example"
TODAY = {
    (D, "A"): {"192.0.2.1"},
    (D, "MX"): {"10 mx.example.net"},
    (D, "TXT"): {"v=spf1 -all"},
    ("www." + D, "CNAME"): {D},
}
RECORDS = [
    {"type": "A", "name": D, "content": "192.0.2.1"},
    {"type": "MX", "name": D, "content": "mx.example.net", "priority": 10},
    {"type": "TXT", "name": D, "content": '"v=spf1 -all"'},
    {"type": "CNAME", "name": "www." + D, "content": D},
]


def world(old=TODAY, new=None, records=RECORDS):
    """Fake DNS: {server: answers}, None for a server that does not answer. Returns dig()."""
    serve = {OLD: old, NEW: sw.zone_values(records) if new is None else new}

    def ask(name, rtype, server):
        answers = serve[server]
        if answers is None:
            return "REFUSED", set()
        return "NOERROR", set(answers.get((name.lower(), rtype), set()))

    return ask


def run(records=RECORDS, old=TODAY, flags=(), servers=(OLD,)):
    os.environ["CLOUDFLARE_API_TOKEN_FFC"] = "ffc"
    sw.prep.find_zone = lambda d, t: None if records is None else {"id": "z", "name": d}
    sw.imp.fetch_records = lambda z, t: records
    sw.delegation = lambda d: list(servers)
    ask = world(old)
    was, sw.differences = sw.differences, lambda d, z, s: was(d, z, s, ask)
    out = io.StringIO()
    try:
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(out):
            f = pathlib.Path(tmp) / "plan.json"
            rc = sw.main(["check", "--domains", D, "--target", f"{NEW},ns2.ffc.example", "--plan-out", str(f), *flags])
            return rc, json.loads(f.read_text(encoding="utf-8"))["domains"][0], out.getvalue()
    finally:
        sw.differences = was


def test_a_zone_that_answers_the_same_passes():
    rc, row, text = run()
    assert rc == 0 and row["stops"] == [] and "answers the same" in text, text


def test_a_missing_or_different_record_stops_the_run():
    rc, row, text = run([r for r in RECORDS if r["type"] != "MX"])
    assert rc == 1 and any("MX" in s and "would be lost" in s for s in row["stops"]), row
    assert "nothing will be switched" in text
    rc, row, _ = run([{**r, "content": "192.0.2.9"} if r["type"] == "A" else r for r in RECORDS])
    assert rc == 1 and any("different value" in s for s in row["stops"]), row


def test_a_leftover_second_mail_policy_stops_the_run():
    old = {**TODAY, ("_dmarc." + D, "TXT"): {"v=DMARC1; p=none"}}
    two = [{"type": "TXT", "name": "_dmarc." + D, "content": c} for c in ("v=DMARC1; p=none", "v=DMARC1; p=reject")]
    rc, row, _ = run(RECORDS + two, old)
    assert rc == 1 and any("_dmarc" in s for s in row["stops"]), row


def test_a_proxied_answer_is_an_unknown_server_and_stops_the_run():
    rc, row, _ = run(old={**TODAY, (D, "A"): {"104.21.5.6"}})
    assert rc == 1 and any("real server is not known" in s for s in row["stops"]), row


def test_a_name_beside_the_zone_is_probed():
    rc, row, _ = run(old={**TODAY, ("autodiscover." + D, "CNAME"): {"autodiscover.outlook.com"}})
    assert rc == 1 and any("autodiscover" in s for s in row["stops"]), row


def test_accepted_differences_are_notes():
    rc, row, text = run([], flags=("--accept", D))
    assert rc == 0 and row["stops"] == [] and len(row["notes"]) == 4 and "differences accepted" in text, row


def test_a_domain_nobody_answers_for_passes():
    rc, row, _ = run([], old=None)
    assert rc == 0 and "nothing to lose" in row["notes"][0], row


def test_no_zone_or_an_unreadable_registry_stops_the_run():
    assert run(None)[0] == 1
    assert run(servers=())[0] == 1


def test_a_domain_already_there_is_marked_done():
    rc, row, _ = run(servers=("ns1.ffc.example", "ns2.ffc.example"))
    assert rc == 0 and row["done"]


def test_a_cname_at_the_bare_domain_is_not_called_a_loss():
    recs = [{"type": "CNAME", "name": D, "content": "cdn.example.net"}, *RECORDS[1:]]
    rc, row, _ = run(recs)
    assert rc == 0 and any("will follow cdn.example.net" in n for n in row["notes"]), row


def test_input_mistakes_are_refused():
    for flags in (("--accept", "two.example.org"), ("--domains", "x_y"), ("--domains", f"{D},{D}"), ("--target", NEW)):
        try:
            assert run(flags=flags)[0] == 1, flags
        except (SystemExit, FileNotFoundError) as exc:
            assert exc.args, flags


def _confirm(ask, records=RECORDS, **over):
    _, row, _ = run(records)
    row.update(over)
    plan = {"target": [NEW, "ns2.ffc.example"], "domains": [row]}
    return sw.confirm(plan, D, tries=2, wait=0, ask=ask)


def test_confirm_goes_only_when_nothing_moved():
    assert _confirm(world()) == []
    assert "changed since" in _confirm(world({**TODAY, (D, "MX"): {"5 new.example.net"}}))[0]
    assert "does not give" in _confirm(world(new={(D, "A"): {"192.0.2.1"}}))[0]
    assert "does not answer" in _confirm(lambda n, t, s: ("REFUSED", set()))[0]
    assert sw.confirm({"target": [NEW], "domains": []}, D) == ["the plan does not cover this domain"]


def test_a_changed_answer_does_not_stop_an_accepted_domain():
    assert _confirm(world({**TODAY, (D, "MX"): {"5 new.example.net"}}), accepted=True) == []


def test_the_workflow_checks_first_and_both_writes_wait_for_approval():
    raw = WORKFLOW.read_text(encoding="utf-8")
    wf = yaml.safe_load(raw)
    inputs = (wf.get("on") or wf.get(True))["workflow_dispatch"]["inputs"]
    assert inputs["dry_run"]["default"] is True and inputs["purpose"]["required"] is True
    jobs = wf["jobs"]
    assert jobs["check"]["environment"] == "cloudflare-prod-read"
    assert jobs["zone_pair"]["environment"] == "cloudflare-prod-write"
    assert jobs["switch"]["environment"] == "whmcs-prod"
    for j in ("zone_pair", "switch"):
        # Both need only the check, so both gates open together and one review covers them.
        assert jobs[j]["needs"] == "check" and jobs[j]["if"] == "inputs.dry_run != true", j
    runs = {j: "\n".join(s.get("run", "") for s in jobs[j]["steps"]) for j in jobs}
    assert "whmcs" not in runs["check"] and "-Enable" not in runs["check"]
    assert runs["switch"].index("confirm") < runs["switch"].index("whmcs-domain-nameservers-update")
    assert "${{" not in "\n".join(runs.values()), "inputs reach the scripts through env only (#1080)"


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
                print(f"  FAIL {name}: {exc!r}")
    sys.exit(1 if failed else 0)
