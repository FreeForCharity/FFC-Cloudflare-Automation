"""Tests for scripts/clone-blocked-pages.mjs (a 702 clone fails when any page is a lockout screen).

Regression anchor 2026-12-06: WPMU Defender let the 702 runner fetch the home page of
instituteofforgiveness.org and then locked it out, so 94 of about 105 saved pages were the
"You have been blocked" screen. browncanyonranch.org saved 7 of the same screen as
`indexXXXX.html` stubs, and armstrongacesbaseball.org saved 3 WordPress critical-error pages.
The earlier check looked only at the home page, so all three copies passed.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_report import harden_report_streams

REPO = pathlib.Path(__file__).resolve().parents[2]
LIB = REPO / "scripts" / "clone-blocked-pages.mjs"
CLONE = REPO / "scripts" / "clone-site-static.mjs"
NODE = shutil.which("node") or "node"

DEFENDER = (
    "<html><head><title>Friends Of The Brown Canyon Ranch</title></head><body>"
    "<h1>Access Denied</h1><p>You have been blocked from accessing this website.</p>"
    "<button>Unlock Me</button></body></html>"
)
CRITICAL = (
    "<html><head><title>WordPress &rsaquo; Error</title></head><body>"
    "<p>There has been a critical error on this website.</p></body></html>"
)
REAL = (
    "<html><head><title>Home | Coronado</title><script>var f={\"error\":"
    "\"Something went wrong when verifying the payment\"};</script></head>"
    "<body><h1>Welcome</h1><p>Our forest heritage.</p></body></html>"
)


def reasons(pages):
    code = (
        "import(process.argv[1]).then(m => {"
        " const xs = JSON.parse(process.argv[2]);"
        " console.log(JSON.stringify(xs.map(x => m.blockedPageReason(x))));"
        "})"
    )
    r = subprocess.run(
        [NODE, "-e", code, LIB.as_uri(), json.dumps(pages)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=dict(os.environ),
    )
    assert r.returncode == 0, f"node failed rc={r.returncode}: {r.stderr[:300]}"
    return json.loads(r.stdout)


def test_lockout_and_error_pages_are_named_and_real_pages_pass():
    got = reasons([DEFENDER, CRITICAL, REAL, "<title>Just a moment...</title>"])
    assert got == ["WPMU Defender lockout", "WordPress critical error", None, "bot challenge"], got


def test_the_self_test_passes_and_says_so():
    r = subprocess.run(
        [NODE, str(LIB), "--self-test"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=dict(os.environ),
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "FAIL" not in r.stdout and " passed" in r.stdout, r.stdout


def test_clone_checks_every_captured_page_and_exits():
    src = CLONE.read_text(encoding="utf-8")
    imp = re.search(r"import \{([^}]*)\} from './clone-blocked-pages\.mjs';", src)
    assert imp and {"blockedPageReason", "findBlockedPages"} <= {n.strip() for n in imp.group(1).split(",")}, imp
    assert "return blockedPageReason(html) !== null;" in src, "home-page gate must share the signatures"
    assert "const homeBlocked = blockedPageReason(" in src, "the home-page error names the reason"
    at = src.index("const blockedPages = findBlockedPages(htmlFiles);")
    block = src[at : at + 1200]
    assert "process.exit(1)" in block, "a blocked page must fail the clone"
    assert src.index("walk(out);") < at, "the check must run after every page is collected"


def test_content_pages_that_look_like_a_screen_are_not_flagged():
    long_quote = (
        "<head><title>Fixing WP | Blog</title></head><body><p>If you see \"There has been a"
        " critical error on this website\", check plugins.</p><p>"
        + "Lorem ipsum dolor sit amet. " * 120
        + "</p></body>"
    )
    got = reasons(
        [
            "<head><title>Just a Moment of Silence | Post 64</title></head><body>Hi</body>",
            "<head><title>Attention Required: Volunteers Needed | Food Bank</title></head>",
            "<head></head><body><svg><title>Just a moment</title></svg></body>",
            long_quote,
        ]
    )
    assert got == [None, None, None, None], got


def test_find_blocked_pages_on_a_real_tree_names_only_the_screens():
    with tempfile.TemporaryDirectory() as d:
        root = pathlib.Path(d)
        (root / "shop").mkdir()
        (root / "index.html").write_text(REAL, encoding="utf-8")
        (root / "index3350.html").write_text(DEFENDER, encoding="utf-8")
        (root / "shop" / "index.html").write_text(CRITICAL, encoding="utf-8")
        files = [str(p) for p in sorted(root.rglob("*.html"))]
        code = (
            "import(process.argv[1]).then(m => {"
            " const hits = m.findBlockedPages(JSON.parse(process.argv[2]));"
            " console.log(JSON.stringify(hits.map(h => [h.file, h.reason])));"
            "})"
        )
        r = subprocess.run(
            [NODE, "-e", code, LIB.as_uri(), json.dumps(files)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=dict(os.environ),
        )
        assert r.returncode == 0, r.stderr[:300]
        got = {pathlib.Path(f).relative_to(root).as_posix(): why for f, why in json.loads(r.stdout)}
        assert got == {"index3350.html": "WPMU Defender lockout", "shop/index.html": "WordPress critical error"}, got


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
