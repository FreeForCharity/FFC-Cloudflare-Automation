"""Workflow 130 (DNS - Prepare Zones) and scripts/cloudflare-zones-prepare.py.

One approval creates and fills many zones, so everything that could be wrong in the list has to be
refused before the first write, and the run must never reach a nameserver at a registrar. Pinned
here against a fake Cloudflare API: no network.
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
SCRIPT = ROOT / "scripts" / "cloudflare-zones-prepare.py"
WORKFLOW = ROOT / ".github" / "workflows" / "130-dns-prepare-zones.yml"

_spec = importlib.util.spec_from_file_location("cf_zones_prepare", SCRIPT)
prep = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(prep)
prep.READ_WAIT = 0

LONG = "v=DKIM1; k=rsa; p=" + "A" * 300
GOOD = f"""; two domains
$ZONE one.example.org
@    3600 IN MX  10 mail.one.example.org.
mail 3600 IN A   192.0.2.10
www  300  IN CNAME example.github.io.
s1._domainkey 3600 IN TXT "{LONG[:255]}" "{LONG[255:]}"
$ZONE empty.example.net
"""


class FakeCloudflare:
    """Just enough of the API: zones per token, records per zone, and a log of every write."""

    def __init__(self, zones=None, fail=()):
        self.zones = zones or {}
        self.records: dict[str, list] = {}
        self.writes: list[tuple] = []
        self.fail = set(fail)

    def __call__(self, method, path, token, body=None):
        if method != "GET":
            self.writes.append((method, path, token, body))
        if path == "/accounts":
            return {"result": [{"id": "acct"}]}
        if path == "/zones":
            z = {"id": "z-" + body["name"], "name": body["name"], "status": "pending"}
            z["name_servers"] = ["a.ns.cloudflare.com", "b.ns.cloudflare.com"]
            self.zones[(token, body["name"])] = z
            return {"result": z}
        if path.startswith("/zones?name="):
            z = self.zones.get((token, path.split("=", 1)[1]))
            return {"result": [z] if z else []}
        zone_id = path.split("/")[2]
        have = self.records.setdefault(zone_id, [])
        if method == "POST":
            if body["name"] in self.fail:
                raise RuntimeError("refused by Cloudflare")
            rec = dict(body)
            if rec["type"] == "TXT":
                c = rec["content"]
                rec["content"] = " ".join(f'"{c[i:i + 255]}"' for i in range(0, len(c), 255))
            have.append(rec)
            return {"result": rec}
        return {"result": list(have), "result_info": {"total_pages": 1, "total_count": len(have)}}


def _run(text, fake, *flags):
    os.environ["CLOUDFLARE_API_TOKEN_FFC"] = "ffc"
    os.environ["CLOUDFLARE_API_TOKEN_CM"] = "cm"
    prep.imp._api = fake
    with tempfile.TemporaryDirectory() as tmp:
        f = pathlib.Path(tmp) / "zones.txt"
        f.write_text(text, encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            rc = prep.main(["--zones-file", str(f), *flags])
    return rc, json.loads(out.getvalue())


def _refused(text, contains, fake=None):
    fake = fake or FakeCloudflare()
    rc, v = _run(text, fake, "--apply")
    assert rc == 1 and contains in v["error"], v
    assert fake.writes == [], fake.writes


def test_a_preview_writes_nothing():
    fake = FakeCloudflare()
    rc, v = _run(GOOD, fake)
    assert rc == 0 and fake.writes == []
    assert [(z["zone"], z["new_zone"], z["to_add"]) for z in v["zones"]] == [
        ("one.example.org", True, 4),
        ("empty.example.net", True, 0),
    ]


def test_apply_makes_every_zone_and_reads_it_back():
    fake = FakeCloudflare()
    rc, v = _run(GOOD, fake, "--apply")
    assert rc == 0 and v["not_ok"] == 0, v
    one, empty = v["zones"]
    assert one["match"] == 4 and one["missing"] == [] and one["extra"] == []
    assert empty["created"] and empty["match"] == 0
    made = [b for m, p, _, b in fake.writes if p == "/zones"]
    assert all(b["type"] == "full" and b["jump_start"] is False for b in made)
    assert {t for _, _, t, _ in fake.writes} == {"ffc"}


def test_text_and_mail_may_share_a_name_with_a_cname_but_an_address_may_not():
    text = "$ZONE one.example.org\nx 300 IN CNAME a.example.net.\nx 300 IN TXT \"t\"\n"
    rc, v = _run(text + "x 300 IN MX 0 m.example.net.\n", FakeCloudflare())
    assert rc == 0 and v["zones"][0]["to_add"] == 3, v
    _refused(text + "x 300 IN A 203.0.113.9\n", "a CNAME cannot share its name")


def test_a_second_run_adds_nothing():
    fake = FakeCloudflare()
    _run(GOOD, fake, "--apply")
    before = len(fake.writes)
    rc, v = _run(GOOD, fake, "--apply")
    assert rc == 0 and len(fake.writes) == before, fake.writes[before:]


def test_one_bad_block_refuses_the_whole_run():
    _refused(GOOD + "$ZONE bad.example.com\n@ 3600 IN MX nohost\n", "bad.example.com")


def test_a_proxy_address_is_refused_as_an_origin():
    for value in ("A 104.21.5.6", "A 172.67.1.2", "AAAA 2606:4700:3030::6815:506"):
        _refused(f"$ZONE one.example.org\n@ 300 IN {value}\n", "Cloudflare's proxy")


def test_an_active_zone_is_refused():
    live = {("ffc", "one.example.org"): {"id": "z", "status": "active"}}
    _refused(GOOD, "is active", FakeCloudflare(live))


def test_a_zone_in_the_other_account_is_refused():
    other = {("cm", "empty.example.net"): {"id": "z", "status": "active"}}
    _refused(GOOD, "other Cloudflare account", FakeCloudflare(other))
    both = {
        ("ffc", "empty.example.net"): {"id": "z1", "status": "pending"},
        ("cm", "empty.example.net"): {"id": "z2", "status": "active"},
    }
    _refused(GOOD, "other Cloudflare account", FakeCloudflare(both))


def test_a_pending_zone_with_a_different_value_or_a_proxied_record_is_refused():
    for rec, why in (
        ({"type": "CNAME", "name": "www.one.example.org", "content": "old.example.com"}, "different"),
        ({"type": "A", "name": "mail.one.example.org", "content": "192.0.2.99"}, "different"),
        ({"type": "A", "name": "x.one.example.org", "content": "192.0.2.9", "proxied": True}, "proxied"),
    ):
        fake = FakeCloudflare({("ffc", "one.example.org"): {"id": "z1", "status": "pending"}})
        fake.records["z1"] = [rec]
        _refused(GOOD, why, fake)


def test_an_error_names_the_line_in_the_file_and_a_bad_address_is_one():
    _refused("; note\n$ZONE a.org\n\n; more\nx 300 IN AAAA 2001:db8::zz\n", "line 5: 2001:db8::zz")
    _refused("$ZONE a.org\nx 300 IN A 2001:db8::1\n", "line 2: 2001:db8::1")


def test_block_mistakes_are_refused():
    _refused("@ 300 IN A 192.0.2.1\n", "before the first $ZONE")
    _refused("$ZONE a.org\n$ZONE A.org.\n", "more than one block")
    _refused("$ZONE\n", "opens with")
    _refused("$ORIGIN example.org.\n", "use $ZONE")


def test_a_half_filled_zone_still_gets_the_ffc_defaults():
    with tempfile.TemporaryDirectory() as tmp:
        names = pathlib.Path(tmp) / "names.txt"
        fake = FakeCloudflare(fail={"mail.one.example.org"})
        rc, _ = _run(GOOD, fake, "--apply", "--names-out", str(names))
        assert rc == 1 and names.read_text(encoding="utf-8").split() == ["one.example.org", "empty.example.net"]


def test_a_record_cloudflare_refuses_fails_that_zone_and_the_run():
    fake = FakeCloudflare(fail=["www.one.example.org"])
    rc, v = _run(GOOD, fake, "--apply")
    assert rc == 1 and v["not_ok"] == 1
    assert v["zones"][0]["missing"] and v["zones"][1]["ok"], "the other zone must still be made"


class LateCloudflare(FakeCloudflare):
    """The list of a freshly written zone is short, or disagrees with its total, for a few reads."""

    late = 3

    def __call__(self, method, path, token, body=None):
        res = super().__call__(method, path, token, body)
        if "/dns_records?" in path and res["result"] and self.late > 0:
            self.late -= 1
            res["result"] = res["result"][:-1]
            if self.late % 2:
                res["result_info"]["total_count"] = len(res["result"])
        return res


def test_a_late_record_list_is_waited_for():
    fake = LateCloudflare()
    rc, v = _run(GOOD, fake, "--apply")
    assert rc == 0 and v["zones"][0]["match"] == 4, v
    fake = LateCloudflare()
    fake.late = 1000
    rc, v = _run(GOOD, fake, "--apply")
    assert rc == 1 and v["zones"][0]["status"] == "pending", v


class RestoredCloudflare(FakeCloudflare):
    """Cloudflare hands a zone it deleted earlier its old records back."""

    restored = [
        {"type": "A", "name": "mail.one.example.org", "content": "192.0.2.10", "ttl": 3600},
        {"type": "TXT", "name": "one.example.org", "content": '"left over"', "ttl": 300},
    ]

    def __call__(self, method, path, token, body=None):
        res = super().__call__(method, path, token, body)
        if method == "POST" and path == "/zones" and body["name"] == "one.example.org":
            self.records["z-one.example.org"] = [dict(r) for r in self.restored]
        return res


def test_a_zone_that_comes_back_with_old_records_is_finished_and_they_are_reported():
    fake = RestoredCloudflare()
    rc, v = _run(GOOD, fake, "--apply")
    one = v["zones"][0]
    assert rc == 1 and one["match"] == 4 and one["extra"] == ['TXT one.example.org "left over"'], v
    assert one["failed"] == [], "what was already there is not a failure"
    fake = RestoredCloudflare()
    fake.restored = [{"type": "A", "name": "www.one.example.org", "content": "192.0.2.7"}]
    rc, v = _run(GOOD, fake, "--apply")
    assert rc == 1 and "do not fit" in v["zones"][0]["failed"][0] and v["zones"][1]["ok"], v


def test_extra_records_are_reported_never_removed():
    fake = FakeCloudflare({("ffc", "one.example.org"): {"id": "z1", "status": "pending"}})
    fake.records["z1"] = [{"type": "A", "name": "old.one.example.org", "content": "192.0.2.9"}]
    rc, v = _run(GOOD, fake, "--apply")
    assert rc == 0 and v["zones"][0]["extra"] == ["A old.one.example.org 192.0.2.9"]
    src = SCRIPT.read_text(encoding="utf-8")
    for verb in ('"PUT"', '"PATCH"', '"DELETE"'):
        assert verb not in src, verb


TWO_NAMES = """$ZONE one.example.com
$REDIRECT one.example.org
@   300 IN A 192.0.2.1
www 300 IN A 192.0.2.1
"""


def test_a_second_name_carries_its_redirect_to_the_workflow():
    fake = FakeCloudflare()
    rc, v = _run(TWO_NAMES, fake, "--apply")
    assert rc == 0 and v["zones"][0]["redirect"] == "one.example.org" and v["zones"][0]["match"] == 2, v
    for rec in fake.records["z-one.example.com"]:
        rec["proxied"] = True  # what the redirect step leaves behind
    before = len(fake.writes)
    rc, v = _run(TWO_NAMES, fake, "--apply")
    assert rc == 0 and len(fake.writes) == before, "a second run must accept its own redirect"
    rc, v = _run(GOOD, FakeCloudflare())
    assert rc == 0 and v["zones"][0]["redirect"] is None


def test_redirect_mistakes_are_refused():
    _refused(TWO_NAMES.replace("www 300 IN A 192.0.2.1\n", ""), "needs a record at www.one.example.com")
    for bad in ("$REDIRECT", "$REDIRECT one.example.com", "$REDIRECT www.one.example.com", "$REDIRECT https://one.example.org",
                "$REDIRECT a.org\n$REDIRECT b.org"):
        _refused(TWO_NAMES.replace("$REDIRECT one.example.org", bad), "$REDIRECT main.example.org")
    _refused("$REDIRECT a.org\n" + GOOD, "line 1")


def test_the_workflow_is_gated_and_never_reaches_a_registrar():
    raw = WORKFLOW.read_text(encoding="utf-8")
    wf = yaml.safe_load(raw)
    inputs = (wf.get("on") or wf.get(True))["workflow_dispatch"]["inputs"]
    assert inputs["dry_run"]["default"] is True
    jobs = wf["jobs"]
    assert jobs["preview"]["environment"] == "cloudflare-prod-read"
    assert jobs["apply"]["environment"] == "cloudflare-prod-write"
    assert jobs["apply"]["if"] == "inputs.dry_run != true"
    assert jobs["apply"]["needs"] == "preview"
    runs = {j: "\n".join(s.get("run", "") for s in jobs[j]["steps"]) for j in jobs}
    assert "Set-CloudflareRedirectRule.ps1" in runs["apply"] and "redirect" not in runs["preview"]
    assert "--apply" in runs["apply"] and "--apply" not in runs["preview"]
    code = "\n".join(runs.values())
    for word in ("whmcs", "nameservers-update", "registrar", "enom"):
        assert word not in code.lower(), word
    assert "${{" not in code, "inputs reach the scripts through env only (#1080)"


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
