"""Workflow 128 (DNS - Import Records into Zone) and scripts/cloudflare-dns-import.py.

The importer copies a whole zone from another DNS provider into a pending Cloudflare zone before a
nameserver move. A wrong record breaks mail or a site the moment the nameservers change, so the
parser and the plan are pinned here without any network: what is parsed, what is refused before
any write, and that nothing is ever proxied, edited or deleted.
"""

from __future__ import annotations

import importlib.util
import pathlib
import sys

import yaml

from wf_report import harden_report_streams

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "cloudflare-dns-import.py"
WORKFLOW = ROOT / ".github" / "workflows" / "128-dns-import-records.yml"

_spec = importlib.util.spec_from_file_location("cf_dns_import", SCRIPT)
imp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(imp)

ZONE = "example.org"
SAMPLE = """$ORIGIN example.org.
; a comment line
example.org.            3600  IN  MX     1 aspmx.l.google.com.
@                       3600  IN  MX     5 alt1.aspmx.l.google.com.
@                       3600  IN  TXT    "v=spf1 include:_spf.google.com ~all"
www.example.org.        300   IN  CNAME  example.github.io.
shop                    300   IN  A      192.0.2.10
shop                    300   IN  AAAA   2001:db8::10
*.example.org.          86400 IN  A      192.0.2.1
s1._domainkey           3600  IN  CNAME  s1.domainkey.u1.wl1.sendgrid.net.
"""


def _raises(fn, *args, contains: str = ""):
    try:
        fn(*args)
    except imp.PlanError as exc:
        assert contains in str(exc), f"expected {contains!r} in {exc}"
        return
    raise AssertionError("expected PlanError")


def test_a_bind_list_parses_into_cloudflare_records():
    recs = imp.parse_records(SAMPLE, ZONE)
    assert len(recs) == 8
    mx = [r for r in recs if r["type"] == "MX"]
    assert {(r["priority"], r["content"]) for r in mx} == {
        (1, "aspmx.l.google.com"),
        (5, "alt1.aspmx.l.google.com"),
    }
    txt = [r for r in recs if r["type"] == "TXT"][0]
    assert txt["name"] == ZONE and txt["content"] == "v=spf1 include:_spf.google.com ~all"
    names = {r["name"] for r in recs}
    assert {"shop.example.org", "*.example.org", "s1._domainkey.example.org"} <= names


def test_every_record_that_can_be_proxied_is_dns_only():
    for r in imp.parse_records(SAMPLE, ZONE):
        if r["type"] in ("A", "AAAA", "CNAME"):
            assert r["proxied"] is False, r


def test_multi_string_txt_is_joined():
    recs = imp.parse_records('@ 3600 IN TXT "v=DKIM1; k=rsa; " "p=ABC"\n', ZONE)
    assert recs[0]["content"] == "v=DKIM1; k=rsa; p=ABC"


def test_a_name_outside_the_zone_is_refused():
    _raises(imp.parse_records, "evil.example.com. 300 IN A 192.0.2.5\n", ZONE, contains="outside")


def test_an_unsupported_type_is_refused():
    _raises(imp.parse_records, "@ 300 IN PTR host.example.org.\n", ZONE, contains="not supported")


SRV_LINE = "_sip._tls 3600 IN SRV 100 1 443 sipdir.online.lync.com.\n"


def test_an_srv_record_is_sent_as_structured_data():
    rec = imp.parse_records(SRV_LINE, ZONE)[0]
    assert rec["name"] == "_sip._tls.example.org" and rec["type"] == "SRV"
    body = imp._payload(rec)
    assert body == {
        "type": "SRV",
        "name": "_sip._tls.example.org",
        "ttl": 3600,
        "data": {"priority": 100, "weight": 1, "port": 443, "target": "sipdir.online.lync.com"},
    }, body


def test_the_other_types_are_sent_as_parsed():
    for rec in imp.parse_records(SAMPLE, ZONE):
        assert imp._payload(rec) == rec


def test_an_srv_already_in_the_zone_is_not_created_again():
    wanted = imp.parse_records(SRV_LINE, ZONE)
    live = {"type": "SRV", "name": "_sip._tls.example.org", "priority": 100}
    for content in ("1\t443\tsipdir.online.lync.com", "1 443 sipdir.online.lync.com."):
        plan = imp.build_plan(wanted, [{**live, "content": content}])
        assert [p["action"] for p in plan] == ["exists"], content
    for other in (
        {**live, "content": "1 5061 sipdir.online.lync.com"},
        {**live, "content": "1 443 sipdir.online.lync.com", "priority": 10},
    ):
        plan = imp.build_plan(wanted, [other])
        assert [p["action"] for p in plan] == ["create"], other


def test_a_malformed_srv_is_refused():
    for value in ("100 1 sipdir.example.net.", "100 1 70000 sipdir.example.net.", "100 1 443"):
        line = f"_sip._tls 3600 IN SRV {value}\n"
        _raises(imp.parse_records, line, ZONE, contains="SRV needs")
    line = "sip 3600 IN SRV 100 1 443 sipdir.example.net.\n"
    _raises(imp.parse_records, line, ZONE, contains="_service._proto")


def test_apex_ns_is_refused():
    _raises(imp.parse_records, "@ 3600 IN NS ns1.other.net.\n", ZONE, contains="apex NS")


def test_a_bad_ttl_is_refused():
    _raises(imp.parse_records, "@ 30 IN A 192.0.2.5\n", ZONE, contains="TTL")


def test_a_malformed_mx_is_refused():
    _raises(imp.parse_records, "@ 3600 IN MX aspmx.l.google.com\n", ZONE, contains="MX needs")


def test_a_dkim_value_without_quotes_is_refused_not_cut():
    line = "s1._domainkey 3600 IN TXT v=DKIM1; k=rsa; p=ABC\n"
    _raises(imp.parse_records, line, ZONE, contains="must be in quotes")


def test_a_comment_after_a_quoted_value_is_dropped_not_joined():
    recs = imp.parse_records('@ 3600 IN TXT "v=spf1 -all" ; the old one\n', ZONE)
    assert recs[0]["content"] == "v=spf1 -all"


def test_text_after_a_quoted_value_is_refused():
    _raises(imp.parse_records, '@ 3600 IN TXT "v=spf1" -all\n', ZONE, contains="after the quoted")


def test_an_indented_line_does_not_name_a_record_after_its_ttl():
    text = "@ 3600 IN MX 1 mx.example.net.\n   3600 IN MX 5 mx2.example.net.\n"
    _raises(imp.parse_records, text, ZONE, contains="gives no name")
    recs = imp.parse_records("  www 300 IN A 192.0.2.5\n", ZONE)
    assert recs[0]["name"] == "www.example.org"
    _raises(imp.parse_records, "\t1H IN A 192.0.2.5\n", ZONE, contains="gives no name")
    recs = imp.parse_records("  mx A 192.0.2.5\n  ns 300 IN A 192.0.2.6\n", ZONE)
    assert [r["name"] for r in recs] == ["mx.example.org", "ns.example.org"]


def test_an_escaped_semicolon_loses_its_backslash():
    recs = imp.parse_records('_dmarc 300 IN TXT "v=DMARC1\\; p=none"\n', ZONE)
    assert recs[0]["content"] == "v=DMARC1; p=none"


def test_a_comment_after_a_caa_value_is_dropped():
    recs = imp.parse_records('@ 300 IN CAA 0 issue "letsencrypt.org" ; note\n', ZONE)
    assert recs[0]["content"] == '0 issue "letsencrypt.org"'


def test_an_empty_list_is_refused():
    _raises(imp.parse_records, "; nothing\n", ZONE, contains="empty")


def test_a_cname_beside_another_record_is_refused_before_any_write():
    text = "nolef 300 IN CNAME cdn.example.net.\nnolef 3600 IN MX 5 mx1.example.net.\n"
    _raises(imp.build_plan, imp.parse_records(text, ZONE), [], contains="CNAME cannot share")


def test_a_cname_that_conflicts_with_the_zone_is_refused():
    wanted = imp.parse_records("www 300 IN CNAME example.github.io.\n", ZONE)
    existing = [{"type": "A", "name": "www.example.org", "content": "192.0.2.9"}]
    _raises(imp.build_plan, wanted, existing, contains="CNAME cannot share")


def test_a_duplicate_line_is_refused():
    text = "shop 300 IN A 192.0.2.10\nshop 300 IN A 192.0.2.10\n"
    _raises(imp.build_plan, imp.parse_records(text, ZONE), [], contains="duplicate")


def test_a_record_already_in_the_zone_is_skipped_not_rewritten():
    wanted = imp.parse_records(SAMPLE, ZONE)
    existing = [
        {"type": "TXT", "name": ZONE, "content": '"v=spf1 include:_spf.google.com ~all"'},
        {"type": "MX", "name": ZONE, "content": "aspmx.l.google.com.", "priority": 1},
    ]
    plan = imp.build_plan(wanted, existing)
    actions = {(p["record"]["type"], p["record"]["content"]): p["action"] for p in plan}
    assert actions[("TXT", "v=spf1 include:_spf.google.com ~all")] == "exists"
    assert actions[("MX", "aspmx.l.google.com")] == "exists"
    assert sum(1 for p in plan if p["action"] == "create") == len(wanted) - 2


def test_the_script_only_ever_posts_records():
    # Add-only: no PUT, PATCH or DELETE anywhere in the importer.
    src = SCRIPT.read_text(encoding="utf-8")
    for verb in ('"PUT"', '"PATCH"', '"DELETE"'):
        assert verb not in src, verb


def test_the_write_job_is_gated_and_skipped_on_a_dry_run():
    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    on = wf.get("on") or wf.get(True)
    inputs = on["workflow_dispatch"]["inputs"]
    assert inputs["dry_run"]["default"] is True
    assert inputs["allow_active_zone"]["default"] is False
    jobs = wf["jobs"]
    assert jobs["preview"]["environment"] == "cloudflare-prod-read"
    assert jobs["apply"]["environment"] == "cloudflare-prod-write"
    assert jobs["apply"]["if"] == "inputs.dry_run != true"
    assert jobs["apply"]["needs"] == "preview"
    apply_run = "\n".join(s.get("run", "") for s in jobs["apply"]["steps"])
    preview_run = "\n".join(s.get("run", "") for s in jobs["preview"]["steps"])
    assert "--apply" in apply_run and "--apply" not in preview_run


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
