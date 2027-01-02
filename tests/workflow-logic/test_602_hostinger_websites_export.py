"""Unit tests for scripts/hostinger-websites-export.py (workflow 602).

The Hostinger API token is unscoped, so the script is the only thing keeping this
lane read-only. These tests pin the properties that promise rests on: GET only, one
pinned host and path, redirects refused, the token never in output, and paging that
ends.
"""

from __future__ import annotations

import importlib.util
import io
import os
import pathlib
import subprocess
import sys
import tempfile
from contextlib import redirect_stdout

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_report import harden_report_streams

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "hostinger-websites-export.py"
WORKFLOW = REPO / ".github" / "workflows" / "602-hostinger-websites-export.yml"


def _load():
    spec = importlib.util.spec_from_file_location("hostinger_export", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


M = _load()


def test_self_test_passes():
    r = subprocess.run(
        [sys.executable, str(SCRIPT), "--self-test"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    assert r.returncode == 0 and "self-test passed" in r.stdout, r.stdout + r.stderr


def test_host_and_path_are_pinned():
    assert M.API_HOST == "https://developers.hostinger.com", M.API_HOST
    assert M.API_PATH == "/api/hosting/v1/websites", M.API_PATH


def test_only_get_is_sent():
    src = SCRIPT.read_text(encoding="utf-8")
    assert 'method="GET"' in src
    for verb in ("POST", "PUT", "PATCH", "DELETE"):
        assert f'method="{verb}"' not in src, verb


def test_a_redirect_is_refused():
    handler = M._NoRedirect()
    try:
        handler.redirect_request(None, None, 302, "Found", {}, "https://elsewhere.example/")
    except M.ExportError as e:
        assert "Refusing to follow" in str(e)
    else:
        raise AssertionError("redirect was followed")


def test_token_is_sent_as_an_unredirected_header():
    src = SCRIPT.read_text(encoding="utf-8")
    assert 'add_unredirected_header("Authorization"' in src
    assert 'add_header("Authorization"' not in src


def test_output_never_carries_the_token_or_a_domain():
    token = "tok_" + "s3cr3t" * 4
    rows_in = [{"domain": "private-example.org", "username": "u123456789", "is_enabled": True}]
    orig = M.fetch_all
    M.fetch_all = lambda t, get_page=None: M.dedupe_and_sort([M.shape_row(i) for i in rows_in])
    try:
        with tempfile.TemporaryDirectory() as d:
            os.environ["HOSTINGER_API_TOKEN"] = token
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = M.main(["--output", os.path.join(d, "out.csv")])
            out = buf.getvalue()
            csv_text = pathlib.Path(d, "out.csv").read_text(encoding="utf-8")
    finally:
        M.fetch_all = orig
        os.environ.pop("HOSTINGER_API_TOKEN", None)
    assert rc == 0, out
    assert token not in out and "private-example.org" not in out and "u123456789" not in out, out
    assert "private-example.org" in csv_text and token not in csv_text, csv_text


def test_an_empty_token_fails_closed():
    os.environ.pop("HOSTINGER_API_TOKEN", None)
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = M.main(["--output", "unused.csv"])
    assert rc == 1 and "HOSTINGER_API_TOKEN is empty" in buf.getvalue(), buf.getvalue()


def test_private_fields_are_not_exported():
    row = M.shape_row({"domain": "a.org", "client_id": 5, "root_directory": "/home/u1/x"})
    assert "client_id" not in row and "root_directory" not in row, row


def test_workflow_has_no_dispatch_inputs_and_a_short_retention():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "inputs:" not in text.split("permissions:")[0], "602 must take no dispatch inputs"
    assert "environment: hostinger-prod-read" in text
    assert "retention-days: 1" in text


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
