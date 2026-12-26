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
OLD, OLD2, NEW, NEW2 = "ns.old-host.net", "ns2.old-host.net", "ns1.ffc.example", "ns2.ffc.example"
PAIR = {(D, "NS"): {NEW, NEW2}}
TODAY = {
    (D, "SOA"): {"ns.old-host.net. x. 1 2 3 4 5"},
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


def world(old=TODAY, new=None, records=RECORDS, public=None, old2=None, broken=()):
    """Fake DNS. A server without answers refuses, a (name, type) in `broken` fails at the old host."""
    new = {**sw.zone_values(records), **PAIR} if new is None else new
    serve = {OLD: old, OLD2: old2, NEW: new, NEW2: new, **dict.fromkeys(sw.PUBLIC, public or {})}

    def ask(name, rtype, server):
        answers = serve[server]
        if answers is None:
            return sw.Answer("REFUSED", auth=False)
        if server == OLD and (name.lower(), rtype) in broken:
            return sw.Answer("SERVFAIL", auth=False)
        if server == OLD and ("under", name.lower()) in answers:
            return sw.Answer("NOERROR", auth=False, referral=True)
        return sw.Answer("NOERROR", frozenset(answers.get((name.lower(), rtype), set())))

    return ask


@contextlib.contextmanager
def registry(servers=(OLD,), signed=False):
    was, sw.registry = sw.registry, lambda d, ask=None: (list(servers), signed)
    try:
        yield
    finally:
        sw.registry = was


def run(records=RECORDS, old=TODAY, flags=(), servers=(OLD,), signed=False, **dns):
    os.environ["CLOUDFLARE_API_TOKEN_FFC"] = "ffc"
    sw.prep.find_zone = lambda d, t: None if records is None else {"id": "z", "name": d}
    sw.imp.fetch_records = lambda z, t: records
    ask = world(old, records=records or [], **dns)
    was, sw.check = sw.check, lambda *a: was(*a, ask)
    out = io.StringIO()
    try:
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(out), registry(servers, signed):
            f = pathlib.Path(tmp) / "plan.json"
            rc = sw.main(["check", "--domains", D, "--target", f"{NEW},{NEW2}", "--plan-out", str(f), *flags])
            return rc, json.loads(f.read_text(encoding="utf-8"))["domains"][0], out.getvalue()
    finally:
        sw.check = was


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
    # Behind a proxy a CNAME answers with an address only.
    rc, row, _ = run(old={**TODAY, ("lyncdiscover." + D, "A"): {"104.21.5.6"}})
    assert rc == 1 and any("A lyncdiscover" in s for s in row["stops"]), row


def test_accepted_differences_are_notes():
    rc, row, text = run([], flags=("--accept", D))
    assert rc == 0 and row["stops"] == [] and len(row["notes"]) == 4 and "differences accepted" in text, row


def test_a_domain_nobody_answers_for_passes_only_when_public_resolvers_agree():
    rc, row, text = run([], old=None)
    assert rc == 0 and "nothing to lose" in row["notes"][0] and "nobody answers today" in text, row
    rc, row, _ = run([], old=None, public={(D, "MX"): {"10 mx.example.net"}})
    assert rc == 1 and "can't be called dead" in row["stops"][0], row
    # A server that answers without authority is not the domain's own either.
    rc, row, _ = run([], old={k: v for k, v in TODAY.items() if k[1] != "SOA"}, public={(D, "A"): {"192.0.2.1"}})
    assert rc == 1, row


def test_a_failed_lookup_is_never_no_record_even_when_accepted():
    for flags in ((), ("--accept", D)):
        rc, row, _ = run(broken={(D, "MX")}, flags=flags)
        assert rc == 1 and any("did not answer (SERVFAIL)" in s for s in row["stops"]), row


def test_a_dnssec_record_at_the_registry_stops_the_run_even_when_accepted():
    rc, row, _ = run(signed=True, flags=("--accept", D))
    assert rc == 1 and any("DNSSEC" in s for s in row["stops"]), row


def test_a_subdomain_handed_elsewhere_stops_the_run():
    rc, row, _ = run(old={**TODAY, ("under", "mail." + D): set()})
    assert rc == 1 and any("handed to other nameservers" in s for s in row["stops"]), row


def test_hosts_that_records_point_at_are_asked_too():
    old = {**TODAY, (D, "MX"): {"10 odd-host." + D}, ("odd-host." + D, "A"): {"192.0.2.7"}}
    recs = [{**r, "content": "odd-host." + D} if r["type"] == "MX" else r for r in RECORDS]
    rc, row, _ = run(recs, old)
    assert rc == 1 and any("A odd-host" in s and "would be lost" in s for s in row["stops"]), row


def test_wildcards_are_read_once_and_compared():
    old = {**TODAY, **{(n + "." + D, "TXT"): {"any"} for n in ("zq7probe", "_dmarc", "default._domainkey")}}
    rc, row, _ = run(old=old)
    assert rc == 1 and [s for s in row["stops"]] == [f"TXT *.{D}: not in FFC's zone, would be lost"], row


def test_old_nameservers_that_disagree_stop_the_run():
    assert run(servers=(OLD, OLD2), old2=TODAY)[0] == 0
    rc, row, _ = run(servers=(OLD, OLD2), old2={**TODAY, (D, "MX"): {"5 other.example.net"}})
    assert rc == 1 and any("do not give the same" in s for s in row["stops"]), row


def test_the_public_plan_names_no_hidden_server_and_no_unseen_name():
    recs = [{**RECORDS[0], "content": "198.51.100.77", "proxied": True}, *RECORDS[1:],
            {"type": "A", "name": "unseen." + D, "content": "198.51.100.78"}]
    rc, row, text = run(recs)
    assert rc == 1 and any("through Cloudflare's proxy" in s for s in row["stops"]), row
    assert "1 record set(s)" in " ".join(row["notes"])
    for secret in ("198.51.100", "unseen"):
        assert secret not in json.dumps(row) + text, secret


def test_no_zone_or_an_unreadable_registry_stops_the_run():
    assert run(None)[0] == 1
    assert run(servers=())[0] == 1


def test_a_domain_already_there_is_marked_done():
    rc, row, _ = run(servers=(NEW, NEW2))
    assert rc == 0 and row["done"]


def test_a_cname_at_the_bare_domain_passes_when_it_gives_the_same_address():
    recs = [{"type": "CNAME", "name": D, "content": "cdn.example.net"}, *RECORDS[1:]]
    rc, row, _ = run(recs, public={("cdn.example.net", "A"): {"192.0.2.1", "192.0.2.2"}})
    assert rc == 0 and any("follows cdn.example.net" in n for n in row["notes"]), row
    rc, row, _ = run(recs, public={("cdn.example.net", "A"): {"192.0.2.99"}})
    assert rc == 1 and any("different address" in s for s in row["stops"]), row
    # Mail beside it is still compared.
    rc, row, _ = run([r for r in recs if r["type"] != "MX"], public={("cdn.example.net", "A"): {"192.0.2.1"}})
    assert rc == 1 and any(s.startswith("MX") for s in row["stops"]), row


def test_input_mistakes_are_refused():
    for flags in (("--accept", "two.example.org"), ("--domains", "x_y"), ("--domains", f"{D},{D}"), ("--target", NEW)):
        try:
            assert run(flags=flags)[0] == 1, flags
        except (SystemExit, FileNotFoundError) as exc:
            assert exc.args, flags


def _confirm(ask, records=RECORDS, old=TODAY, servers=(OLD,), signed=False, flags=()):
    _, row, _ = run(records, old, flags=flags)
    with registry(servers, signed):
        return sw.confirm({"target": [NEW, NEW2], "domains": [row]}, D, tries=2, wait=0, ask=ask)


def test_confirm_goes_only_when_nothing_moved():
    assert _confirm(world()) == []
    moved = {**TODAY, (D, "MX"): {"5 new.example.net"}}
    assert "changed since" in _confirm(world(moved))[0]
    assert "changed since" in _confirm(world(moved), flags=("--accept", D))[0]
    assert "does not give" in _confirm(world(new={**PAIR, (D, "A"): {"192.0.2.1"}}))[0]
    assert "FFC's pair" in _confirm(world(new=sw.zone_values(RECORDS)))[0]
    assert any("nobody answers" in x for x in _confirm(world(None)))
    assert any("not the ones in the plan" in x for x in _confirm(world(old2=TODAY), servers=(OLD2,)))
    assert any("DNSSEC" in x for x in _confirm(world(), signed=True))
    assert sw.confirm({"target": [NEW, NEW2], "domains": []}, D) == ["the plan does not cover this domain"]


def test_confirm_expects_the_proxy_for_a_redirect():
    recs = [{"type": "A", "name": n + D, "content": "192.0.2.1", "proxied": True} for n in ("", "www.")]
    proxy = {(n + D, "A"): {"104.21.5.6"} for n in ("", "www.")}
    accept = ("--accept", D)
    assert _confirm(world(None, new={**PAIR, **proxy}), recs, None, flags=accept) == []
    assert "no address" in _confirm(world(None, new={**PAIR, (D, "A"): {"192.0.2.1"}}), recs, None, flags=accept)[0]


def test_landed_waits_for_exactly_the_pair():
    with registry((NEW, NEW2)):
        assert sw.landed([NEW2, NEW], D, tries=1) == []
    with registry((NEW, NEW2, OLD)):
        assert "still lists" in sw.landed([NEW, NEW2], D, tries=2, wait=0)[0]


def test_dig_output_is_read_for_status_authority_and_referral():
    head = ";; ->>HEADER<<- opcode: QUERY, status: %s, id: 1\n;; flags: qr%s; QUERY: 1\n\n"
    said = {
        "ok": head % ("NOERROR", " aa") + f";; ANSWER SECTION:\n{D}. 60 IN TXT \"v=a\" \"b\"\nother.net. 60 IN TXT \"x\"\n",
        "cut": head % ("NOERROR", "") + f";; AUTHORITY SECTION:\n{D}. 60 IN NS a.example.net.\n",
        "bad": head % ("SERVFAIL", ""),
        "gone": ";; communications error: timed out\n",
    }
    was, sw.time.sleep = sw.time.sleep, lambda n: None
    real, sw.subprocess.run = sw.subprocess.run, lambda cmd, **k: type("R", (), {"stdout": said[cmd[7][1:]]})
    try:
        assert sw.dig(D, "TXT", "ok") == ("NOERROR", {"v=ab"}, True, False)
        assert sw.dig(D, "TXT", "cut") == ("NOERROR", frozenset(), False, True)
        assert sw.dig(D, "TXT", "bad").status == "SERVFAIL" and sw.dig(D, "TXT", "gone").status == "NOANSWER"
    finally:
        sw.time.sleep, sw.subprocess.run = was, real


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
    assert runs["switch"].index("-Exact") < runs["switch"].index(" landed ")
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
