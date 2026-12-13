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


def call(expr, *args):
    """Evaluate `expr` with the lib as `m` and the JSON-decoded args as `a`."""
    code = (
        "import(process.argv[1]).then(m => { const a = JSON.parse(process.argv[2]);"
        f" process.stdout.write(JSON.stringify({expr})); }})"
    )
    r = subprocess.run(
        [NODE, "-e", code, LIB.as_uri(), json.dumps(list(args))],
        capture_output=True, text=True, encoding="utf-8", env=dict(os.environ),
    )
    assert r.returncode == 0, f"node failed rc={r.returncode}: {r.stderr[:300]}"
    return json.loads(r.stdout)


# veterans.onlineimpacts.org, 2026-12-13: httrack's redirect stubs and WordPress plumbing.
STUB = (
    "<HTML>\n<!-- Created by HTTrack Website Copier/3.49-2 [XR&CO'2014] -->\n"
    '<HEAD><META HTTP-EQUIV="Content-Type" CONTENT="text/html;charset=UTF-8">'
    '<META HTTP-EQUIV="Refresh" CONTENT="0; URL=volunteer/index.html">'
    "<TITLE>Page has moved</TITLE></HEAD><BODY>Click here...</BODY></HTML>"
)


def test_an_httrack_redirect_stub_is_recognised_and_a_real_page_is_not():
    assert call("m.isHttrackRedirectStub(a[0])", STUB) is True
    real = "<html><head><title>Page has moved</title></head><body>our office moved</body></html>"
    assert call("m.isHttrackRedirectStub(a[0])", real) is False
    assert call("m.isHttrackRedirectStub(a[0])", STUB + "x" * 5000) is False, "a big page is never a stub"


def test_unreferenced_stubs_and_wp_content_404s_are_removed_and_the_rest_kept():
    with tempfile.TemporaryDirectory() as d:
        pub = pathlib.Path(d)
        (pub / "index0345.html").write_text(STUB, encoding="utf-8")
        (pub / "index9f1c.html").write_text(STUB, encoding="utf-8")
        img = pub / "wp-content" / "plugins" / "events-manager" / "includes" / "img"
        img.mkdir(parents=True)
        (img / "globe.html").write_text('<body class="error404 wp-theme-divi">', encoding="utf-8")
        (img / "globe.png").write_bytes(b"\x89PNG")
        up = pub / "wp-content" / "uploads"
        up.mkdir(parents=True)
        (up / "embed.html").write_text("<body class='page'>kept</body>", encoding="utf-8")
        (pub / "index.html").write_text(
            "<head><link rel='shortlink' href='index0345.html?p=22'></head>"
            "<body><a href='index9f1c.html'>old</a></body>",
            encoding="utf-8",
        )
        got = call("m.applyCloneCleanup(a[0])", str(pub))
        paths = sorted(r["path"] for r in got["removed"])
        # The shortlink is stripped first, so index0345 is unreferenced; index9f1c is
        # still a real link target and must survive.
        assert paths == ["index0345.html", "wp-content/plugins/events-manager/includes/img/globe.html"], got
        assert (pub / "index9f1c.html").exists()
        assert (img / "globe.png").exists() and (up / "embed.html").exists()
        assert "shortlink" not in (pub / "index.html").read_text(encoding="utf-8")
        assert got["plumbingStripped"] == 1, got


def test_wordpress_plumbing_is_stripped_and_rendering_markup_kept():
    page = (
        "<!-- Mirrored from veterans.onlineimpacts.org/ by HTTrack Website Copier/3.x -->\n"
        '<head><link rel="EditURI" type="application/rsd+xml" href="xmlrpc0db0.php?rsd">'
        "<link rel='https://api.w.org/' href='wp-json/index.html'>"
        '<link rel="alternate" type="application/rss+xml" href="https://x.org/feed/">'
        '<link rel="alternate" type="application/json+oembed" href="wp-json/oembed/1.0/embedx.json">'
        '<link rel="alternate" hreflang="es" href="https://x.org/es/">'
        "<link rel='preconnect' href='https://hb.wpmucdn.com'>"
        '<meta name="generator" content="WordPress 6.6">'
        '<link rel="stylesheet" href="wp-content/themes/Divi/style.css">'
        "<script>window._wpemojiSettings = {};</script>"
        "<script src='wp-includes/js/jquery/jquery.min.js'></script>"
        "<script>jQuery(function() { jQuery.ajax({ url: 'https://x.org/wp-admin/admin-ajax.php', "
        "type: 'POST', data: { action: 'forminator_get_nonce' } }); });</script>"
        "<script>jQuery(function(){ jQuery('.menu').show(); });</script></head>"
    )
    got = call("m.stripWordPressPlumbing(a[0])", page)
    out = got["html"]
    for gone in ("EditURI", "api.w.org", "/feed/", "oembed", "preconnect", "generator",
                 "_wpemojiSettings", "admin-ajax", "Mirrored from"):
        assert gone not in out, (gone, out)
    for kept in ('hreflang="es"', "Divi/style.css", "jquery.min.js", "jQuery('.menu').show()"):
        assert kept in out, (kept, out)
    again = call("m.stripWordPressPlumbing(a[0])", out)
    assert again["html"] == out and again["removed"] == []


FORMINATOR = (
    '<form id="forminator-module-7" class="forminator-custom-form" method="post" action="">'
    '<label for="name-1">Full Name</label><input type="text" name="name-1" id="name-1">'
    '<label for="email-1">Email</label><input type="email" name="email-1" id="email-1">'
    '<textarea name="textarea-1" aria-label="Message"></textarea>'
    '<button type="submit">Send</button></form>'
)


def test_only_message_forms_to_the_site_are_counted():
    assert call("m.siteMessageFormCount(a[0], a[1])", FORMINATOR, "x.org") == 1
    search = '<form role="search" class="et_pb_searchform" method="get" action="https://x.org/"><input name="s"></form>'
    paypal = (
        '<form action="https://www.paypal.com/donate" method="post"><input name="email">'
        "<textarea name=msg></textarea></form>"
    )
    login = '<form method="post"><input name="log"><input type="password" name="pwd"></form>'
    for other in (search, paypal, login):
        assert call("m.siteMessageFormCount(a[0], a[1])", other, "x.org") == 0, other


def test_the_charity_address_is_the_one_on_the_most_pages():
    pages = [
        {"html": '<a href="mailto:Info@Charity.org">a</a><a href="mailto:info@charity.org">b</a>'},
        {"html": '<a href="mailto:info@charity.org">a</a><a href="mailto:bob@charity.org">b</a>'},
        {"html": '<a href="mailto:bob@charity.org">b</a><a href="mailto:noreply@charity.org">n</a>'},
        {"html": '<a href="mailto:noreply@charity.org">n</a><a href="mailto:x@example.com">e</a>'},
    ]
    assert call("m.charityEmailFromPages(a[0])", pages) == "info@charity.org"
    assert call("m.charityEmailFromPages(a[0])", [{"html": "<p>none</p>"}]) is None


def test_the_mailto_script_is_injected_once_with_the_address_written_in():
    page = f"<html><body>{FORMINATOR}</body></html>"
    out = call("m.injectFormMailto(a[0], a[1], a[2])", page, "info@charity.org", "charity.org")
    assert out.count('id="ffc-form-mailto"') == 1, out
    assert out.index('id="ffc-form-mailto"') > out.index("</form>") and out.endswith("</body></html>")
    assert 'var TO="info@charity.org"' in out, "the address is hardcoded, not read from the page"
    assert "data-email" not in out and "data-mailto" not in out
    assert call("m.injectFormMailto(a[0], a[1], a[2])", out, "info@charity.org", "charity.org") == out
    # A page with no message form is left byte-for-byte.
    plain = "<html><body><p>hi</p></body></html>"
    assert call("m.injectFormMailto(a[0], a[1], a[2])", plain, "info@charity.org", "") == plain
    # The generated script must parse.
    script = call("m.formMailtoScript(a[0])", 'a"</script>@x.org')
    body = script[script.index(">") + 1 : script.rindex("</script>")]
    assert "</script>" not in body
    assert call("(new Function(a[0]), true)", body) is True


def test_apply_form_mailto_uses_the_published_address_or_changes_nothing():
    with tempfile.TemporaryDirectory() as d:
        pub = pathlib.Path(d)
        (pub / "volunteer").mkdir()
        form_page = pub / "volunteer" / "index.html"
        form_page.write_text(f"<body>{FORMINATOR}</body>", encoding="utf-8")
        got = call("m.applyFormMailto(a[0], {domain: 'charity.org'})", str(pub))
        assert got["email"] is None and got["pagesWithForms"] == 1 and got["pagesWired"] == 0, got
        assert "ffc-form-mailto" not in form_page.read_text(encoding="utf-8")
        (pub / "index.html").write_text('<body><a href="mailto:help@charity.org">mail</a></body>', encoding="utf-8")
        got = call("m.applyFormMailto(a[0], {domain: 'charity.org'})", str(pub))
        assert got["email"] == "help@charity.org" and got["pagesWired"] == 1, got
        assert 'var TO="help@charity.org"' in form_page.read_text(encoding="utf-8")
        assert "ffc-form-mailto" not in (pub / "index.html").read_text(encoding="utf-8")


def test_root_relative_urls_become_page_relative():
    page = (
        '<img src="/_ffc-assets/a.jpg" srcset="/_ffc-assets/a-300.jpg 300w, /_ffc-assets/a-600.jpg 600w">'
        '<a href="/privacy-policy/">p</a><a href="//cdn.x.org/y.js">c</a><a href="https://x.org/">x</a>'
        '<a href="#top">t</a><a href="mailto:a@b.org">m</a>'
        "<div style=\"background-image:url('/wp-content/uploads/bg.jpg')\"></div>"
        '<div style="background:url(&quot;/_ffc-assets/b.png&quot;)"></div>'
        '<link href="../../fonts.googleapis.com/css2031c.css" rel="stylesheet">'
    )
    out = call("m.relativizeRootUrls(a[0], a[1])", page, 1)
    assert 'src="../_ffc-assets/a.jpg"' in out, out
    assert 'srcset="../_ffc-assets/a-300.jpg 300w, ../_ffc-assets/a-600.jpg 600w"' in out, out
    assert 'href="../privacy-policy/"' in out
    for kept in ('href="//cdn.x.org/y.js"', 'href="https://x.org/"', 'href="#top"', 'href="mailto:a@b.org"'):
        assert kept in out, kept
    assert "url('../wp-content/uploads/bg.jpg')" in out and "url(&quot;../_ffc-assets/b.png" in out, out
    assert 'href="../fonts.googleapis.com/css2031c.css"' in out, "a climb above the root is capped"
    root = call("m.relativizeRootUrls(a[0], a[1])", '<a href="/donate/">d</a><img src="../x.png">', 0)
    assert root == '<a href="./donate/">d</a><img src="./x.png">', root
    based = '<base href="/"><a href="/donate/">d</a>'
    assert call("m.relativizeRootUrls(a[0], a[1])", based, 2) == based
    css = call("m.relativizeCssRootUrls(a[0], a[1])", "a{background:url(/img/x.png)}@import '/b.css';", 2)
    assert css == "a{background:url(../../img/x.png)}@import '../../b.css';", css


def test_relativize_public_walks_html_and_css_and_skips_verification_files():
    with tempfile.TemporaryDirectory() as d:
        pub = pathlib.Path(d)
        (pub / "about").mkdir()
        (pub / "about" / "index.html").write_text('<img src="/a.png">', encoding="utf-8")
        (pub / "css").mkdir()
        (pub / "css" / "s.css").write_text("b{background:url(/a.png)}", encoding="utf-8")
        (pub / "google0123abcd.html").write_text('google-site-verification: <a href="/x">', encoding="utf-8")
        (pub / "index.html").write_text("<p>no urls</p>", encoding="utf-8")
        assert call("m.relativizePublic(a[0])", str(pub)) == 2
        assert (pub / "about" / "index.html").read_text(encoding="utf-8") == '<img src="../a.png">'
        assert (pub / "css" / "s.css").read_text(encoding="utf-8") == "b{background:url(../a.png)}"
        assert 'href="/x"' in (pub / "google0123abcd.html").read_text(encoding="utf-8")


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
