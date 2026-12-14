"""Tests for scripts/fetch-live-assets.py and the shape of workflow 709.

709 fetches named files from live charity sites and commits them to fetch-results/<branch>
it runs on (2026-12-14: cloud sessions could not reach the sites or download
artifacts, so static-copy repairs stalled on missing images and pages).
What must hold: only https, destinations cannot escape the output folder, a
bad request file fails loudly (exit 2) instead of reading as "nothing to
fetch", a failed URL is logged rather than aborting the rest, and the workflow
refuses main and carries no credentials.
"""

from __future__ import annotations

import importlib.util
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_report import harden_report_streams

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "fetch-live-assets.py"
WORKFLOW = REPO / ".github" / "workflows" / "709-website-fetch-live-assets.yml"

_spec = importlib.util.spec_from_file_location("fetch_live_assets", SCRIPT)
mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mod)


def run(request_text, fetcher):
    with tempfile.TemporaryDirectory() as d:
        req = pathlib.Path(d) / "r.txt"
        req.write_text(request_text, encoding="utf-8")
        out = pathlib.Path(d) / "out"
        rc = mod.main([str(req), "--out", str(out), "--max-bytes", "100"], fetcher=fetcher)
        files = {str(p.relative_to(out)): p.read_bytes() for p in out.rglob("*") if p.is_file()} if out.exists() else {}
        return rc, files


def test_default_destination_is_host_and_path():
    assert mod.parse("https://a.org/x/y.png\n") == [("https://a.org/x/y.png", "a.org/x/y.png")]


def test_a_trailing_slash_becomes_index_html():
    assert mod.parse("https://a.org/p/\n") == [("https://a.org/p/", "a.org/p/index.html")]


def test_comments_and_blank_lines_are_ignored():
    assert mod.parse("# note\n\nhttps://a.org/z.png  z.png\n") == [("https://a.org/z.png", "z.png")]


def test_http_is_refused():
    try:
        mod.parse("http://a.org/x\n")
    except ValueError as e:
        assert "https" in str(e)
    else:
        raise AssertionError("http accepted")


def test_destinations_cannot_escape_the_output():
    for bad in ("https://a.org/x ../up", "https://a.org/x /abs"):
        try:
            mod.parse(bad)
        except ValueError as e:
            assert "relative path" in str(e), e
        else:
            raise AssertionError(f"accepted {bad}")


def test_a_bad_request_file_exits_2():
    rc, files = run("ftp://a.org/x\n", lambda u, m: ("200", b"x"))
    assert rc == 2 and files == {}, (rc, files)


def test_an_empty_request_file_exits_2():
    rc, _ = run("# nothing\n", lambda u, m: ("200", b"x"))
    assert rc == 2, rc


def test_failures_are_logged_and_the_rest_still_fetched():
    def fake(url, max_bytes):
        return ("404", None) if "missing" in url else ("200", b"data")

    rc, files = run("https://a.org/missing.png\nhttps://a.org/ok.png\n", fake)
    assert rc == 0, rc
    assert files.get("a.org/ok.png") == b"data", files.keys()
    log = files["fetch-log.tsv"].decode()
    assert "404\t0\t\ta.org/missing.png" in log, log
    assert "a.org/missing.png" not in files, files.keys()


def test_workflow_refuses_main_and_loads_no_credentials():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "refs/heads/main" in text and "exit 1" in text, "main refusal missing"
    assert "environment:" not in text, "709 must not use a deployment environment"
    assert "secrets." not in text, "709 must not read secrets"
    assert "from-kv" not in text, "709 must not load Key Vault credentials"


def test_workflow_pushes_only_to_the_fetch_results_branch():
    import re
    text = WORKFLOW.read_text(encoding="utf-8")
    assert 'dest="fetch-results/${SRC_REF}"' in text, "results branch name changed"
    pushes = re.findall(r"git push[^\n]*", text)
    assert pushes, "no push found"
    for p in pushes:
        assert 'refs/heads/$dest' in p, "709 may push only to fetch-results/<branch>: " + p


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
            print(f"  FAIL {t.__name__}: {str(e)[:600]}")
    sys.exit(1 if failures else 0)
