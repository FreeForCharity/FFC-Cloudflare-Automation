"""Unit tests for 757 (Fleet Font Source Audit).

The workflow's scan step runs `node scripts/fleet-font-source-lib.js scan` on
each sparse-cloned repo, and its github-script step `require`s the same module
to classify the results and render the rolling issue, so exercising the module
directly tests the shipped logic. The scan step itself is driven end to end
against a fake `gh` and a fake `git`, because its two failure guards (an
unreadable org listing, a repo that cannot be cloned) are what keep an audit
that could not look from reporting a clean fleet.

Background (#1405): 62 site repos still imported next/font/google two months
after the templates moved to next/font/local, and nothing noticed because the
ffcadmin fleet audit reads live HTML, where a build-time fetch leaves no trace.
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_extract import child_env, forward_slashes, load_workflow, step_run
from wf_report import harden_report_streams

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
LIB = REPO_ROOT / "scripts" / "fleet-font-source-lib.js"
WF_FILE = "757-fleet-font-source-audit.yml"
SCAN_STEP = "Scan fleet sources"


def _node(expr_body: str, *argv: str) -> object:
    code = f"const l=require({json.dumps(str(LIB))});{expr_body}"
    proc = subprocess.run(
        ["node", "-e", code, *argv],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        env=child_env(),
    )
    if proc.returncode != 0:
        raise AssertionError(f"node failed: {proc.stderr}")
    return json.loads(proc.stdout)


def find(code: str) -> list:
    return _node(
        "process.stdout.write(JSON.stringify(l.findInSource(process.argv[1])));", code
    )


def analyze(entries: list) -> dict:
    return _node(
        "process.stdout.write(JSON.stringify(l.analyze(JSON.parse(process.argv[1]))));",
        json.dumps(entries),
    )


# --- findInSource -----------------------------------------------------------


def test_static_import_of_next_font_google_is_a_finding():
    got = find("import { Lato } from 'next/font/google'\n")
    assert got == [{"kind": "next/font/google", "line": 1}], got


def test_dynamic_import_require_and_subpath_are_findings():
    for code in (
        "const f = await import('next/font/google')",
        "const f = require(\"next/font/google\")",
        "import { Inter } from 'next/font/google/target.css'",
        "await import(/* webpackPrefetch: true */ 'next/font/google')",
    ):
        got = find(code)
        assert [f["kind"] for f in got] == ["next/font/google"], (code, got)


def test_comment_mentions_are_not_findings():
    # The self-hosted fonts.ts explains in a comment why the loader is banned.
    code = (
        "// next/font/google downloads from Google; do not import 'next/font/google'\n"
        "/*\n import { Lato } from 'next/font/google'\n*/\n"
        "import localFont from 'next/font/local'\n"
    )
    assert find(code) == [], find(code)


def test_comment_markers_inside_strings_do_not_hide_a_real_import():
    got = find("const s = '/*'; import('next/font/google')")
    assert [f["kind"] for f in got] == ["next/font/google"], got
    got = find("const u = '//cdn.example'; import('next/font/google')")
    assert [f["kind"] for f in got] == ["next/font/google"], got


def test_google_fonts_stylesheet_link_is_a_finding_with_its_line():
    code = (
        "<head>\n"
        '  <link href="https://fonts.googleapis.com/css2?family=Outfit&display=swap" rel="stylesheet" />\n'
        "</head>\n"
    )
    assert find(code) == [{"kind": "google-fonts-url", "line": 2}], find(code)


def test_css_import_of_google_fonts_is_a_finding():
    code = "@import url('https://fonts.googleapis.com/css2?family=Lato');\nbody{}\n"
    assert [f["kind"] for f in find(code)] == ["google-fonts-url"], find(code)


def test_bare_origins_in_csp_and_preconnect_are_not_findings():
    # Measured 2026-12-06: five fleet sites name these origins only in their
    # Content-Security-Policy meta tag, which loads nothing.
    code = (
        "content=\"style-src 'self' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com\"\n"
        '<link rel="preconnect" href="https://fonts.gstatic.com" />\n'
    )
    assert find(code) == [], find(code)


# --- scanTree + CLI -----------------------------------------------------------


def _scan(tree: dict[str, str]) -> dict:
    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        for rel, text in tree.items():
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8", newline="\n")
        proc = subprocess.run(
            ["node", str(LIB), "scan", str(root), "Org/repo"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
            env=child_env(),
        )
        assert proc.returncode == 0, proc.stderr
        return json.loads(proc.stdout)


def test_scan_reports_findings_with_repo_relative_paths():
    got = _scan(
        {
            "src/lib/fonts.ts": "import { Lato } from 'next/font/google'\n",
            "src/app/page.tsx": "export default function P() { return null }\n",
            "README.md": "import { Lato } from 'next/font/google'\n",  # not under src/
        }
    )
    assert got == {
        "repo": "Org/repo",
        "findings": [{"file": "src/lib/fonts.ts", "kind": "next/font/google", "line": 1}],
    }, got


def test_scan_skips_node_modules_and_build_output():
    got = _scan(
        {
            "src/node_modules/x/index.js": "require('next/font/google')\n",
            "src/.next/a.js": "require('next/font/google')\n",
            "src/lib/fonts.ts": "import localFont from 'next/font/local'\n",
        }
    )
    assert got == {"repo": "Org/repo", "findings": []}, got


def test_scan_without_src_is_not_a_site():
    got = _scan({"README.md": "hello\n"})
    assert got == {"repo": "Org/repo", "findings": [], "noSrc": True}, got


def test_scan_of_a_missing_directory_is_an_error_entry_not_a_crash():
    proc = subprocess.run(
        ["node", str(LIB), "scan", "/nonexistent/x", "Org/gone"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        env=child_env(),
    )
    assert proc.returncode == 0, proc.stderr
    got = json.loads(proc.stdout)
    # A checkout that is not there is unreadable, never "not a site".
    assert got["repo"] == "Org/gone", got
    assert "checkout not found" in got.get("error", ""), got
    assert "noSrc" not in got, got


# --- analyze / render / rolling issue ----------------------------------------


def test_analyze_buckets_and_flags():
    a = analyze(
        [
            {"repo": "O/b", "findings": [{"file": "src/x.ts", "kind": "next/font/google", "line": 1}]},
            {"repo": "O/a", "findings": []},
            {"repo": "O/c", "findings": [], "noSrc": True},
            {"repo": "O/d", "error": "clone failed: 404"},
        ]
    )
    assert [o["repo"] for o in a["offending"]] == ["O/b"], a
    assert a["clean"] == ["O/a"] and a["noSrc"] == ["O/c"], a
    assert [u["repo"] for u in a["unreadable"]] == ["O/d"], a
    assert a["hasFindings"] is True and a["complete"] is False, a


def test_unreadable_is_never_clean():
    a = analyze([{"repo": "O/a", "error": "boom"}, {"repo": "O/b"}])
    assert a["clean"] == [], a
    assert sorted(u["repo"] for u in a["unreadable"]) == ["O/a", "O/b"], a
    assert a["complete"] is False, a


def test_clean_fleet_is_complete_and_has_no_findings():
    a = analyze([{"repo": "O/a", "findings": []}, {"repo": "O/b", "findings": [], "noSrc": True}])
    assert a["hasFindings"] is False and a["complete"] is True, a


def test_render_has_marker_rows_and_unreadable_section():
    body = _node(
        "const a=l.analyze(JSON.parse(process.argv[1]));"
        "process.stdout.write(JSON.stringify(l.renderBody(a,'https://run','2026-12-06T00:00:00Z')));",
        json.dumps(
            [
                {
                    "repo": "O/b",
                    "findings": [
                        {"file": f"src/f{i}.ts", "kind": "next/font/google", "line": i} for i in range(6)
                    ],
                },
                {"repo": "O/d", "error": "clone | failed"},
            ]
        ),
    )
    assert body.startswith("<!-- fleet-font-source-audit -->"), body
    assert "| O/b | `src/f0.ts:0`" in body, body
    assert "…and 2 more" in body, body
    assert "Could not scan 1 repo(s)" in body and "clone \\| failed" in body, body
    assert "#1405" in body, body


def test_find_rolling_issue_skips_pull_requests():
    marker = "<!-- fleet-font-source-audit -->"
    got = _node(
        "process.stdout.write(JSON.stringify(l.findRollingIssue(JSON.parse(process.argv[1]))));",
        json.dumps(
            [
                {"number": 1, "body": marker, "pull_request": {"url": "x"}},
                {"number": 2, "body": "other"},
                {"number": 3, "body": f"x {marker} y"},
            ]
        ),
    )
    assert got["number"] == 3, got


# --- the scan step, end to end against fake gh + git --------------------------

FAKE_GH = """#!/usr/bin/env bash
if [ -n "${TEST_GH_LIST_FAIL:-}" ]; then echo "HTTP 403: forbidden" >&2; exit 1; fi
printf '%s\\n' $TEST_GH_REPOS
"""

# `git clone -q --depth 1 --filter=blob:none --sparse URL DIR` builds DIR from a
# fixture keyed on the repo name; `git -C DIR sparse-checkout set src` succeeds.
FAKE_GIT = """#!/usr/bin/env bash
if [ "$1" = "-C" ]; then exit 0; fi
url="${@: -2:1}"; dir="${@: -1}"
name=$(basename "$url" .git)
case "$name" in
  *broken*) echo "fatal: repository not found" >&2; exit 128 ;;
  *google*) mkdir -p "$dir/src/lib"; echo "import { Lato } from 'next/font/google'" > "$dir/src/lib/fonts.ts" ;;
  *local*)  mkdir -p "$dir/src/lib"; echo "import localFont from 'next/font/local'" > "$dir/src/lib/fonts.ts" ;;
  *)        mkdir -p "$dir" ;;
esac
"""


def _run_scan(repos: str, list_fail: bool = False):
    script = step_run(WF_FILE, "audit", SCAN_STEP)
    with tempfile.TemporaryDirectory() as td:
        td = pathlib.Path(td)
        bin_dir = td / "bin"
        bin_dir.mkdir()
        for name, body in (("gh", FAKE_GH), ("git", FAKE_GIT)):
            p = bin_dir / name
            p.write_text(body, encoding="utf-8", newline="\n")
            p.chmod(0o755)
        out = td / "gh_output"
        out.write_text("", encoding="utf-8")
        env = child_env(
            bin_dir,
            ORG="FreeForCharity",
            RUNNER_TEMP=forward_slashes(str(td)),
            GITHUB_OUTPUT=forward_slashes(str(out)),
            TEST_GH_REPOS=repos,
        )
        if list_fail:
            env["TEST_GH_LIST_FAIL"] = "1"
        proc = subprocess.run(
            ["bash", "-c", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=120,
            cwd=REPO_ROOT,
            env=env,
        )
        entries = []
        ef = td / "font-audit" / "entries.jsonl"
        if ef.exists():
            entries = [json.loads(l) for l in ef.read_text(encoding="utf-8").splitlines() if l.strip()]
        return proc, entries, out.read_text(encoding="utf-8")


def test_scan_step_classifies_each_fleet_repo_and_reports_clone_failures():
    proc, entries, output = _run_scan(
        "FFC-EX-google.org FFC-EX-local.org FFC-IN-plain FFC-EX-broken.org Other-repo"
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    by = {e["repo"]: e for e in entries}
    assert set(by) == {
        "FreeForCharity/FFC-EX-google.org",
        "FreeForCharity/FFC-EX-local.org",
        "FreeForCharity/FFC-IN-plain",
        "FreeForCharity/FFC-EX-broken.org",
    }, by  # Other-repo is not in the fleet
    assert by["FreeForCharity/FFC-EX-google.org"]["findings"][0]["kind"] == "next/font/google", by
    assert by["FreeForCharity/FFC-EX-local.org"]["findings"] == [], by
    assert by["FreeForCharity/FFC-IN-plain"].get("noSrc") is True, by
    assert "repository not found" in by["FreeForCharity/FFC-EX-broken.org"]["error"], by
    assert "::warning::FreeForCharity/FFC-EX-broken.org" in proc.stdout, proc.stdout
    assert "entries_file=" in output, output


def test_scan_step_fails_loudly_when_the_org_listing_fails():
    proc, entries, _ = _run_scan("FFC-EX-google.org", list_fail=True)
    assert proc.returncode != 0, proc.stdout
    assert "::error::Could not list FreeForCharity repos" in proc.stdout, proc.stdout
    assert "HTTP 403" in proc.stdout, proc.stdout
    assert entries == [], entries


def test_scan_step_refuses_an_empty_fleet():
    proc, entries, _ = _run_scan("Other-repo")
    assert proc.returncode != 0, proc.stdout
    assert "refusing to report a clean fleet" in proc.stdout, proc.stdout


# --- workflow shape ------------------------------------------------------------


def test_workflow_is_read_only_and_ungated():
    wf = load_workflow(WF_FILE)
    perms = wf["permissions"]
    assert perms == {"contents": "read", "issues": "write"}, perms
    for name, job in wf["jobs"].items():
        assert "environment" not in job, f"{name} must not use an environment gate"


def test_workflow_has_weekly_schedule_and_dispatch():
    wf = load_workflow(WF_FILE)
    on = wf.get(True, wf.get("on"))
    assert "workflow_dispatch" in on, on
    crons = [s["cron"] for s in on["schedule"]]
    assert crons == ["30 7 * * 1"], crons


def test_close_path_requires_a_complete_scan_and_uses_the_library_lookup():
    scripts = [
        s["with"]["script"]
        for j in load_workflow(WF_FILE)["jobs"].values()
        for s in (j.get("steps") or [])
        if str(s.get("uses", "")).startswith("actions/github-script")
    ]
    assert len(scripts) == 1, scripts
    script = scripts[0]
    assert "lib.findRollingIssue(" in script, script
    assert "includes(lib.MARKER)" not in script, script
    # The only `state: 'closed'` must sit behind `analysis.complete`.
    close_at = script.index("state: 'closed'")
    guard_at = script.index("if (!analysis.hasFindings && analysis.complete)")
    assert guard_at < close_at, script
    assert script.count("state: 'closed'") == 1, script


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
