"""Guards for the host shutdown tracker data (epic #1852).

`sites-list/host_shutdown.json` is hand-edited by the per-host shutdown threads
and rendered by ffcadmin.org/sites-list/host-shutdown and by a private tracking
page. A typo in a stage id would silently drop a site out of every count, so the
vocabulary is checked here. The file is public, so prices and email addresses
are refused outright: costs live only in the private tracking page.

Run: python3 tests/workflow-logic/test_host_shutdown_data.py
"""

from __future__ import annotations

import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_report import harden_report_streams

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
DATA = REPO_ROOT / "sites-list" / "host_shutdown.json"

HOST_STATUSES = {"not_started", "in_progress", "ready_to_cancel", "cancelled", "keep"}
BACKUP_STATES = {"todo", "in_progress", "done", "n/a"}
TOOL_KINDS = {"skill", "workflow", "script", "issue", "doc"}
STAGE_ORDER = ["todo", "backup", "copy", "parity", "cutover", "done"]
FORBIDDEN_KEYS = {"cost", "price", "amount", "renews", "renewal", "billing"}


def load() -> dict:
    return json.loads(DATA.read_text(encoding="utf-8"))


def walk(node, path="$"):
    if isinstance(node, dict):
        for k, v in node.items():
            yield f"{path}.{k}", k, v
            yield from walk(v, f"{path}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield f"{path}[{i}]", None, v
            yield from walk(v, f"{path}[{i}]")


def test_file_parses_and_has_schema_1():
    doc = load()
    assert doc.get("schema") == 1, "schema must be 1; bump it together with the ffcadmin renderer"
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", doc.get("updated_at", "")), "updated_at must be YYYY-MM-DD"
    assert isinstance(doc.get("epic"), int)


def test_file_date_is_not_older_than_any_site_entry():
    # ffcadmin.org shows the file date as "Tracker updated". An entry edited on
    # its own made that date wrong and held the weekly sync PR (ffcadmin #2191).
    doc = load()
    dates = [s["updated_at"] for h in doc["hosts"] for s in h["sites"] if s.get("updated_at")]
    newest = max(dates)
    assert doc["updated_at"] >= newest, f"updated_at is {doc['updated_at']} but a site entry is dated {newest}"


def test_stage_vocabulary_is_the_documented_order():
    ids = [s["id"] for s in load()["stages"]]
    assert ids == STAGE_ORDER, f"stages must be {STAGE_ORDER} in order, got {ids}"
    for s in load()["stages"]:
        assert s.get("label") and s.get("description"), f"stage {s['id']} needs a label and description"


def test_every_host_is_well_formed_and_unique():
    hosts = load()["hosts"]
    assert hosts, "no hosts"
    ids = [h["id"] for h in hosts]
    assert len(ids) == len(set(ids)), f"duplicate host ids: {ids}"
    for h in hosts:
        for key in ("id", "name", "issue", "status", "backup", "summary", "next_step", "sites"):
            assert key in h, f"host {h.get('id')} is missing {key}"
        assert isinstance(h["issue"], int), f"host {h['id']}: issue must be a number"
        assert h["status"] in HOST_STATUSES, f"host {h['id']}: status {h['status']!r} not in {HOST_STATUSES}"
        assert h["backup"] in BACKUP_STATES, f"host {h['id']}: backup {h['backup']!r} not in {BACKUP_STATES}"


def test_every_site_uses_a_declared_stage_and_plan():
    doc = load()
    stages = {s["id"] for s in doc["stages"]}
    plans = {p["id"] for p in doc["plans"]}
    for h in doc["hosts"]:
        for s in h["sites"]:
            assert s["stage"] in stages, f"{h['id']}/{s['domain']}: stage {s['stage']!r} not in {stages}"
            assert s["plan"] in plans, f"{h['id']}/{s['domain']}: plan {s['plan']!r} not in {plans}"
            assert s["domain"] == s["domain"].strip().lower(), f"{s['domain']!r}: domains are lower-case"


def test_a_domain_is_tracked_under_one_host_only():
    seen: dict[str, str] = {}
    for h in load()["hosts"]:
        for s in h["sites"]:
            d = s["domain"]
            assert d not in seen, f"{d} is listed under both {seen[d]} and {h['id']}"
            seen[d] = h["id"]


def test_links_and_tooling_are_well_formed():
    doc = load()
    for path, key, value in walk(doc):
        if key == "url":
            assert isinstance(value, str) and value.startswith("https://"), f"{path}: url must be https"
    for t in doc["tooling"]:
        assert t["kind"] in TOOL_KINDS, f"tool {t['name']}: kind {t['kind']!r} not in {TOOL_KINDS}"
        assert t.get("use") and t.get("status") and t.get("ref"), f"tool {t['name']} needs use/status/ref"


def test_public_file_carries_no_prices_or_email_addresses():
    for path, key, value in walk(load()):
        if key is not None:
            assert key.lower() not in FORBIDDEN_KEYS, f"{path}: costs belong in the private tracking page"
        if isinstance(value, str):
            assert not re.search(r"\$\s?\d", value), f"{path}: looks like a price: {value[:80]!r}"
            assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", value), f"{path}: looks like an email address"


def _fails_with(mutate, guard) -> bool:
    """Run `guard` against a mutated copy of the real file; True if it rejects it."""
    global load
    real = load
    doc = real()
    mutate(doc)
    load = lambda: doc  # noqa: E731
    try:
        guard()
    except AssertionError:
        return True
    finally:
        load = real
    return False


def test_the_guards_discriminate():
    # Non-vacuity: each guard must reject the defect it exists for.
    def bad_stage(d):
        d["hosts"][0]["sites"][0]["stage"] = "migrated"

    def dup_domain(d):
        d["hosts"][1]["sites"].append(dict(d["hosts"][0]["sites"][0]))

    def price(d):
        d["hosts"][0]["sites"][0]["note"] = "Plan is $839.88 a year"

    def cost_key(d):
        d["hosts"][0]["cost"] = "unknown"

    def email(d):
        d["hosts"][0]["summary"] = "forward to someone@example.org"

    def newer_site(d):
        d["hosts"][0]["sites"][0]["updated_at"] = "2999-01-01"

    assert _fails_with(newer_site, test_file_date_is_not_older_than_any_site_entry)
    assert _fails_with(bad_stage, test_every_site_uses_a_declared_stage_and_plan)
    assert _fails_with(dup_domain, test_a_domain_is_tracked_under_one_host_only)
    assert _fails_with(price, test_public_file_carries_no_prices_or_email_addresses)
    assert _fails_with(cost_key, test_public_file_carries_no_prices_or_email_addresses)
    assert _fails_with(email, test_public_file_carries_no_prices_or_email_addresses)
    assert not _fails_with(lambda d: None, test_every_site_uses_a_declared_stage_and_plan)


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_")]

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
