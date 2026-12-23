"""Workflow 129 and scripts/cloudflare-pages-challenge.py.

One approval writes to dozens of live zones, so what is pinned here is the blast radius: the only
record it can write is a challenge TXT, the input cannot name another one, a bad line stops the
run before any write, and nothing is ever edited or deleted.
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

from wf_report import run_module_tests

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "cloudflare-pages-challenge.py"
WORKFLOW = ROOT / ".github" / "workflows" / "129-pages-domain-challenge.yml"

_spec = importlib.util.spec_from_file_location("cf_pages_challenge", SCRIPT)
mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mod)

A = "0123456789abcdef0123456789abcd"
B = "abcdef0123456789abcdef01234567"


def _raises(fn, *args, contains: str):
    try:
        fn(*args)
    except mod.PlanError as exc:
        assert contains in str(exc), f"expected {contains!r} in {exc}"
        return
    raise AssertionError("expected PlanError")


class FakeCloudflare:
    """Zones by account token, records by zone id. Refuses every verb but GET and POST."""

    def __init__(self, zones, records=None, fail_post=()):
        self.zones, self.records, self.fail_post = zones, records or {}, fail_post
        self.posts = []

    def __call__(self, method, path, token, body=None):
        if method == "GET" and path.startswith("/zones?name="):
            name = path.split("=", 1)[1]
            hit = name in self.zones.get(token, ())
            return {"result": [{"id": name, "status": "active"}] if hit else []}
        if method == "GET":
            rows = self.records.get(path.split("/")[2], [])
            return {"result": rows, "result_info": {"total_pages": 1, "total_count": len(rows)}}
        assert method == "POST", f"unexpected {method} {path}"
        zone = path.split("/")[2]
        if zone in self.fail_post:
            raise RuntimeError("refused by Cloudflare")
        self.posts.append((token, zone, body))
        return {"result": {}}


def _run(text, fake, *flags):
    saved_api, saved_env = mod.dns._api, dict(os.environ)
    mod.dns._api = fake
    os.environ.update({"CLOUDFLARE_API_TOKEN_FFC": "ffc", "CLOUDFLARE_API_TOKEN_CM": "cm"})
    out, err = io.StringIO(), io.StringIO()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "domains.txt"
            path.write_text(text, encoding="utf-8")
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = mod.main(["--domains-file", str(path), *flags])
    finally:
        mod.dns._api = saved_api
        os.environ.clear()
        os.environ.update(saved_env)
    return rc, json.loads(out.getvalue()), err.getvalue()


def test_lines_parse_and_blanks_and_comments_are_skipped():
    text = f"# from the settings page\n\nExample.org {A}\n  staging.example.net\t{B}\n"
    assert mod.parse_domains(text) == [("example.org", A), ("staging.example.net", B)]


def test_bad_lines_are_refused_by_line_number():
    _raises(mod.parse_domains, "example.org\n", contains="line 1: expected")
    _raises(mod.parse_domains, f"a.org {A}\nb.org READ-AGAIN\n", contains="line 2: the code for b.org")
    _raises(mod.parse_domains, f"a.org {A.upper()}\n", contains="30 hex")
    _raises(mod.parse_domains, f"*.a.org {A}\n", contains="not a domain name")
    _raises(mod.parse_domains, f"a.org {A}\nA.org {B}\n", contains="listed twice")
    _raises(mod.parse_domains, "\n# nothing\n", contains="empty")
    many = "".join(f"d{i}.org {A}\n" for i in range(mod.MAX_DOMAINS + 1))
    _raises(mod.parse_domains, many, contains="more than")


def test_dry_run_writes_nothing():
    fake = FakeCloudflare({"ffc": {"a.org"}})
    rc, verdict, _ = _run(f"a.org {A}\n", fake)
    assert rc == 0 and fake.posts == []
    assert verdict["to_create"] == 1 and verdict["results"][0]["status"] == "planned"


def test_apply_posts_only_the_challenge_txt_in_the_right_account_and_zone():
    fake = FakeCloudflare({"ffc": {"a.org"}, "cm": {"b.net"}})
    rc, verdict, _ = _run(f"a.org {A}\nstaging.b.net {B}\n", fake, "--apply")
    prefix = "_github-pages-challenge-freeforcharity"
    assert rc == 0 and verdict["failed"] == 0
    assert fake.posts == [
        ("ffc", "a.org", {"type": "TXT", "name": f"{prefix}.a.org", "content": A, "ttl": 1}),
        ("cm", "b.net", {"type": "TXT", "name": f"{prefix}.staging.b.net", "content": B, "ttl": 1}),
    ]


def test_one_unknown_domain_stops_the_run_before_any_write():
    fake = FakeCloudflare({"ffc": {"a.org"}})
    rc, verdict, err = _run(f"a.org {A}\nelsewhere.org {B}\n", fake, "--apply")
    assert rc == 1 and fake.posts == []
    assert "elsewhere.org: no zone" in verdict["error"] and "::error::" in err


def test_an_existing_code_is_skipped_and_an_older_one_is_left():
    name = "_github-pages-challenge-freeforcharity.a.org"
    same = {"type": "TXT", "name": name, "content": f'"{A}"'}
    old = {"type": "TXT", "name": name, "content": B}
    fake = FakeCloudflare({"ffc": {"a.org"}}, {"a.org": [same]})
    rc, verdict, _ = _run(f"a.org {A}\n", fake, "--apply")
    assert rc == 0 and fake.posts == [] and verdict["already_present"] == 1
    fake = FakeCloudflare({"ffc": {"a.org"}}, {"a.org": [old]})
    rc, _, err = _run(f"a.org {A}\n", fake, "--apply")
    assert rc == 0 and len(fake.posts) == 1 and "stay as they are" in err


def test_a_cname_at_the_challenge_name_is_refused():
    row = {"type": "CNAME", "name": "_github-pages-challenge-freeforcharity.a.org", "content": "x"}
    fake = FakeCloudflare({"ffc": {"a.org"}}, {"a.org": [row]})
    rc, verdict, _ = _run(f"a.org {A}\n", fake, "--apply")
    assert rc == 1 and fake.posts == [] and "is a CNAME" in verdict["error"]


def test_one_failed_write_is_reported_and_the_rest_still_land():
    fake = FakeCloudflare({"ffc": {"a.org", "b.org"}}, fail_post=("a.org",))
    rc, verdict, _ = _run(f"a.org {A}\nb.org {B}\n", fake, "--apply")
    assert rc == 1 and verdict["failed"] == 1
    assert [r["status"] for r in verdict["results"]] == ["failed", "created"]


def test_the_script_never_edits_or_deletes():
    src = SCRIPT.read_text(encoding="utf-8")
    for verb in ('"PUT"', '"PATCH"', '"DELETE"'):
        assert verb not in src, verb


def test_the_write_job_is_gated_and_skipped_on_a_dry_run():
    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    on = wf.get("on") or wf.get(True)
    assert on["workflow_dispatch"]["inputs"]["dry_run"]["default"] is True
    jobs = wf["jobs"]
    assert jobs["preview"]["environment"] == "cloudflare-prod-read"
    assert jobs["apply"]["environment"] == "cloudflare-prod-write"
    assert jobs["apply"]["if"] == "inputs.dry_run != true"
    assert jobs["apply"]["needs"] == "preview"
    apply_run = "\n".join(s.get("run", "") for s in jobs["apply"]["steps"])
    preview_run = "\n".join(s.get("run", "") for s in jobs["preview"]["steps"])
    assert "--apply" in apply_run and "--apply" not in preview_run


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    sys.exit(1 if run_module_tests(tests) else 0)
