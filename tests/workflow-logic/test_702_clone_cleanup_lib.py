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


def relativize(text: str, html: bool, depth: int, domain: str = ""):
    code = (
        "import(process.argv[1]).then(m => { const a = process.argv.slice(2);"
        " console.log(JSON.stringify(m.relativizeLinks(a[0], {html: a[1] === '1',"
        " depth: Number(a[2]), domain: a[3]}))); })"
    )
    return _node(code, text, "1" if html else "0", str(depth), domain)["text"]


def test_root_absolute_links_become_relative_for_the_github_io_preview():
    # Hostinger copies 2026-12-13: "/privacy-policy/" and "/wp-content/..." 404 on
    # https://freeforcharity.github.io/FFC-EX-<domain>/.
    page = (
        '<a href="/privacy-policy/">p</a><a href="/">h</a>'
        '<img srcset="/wp-content/a.jpg 1x, https://www.x.org/wp-content/b.jpg 2x" src="//cdn.y/z.png">'
        '<a href="https://x.org/about/">a</a><a href="https://x.org.evil.com/">e</a>'
        '<div style="background:url(&quot;/i.jpg&quot;)"></div>'
    )
    got = relativize(page, True, 2, "x.org")
    assert 'href="../../privacy-policy/"' in got and 'href="../../"' in got, got
    assert 'srcset="../../wp-content/a.jpg 1x, ../../wp-content/b.jpg 2x"' in got, got
    assert 'src="//cdn.y/z.png"' in got, got
    assert 'href="../../about/"' in got and "https://x.org.evil.com/" in got, got
    assert "url(&quot;../../i.jpg&quot;)" in got, got
    assert relativize(page, True, 0).count('href="./privacy-policy/"') == 1


def test_font_css_urls_become_relative_and_visible_text_is_left_alone():
    css = "@font-face{src:url(/fonts.gstatic.com/l/font-ab.woff2) format('woff2')}"
    assert "url(../fonts.gstatic.com/l/font-ab.woff2)" in relativize(css, False, 1)
    prose = "<p>Visit https://x.org/donate today</p>"
    assert relativize(prose, True, 1, "x.org") == prose


def test_wordpress_only_link_tags_are_dropped():
    head = (
        '<link rel="alternate" type="application/rss+xml" href="https://x.org/feed/">'
        '<link rel="https://api.w.org/" href="/wp-json/">'
        '<link rel="EditURI" href="/xmlrpc.php?rsd">'
        '<link rel="stylesheet" href="/wp-content/a.css">'
    )
    got = relativize(head, True, 0, "x.org")
    assert "feed" not in got and "wp-json" not in got and "xmlrpc" not in got, got
    assert 'href="./wp-content/a.css"' in got, got


def test_a_comma_inside_a_srcset_url_is_kept():
    v = '<img srcset="https://res.cloudinary.com/d/w_300,c_fill/a.jpg 300w, /b.jpg 600w">'
    got = relativize(v, True, 1)
    assert 'srcset="https://res.cloudinary.com/d/w_300,c_fill/a.jpg 300w, ../b.jpg 600w"' in got, got
    own = '<img srcset="https://x.org/a.jpg?resize=300,200 1x">'
    assert 'srcset="../a.jpg?resize=300,200 1x"' in relativize(own, True, 1, "x.org")


def test_metadata_form_values_and_alt_text_keep_the_live_url():
    page = (
        '<meta property="og:url" content="https://x.org/about/">'
        '<meta property="og:image" content="/wp-content/a.jpg">'
        '<input value="https://x.org/donate"><img alt="https://x.org" src="/i.png">'
    )
    got = relativize(page, True, 1, "x.org")
    assert 'content="https://x.org/about/"' in got and 'content="/wp-content/a.jpg"' in got, got
    assert 'value="https://x.org/donate"' in got and 'alt="https://x.org"' in got, got
    assert 'src="../i.png"' in got, got


def test_a_page_with_a_base_href_is_left_alone_and_redirect_stubs_follow():
    based = '<base href="https://x.org/"><a href="/c/">c</a>'
    assert relativize(based, True, 1, "x.org") == based
    stub = '<META HTTP-EQUIV="Refresh" CONTENT="0; URL=/visitors/">'
    assert 'URL=../../visitors/"' in relativize(stub, True, 2), relativize(stub, True, 2)


def test_url_in_prose_is_text_but_style_attributes_and_blocks_are_css():
    page = '<p>Use url(/foo)</p><div style="background:url(/j.jpg)"></div><style>a{b:url(/k.png)}</style>'
    got = relativize(page, True, 1)
    assert "<p>Use url(/foo)</p>" in got and "url(../j.jpg)" in got and "url(../k.png)" in got, got


def test_a_feed_free_alternate_link_is_kept():
    hreflang = '<link rel="alternate" hreflang="es" href="/es/">'
    assert 'href="./es/"' in relativize(hreflang, True, 0)


def test_an_inline_script_loading_an_upload_by_root_path_is_made_relative():
    # lifelessonslearned.us.org 2026-12-14: the background video 404'd on github.io.
    page = (
        "<script>vidim('#bg',{src:[{src:'/wp-content/uploads/lllt1.mp4'}]});"
        'var o={"u":"\\/wp-includes\\/x.js","a":"/wp-admin/admin-ajax.php"};</script>'
        '<script type="application/ld+json">{"logo":"/wp-content/l.png"}</script>'
    )
    got = relativize(page, True, 1)
    assert "src:'../wp-content/uploads/lllt1.mp4'" in got, got
    assert '"u":"..\\/wp-includes\\/x.js"' in got, got
    assert '"/wp-admin/admin-ajax.php"' in got and '"logo":"/wp-content/l.png"' in got, got


def test_links_to_index_html_canonicals_and_http_embeds_are_tidied():
    # Hostinger side-by-side reviews 2026-12-14: links showed /blog/index.html,
    # canonical tags pointed at a relative path, http embeds were blocked.
    page = (
        '<a href="blog/index.html">b</a><a href="index.html">h</a>'
        '<a href="https://x.org/index.html">ext</a>'
        '<link rel="canonical" href="../about/index.html">'
        '<iframe src="http://player.vimeo.com/v/1"></iframe>'
    )
    got = relativize(page, True, 1)
    assert 'href="blog/"' in got and 'href="./"' in got, got
    assert 'href="https://x.org/index.html"' in got, got
    assert "canonical" not in got, got
    assert 'src="https://player.vimeo.com/v/1"' in got, got


def strip_wp(html: str):
    code = (
        "import(process.argv[1]).then(m => console.log(JSON.stringify("
        "m.stripDeadWordPressBits(process.argv[2]))))"
    )
    return _node(code, html)


def test_dead_comment_forms_and_theme_credits_are_removed():
    page = (
        '<div id="respond"><div><form action="/wp-comments-post.php">x</form></div></div>'
        '<div id="wpdcom"><div>wpdiscuz</div></div>'
        '<form id="commentform" action="https://x.org/c">y</form>'
        '<p>Copyright <a href="https://wordpress.org/">Proudly powered by WordPress</a></p>'
        '<form class="contact" action="/contact/">keep me</form><p>after</p>'
    )
    got = strip_wp(page)
    out = got["html"]
    assert "respond" not in out and "wpdcom" not in out and "commentform" not in out, out
    assert "Proudly powered" not in out and "Copyright" in out, out
    assert "keep me" in out and "<p>after</p>" in out, out
    assert got["removed"], got


def test_wordpress_bits_removal_leaves_real_content_and_stays_fast():
    import time
    # A "<div" inside the form's inline script must not unbalance the count.
    page = ('<div id="respond"><script>var t="<div class=x>";</script></div>'
            '<main><p>KEEP</p></main></div>')
    assert "KEEP" in strip_wp(page)["html"]
    credit = '<p>&copy; 2024 &middot; <a href="https://x.org/wp-login.php">Log in</a></p>'
    assert strip_wp(credit)["html"] == "<p>&copy; 2024</p>", strip_wp(credit)
    menu = '<a href="/members/">Members | Log in</a>'
    assert strip_wp(menu)["html"] == menu
    start = time.time()
    _node("import(process.argv[1]).then(m => console.log(JSON.stringify("
          "m.stripDeadWordPressBits('<p>' + ' '.repeat(300000) + 'x</p>').removed)))")
    assert time.time() - start < 5, "whitespace run made the Log in pattern slow"


def test_index_html_with_a_fragment_keeps_pointing_at_that_page():
    got = relativize('<a href="index.html#team">t</a><a href="#top">u</a>', True, 0)
    assert 'href="./#team"' in got and 'href="#top"' in got, got
    own = '<link rel="canonical" href="https://x.org/about/">'
    assert "canonical" in relativize(own, True, 1, "x.org")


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
