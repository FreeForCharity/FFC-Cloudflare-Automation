"""Unit tests for scripts/clone-cleanup-lib.mjs (workflow 702 post-clone cleanup).

Regression anchor 2026-12-06 overnight QA of the Hostinger and soulcap copies: every
Cloudflare-obfuscated contact address in the copies pointed at a deleted
`cdn-cgi/l/email-protection.html`, and nochaos.org published 49 non-pages (inline-JS
strings, WordPress 404s, WP Defender lockouts, wp-login/wp-admin) as URLs and sitemap
entries. A real page must never be dropped and a failed decode must change nothing.
"""

from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_report import harden_report_streams

REPO = pathlib.Path(__file__).resolve().parents[2]
LIB = REPO / "scripts" / "clone-cleanup-lib.mjs"
NODE = shutil.which("node") or "node"


def _node(code: str, *args: str):
    r = subprocess.run(
        [NODE, "-e", code, LIB.as_uri(), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=dict(os.environ),
    )
    assert r.returncode == 0, f"node failed rc={r.returncode}: {r.stderr[:300]}"
    return json.loads(r.stdout)


def encode(addr: str, key: int = 0x42) -> str:
    return f"{key:02x}" + "".join(f"{ord(c) ^ key:02x}" for c in addr)


def decode(html: str):
    return _node(
        "import(process.argv[1]).then(m => console.log(JSON.stringify(m.decodeCloneEmails(process.argv[2]))))",
        html,
    )


def reason(rel: str, html: str = "<html><body class='page'>x</body></html>"):
    return _node(
        "import(process.argv[1]).then(m => console.log(JSON.stringify(m.cloneArtifactReason(process.argv[2], process.argv[3]))))",
        rel,
        html,
    )


def test_httrack_relative_protected_link_becomes_a_mailto():
    hexed = encode("adwebb@nochaos.org")
    got = decode(f'<a href="../cdn-cgi/l/email-protection.html#{hexed}">Email us</a>')
    assert got["decoded"] == 1
    assert 'href="mailto:adwebb@nochaos.org"' in got["html"], got


def test_absolute_and_deep_relative_forms_also_decode():
    hexed = encode("info@soulcap.org")
    for prefix in ("/", "https://soulcap.org/", "../../../../"):
        got = decode(f'<a href="{prefix}cdn-cgi/l/email-protection#{hexed}">x</a>')
        assert "mailto:info@soulcap.org" in got["html"], (prefix, got)


def test_placeholder_span_becomes_the_address_text():
    hexed = encode("run@canadatokeywestcoastalrun.org")
    got = decode(f'<p><span class="__cf_email__" data-cfemail="{hexed}">[email&#160;protected]</span></p>')
    assert got["html"] == "<p>run@canadatokeywestcoastalrun.org</p>", got


def test_unlinked_address_anchor_placeholder_becomes_a_mailto_link():
    hexed = encode("info@soulcap.org")
    got = decode(
        f'<a href="/cdn-cgi/l/email-protection" class="__cf_email__" data-cfemail="{hexed}">[email&#160;protected]</a>'
    )
    assert got["html"] == '<a href="mailto:info@soulcap.org">info@soulcap.org</a>', got


def test_a_file_name_with_a_space_is_not_treated_as_an_artifact():
    assert reason("reports/annual report.html") is None
    assert reason("o'brien/index.html") is None


def test_hashless_link_uses_its_visible_address():
    got = decode('<a href="../cdn-cgi/l/email-protection.html">adwebb@nochaos.org</a>')
    assert got["html"] == '<a href="mailto:adwebb@nochaos.org">adwebb@nochaos.org</a>', got


def test_a_bad_hex_or_non_address_text_changes_nothing():
    for html in (
        '<a href="../cdn-cgi/l/email-protection.html#zzzz">x</a>',
        '<a href="../cdn-cgi/l/email-protection.html#4242">x</a>',
        '<a href="../cdn-cgi/l/email-protection.html">Contact us</a>',
        '<span data-cfemail="2a2a2a2a">x</span>',
    ):
        got = decode(html)
        assert got == {"html": html, "decoded": 0}, got


def test_artifact_pages_are_recognised():
    assert reason("$1.html") == "name came from inline JS"
    assert reason("p,window.location.html") == "name came from inline JS"
    assert reason("`ToolbarItem` is a generic headless component/x/index.html") == "name came from inline JS"
    assert reason("wp-loginc2b6.html") == "WordPress login page"
    assert reason("wp-admin/index.html") == "WordPress admin page"
    assert "404" in reason("Bun/index.html", '<body class="error404 wp-theme-x">')
    defender = '<link href="/wp-content/plugins/wp-defender/assets/css/styles.css"><div class="wp-defender">'
    assert "Defender" in reason("e4806.html", defender)


def test_real_pages_and_media_are_kept():
    for rel in ("index.html", "about-us/index.html", "donate/index.html", "index82f2.html",
                "2023/10/15/a-post/index.html", "wp-content/uploads/x/index.html"):
        assert reason(rel) is None, rel
    # A real page that merely mentions error404 or wp-defender in text is kept.
    assert reason("blog/index.html", "<body class='blog'><p>error404 wp-defender</p>") is None


def test_apply_walks_public_and_reports():
    with tempfile.TemporaryDirectory() as d:
        pub = pathlib.Path(d)
        (pub / "Bun").mkdir()
        (pub / "Bun" / "index.html").write_text('<body class="error404">', encoding="utf-8")
        (pub / "contact").mkdir()
        hexed = encode("hi@example.org")
        (pub / "contact" / "index.html").write_text(
            f'<a href="../cdn-cgi/l/email-protection.html#{hexed}">mail</a>', encoding="utf-8"
        )
        (pub / "index.html").write_text("<body class='home'>home</body>", encoding="utf-8")
        got = _node(
            "import(process.argv[1]).then(m => console.log(JSON.stringify(m.applyCloneCleanup(process.argv[2]))))",
            str(pub),
        )
        assert [r["path"] for r in got["removed"]] == ["Bun/index.html"], got
        assert got["emailsDecoded"] == 1
        assert not (pub / "Bun").exists(), "an emptied artifact directory is removed"
        assert (pub / "index.html").exists()
        assert "mailto:hi@example.org" in (pub / "contact" / "index.html").read_text(encoding="utf-8")


def uniform(pages):
    return _node(
        "import(process.argv[1]).then(m => console.log(JSON.stringify(m.uniformPagesFinding(JSON.parse(process.argv[2])))))",
        json.dumps(pages),
    )


def test_a_coming_soon_site_is_flagged():
    # lifelessonslearned.us.org, 2026-12-06: 18 sitemap URLs, one screen.
    page = "<html><head><style>h1{color:red}</style><script>var x=1</script></head><body><h1>SOMETHING NEW IS COMING SOON!</h1></body></html>"
    got = uniform([{"path": f"p{i}/index.html", "html": page} for i in range(18)])
    assert got and got["identical"] == 18 and "COMING SOON" in got["sample"], got


def test_a_normal_site_and_a_tiny_site_are_not_flagged():
    shared = "<nav>Home About Donate</nav><footer>(c) charity</footer>"
    pages = [{"path": f"p{i}/index.html", "html": f"<body>{shared}<main>page {i} text</main></body>"} for i in range(10)]
    assert uniform(pages) is None
    same = [{"path": f"p{i}/index.html", "html": "<body>same</body>"} for i in range(4)]
    assert uniform(same) is None, "under five pages is too few to judge"


def test_the_coming_soon_plugin_variable_page_is_an_artifact():
    assert reason("ajaxWpUrl.html") == "name came from inline JS"
    assert reason("portfolio/mentoring/ajaxWpUrl.html") == "name came from inline JS"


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
