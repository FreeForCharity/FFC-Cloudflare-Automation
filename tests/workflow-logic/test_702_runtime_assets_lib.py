"""Unit tests for scripts/runtime-assets-lib.mjs (which runtime-asset misses fail a 702 clone).

Regression anchor 2026-12-06: the browncanyonranch.org and Coronado clones fetched every
first-party asset but failed `Mirror runtime-loaded assets` on two misses that no origin
can satisfy: Cloudflare's /cdn-cgi/rum beacon and httrack's renamed Google Fonts file
under /fonts.googleapis.com/. A real first-party miss must still fail the run.
"""

from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_report import harden_report_streams

REPO = pathlib.Path(__file__).resolve().parents[2]
LIB = REPO / "scripts" / "runtime-assets-lib.mjs"
NODE = shutil.which("node") or "node"


def classify(entries, domain="browncanyonranch.org"):
    code = (
        "import(process.argv[1]).then(m => {"
        " const xs = JSON.parse(process.argv[2]);"
        " console.log(JSON.stringify(xs.map(x => m.isNonFatalMiss(x, process.argv[3]))));"
        "})"
    )
    r = subprocess.run(
        [NODE, "-e", code, LIB.as_uri(), json.dumps(entries), domain],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=dict(os.environ),
    )
    assert r.returncode == 0, f"node failed rc={r.returncode}: {r.stderr[:300]}"
    return json.loads(r.stdout)


def test_the_two_misses_from_the_failed_runs_are_not_fatal():
    got = classify(
        ["/fonts.googleapis.com/cssded4.css (HTTP 403)", "/cdn-cgi/rum (HTTP 404)"]
    )
    assert got == [True, True], got


def test_an_asset_the_origin_itself_breaks_is_not_fatal():
    # canadatokeywestcoastalrun.org: smush-webp images the live site cannot serve
    got = classify(
        [
            "/wp-content/smush-webp/2015/10/a-300x169.jpg.webp (redirect loop on the origin)",
            "/wp-content/uploads/2015/11/b.jpg (HTTP 410)",
        ],
        "canadatokeywestcoastalrun.org",
    )
    assert got == [True, True], got


def test_a_first_party_miss_still_fails_the_clone():
    got = classify(
        [
            "/wp-content/uploads/2024/01/hero.jpg (HTTP 403)",
            "/wp-includes/js/jquery/jquery.min.js (fetch failed)",
            "/../etc/passwd (refused: escapes clone directory)",
        ]
    )
    assert got == [False, False, False], got


def test_a_root_file_with_a_dot_is_not_mistaken_for_an_external_host():
    assert classify(["/favicon.ico (HTTP 500)", "/robots.txt (HTTP 403)"]) == [False, False]


def test_the_sites_own_host_directory_is_not_treated_as_external():
    got = classify(["/www.browncanyonranch.org/wp-content/x.css (HTTP 403)"])
    assert got == [False], got


def test_a_404_is_never_fatal():
    assert classify(["/wp-content/uploads/gone.png (HTTP 404)"]) == [True]


def own_paths(text, domain="browncanyonranch.org"):
    code = (
        "import(process.argv[1]).then(m => console.log(JSON.stringify("
        "m.ownOriginAssetPaths(process.argv[2], process.argv[3]))))"
    )
    r = subprocess.run(
        [NODE, "-e", code, LIB.as_uri(), text, domain],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=dict(os.environ),
    )
    assert r.returncode == 0, f"node failed rc={r.returncode}: {r.stderr[:300]}"
    return sorted(json.loads(r.stdout))


def test_the_divi_font_left_in_unparsed_css_is_found():
    css = (
        "@font-face{src:url(http://browncanyonranch.org/wp-content/themes/Divi/core/admin/"
        "fonts/modules/base/modules.woff) format('woff'),"
        "url('https://www.browncanyonranch.org/wp-content/a.ttf?ver=4.2#iefix')}"
    )
    assert own_paths(css) == [
        "/wp-content/a.ttf",
        "/wp-content/themes/Divi/core/admin/fonts/modules/base/modules.woff",
    ], own_paths(css)


def test_protocol_relative_divi_font_face_is_found():
    # The live browncanyonranch.org home page, 2026-12-06: Divi's inline ETmodules
    # @font-face uses //<domain>/..., which the run after the static-pass fix still missed.
    css = (
        "@font-face{font-family:ETmodules;src:url(//browncanyonranch.org/wp-content/themes/"
        "Divi/core/admin/fonts/modules/base/modules.woff) format(\"woff\")}"
    )
    assert own_paths(css) == [
        "/wp-content/themes/Divi/core/admin/fonts/modules/base/modules.woff"
    ], own_paths(css)


def test_json_escaped_references_are_found_too():
    js = '{"src":"https:\\/\\/browncanyonranch.org\\/wp-content\\/uploads\\/x.png"}'
    assert own_paths(js) == ["/wp-content/uploads/x.png"], own_paths(js)


def test_page_links_and_other_hosts_are_not_assets():
    html = (
        '<a href="https://browncanyonranch.org/donate/">x</a>'
        '<img src="https://fonts.gstatic.com/a.woff">'
        '<img src="https://notbrowncanyonranch.org.evil/x.png">'
    )
    assert own_paths(html) == [], own_paths(html)


def test_wordpress_dynamic_endpoints_are_left_to_the_legacy_gate():
    got = classify(["/wp-admin/admin-ajax.php (HTTP 400)", "/wp-json/wp/v2/pages (HTTP 401)",
                    # e2inc.org 2026-12-06: the REST root without /wp-json/ (?rest_route=)
                    "/wp/v2/users/me (HTTP 403)"])
    assert got == [True, True, True], got


def decode_emails(html):
    code = (
        "import(process.argv[1]).then(m => process.stdout.write("
        "m.decodeCfEmails(process.argv[2])))"
    )
    r = subprocess.run(
        [NODE, "-e", code, LIB.as_uri(), html],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=dict(os.environ),
    )
    assert r.returncode == 0, f"node failed rc={r.returncode}: {r.stderr[:300]}"
    return r.stdout


def _cf(email, key=0x42):
    return f"{key:02x}" + "".join(f"{ord(c) ^ key:02x}" for c in email)


def test_cloudflare_obfuscated_emails_are_decoded_and_the_edge_script_dropped():
    # makeacalendarinvite.org, 2026-12-06: the gate failed on
    # /cdn-cgi/scripts/.../email-decode.min.js, which exists only at the old edge.
    h = _cf("info@example.org")
    html = (
        f'<a href="/cdn-cgi/l/email-protection#{h}">Mail us</a>'
        f'<a href="../cdn-cgi/l/email-protection" class="__cf_email__" data-cfemail="{h}">'
        "[email&#160;protected]</a>"
        f'<span class="__cf_email__" data-cfemail="{h}">[email&#160;protected]</span>'
        '<script data-cfasync="false" src="/cdn-cgi/scripts/5c5dd728/cloudflare-static/'
        'email-decode.min.js"></script>'
    )
    out = decode_emails(html)
    assert "email-decode" not in out and "cdn-cgi" not in out, out
    assert "protected" not in out and "data-cfemail" not in out, out
    assert out.count("mailto:info@example.org") == 2, out
    assert "<span>info@example.org</span>" in out, out


def test_a_page_without_obfuscation_is_returned_byte_for_byte():
    html = '<a href="mailto:a@b.org">a@b.org</a><script src="/x.js"></script>'
    assert decode_emails(html) == html


def lib_call(expr, *args):
    code = (
        "import(process.argv[1]).then(m => { const a = process.argv.slice(2);"
        f" console.log(JSON.stringify({expr})); }})"
    )
    r = subprocess.run(
        [NODE, "-e", code, LIB.as_uri(), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=dict(os.environ),
    )
    assert r.returncode == 0, f"node failed rc={r.returncode}: {r.stderr[:300]}"
    return json.loads(r.stdout)


def test_httrack_renamed_google_fonts_css_is_traced_to_its_real_url():
    # browncanyonranch.org, 2026-12-06: Google 403'd httrack, leaving cssded4.css missing.
    html = (
        "<link href='../fonts.googleapis.com/cssded4.css?family=Open+Sans:300,400"
        "&amp;subset=latin,latin-ext&amp;display=swap' rel='stylesheet'>"
    )
    refs = lib_call("m.googleFontRefs(a[0])", html)
    assert refs == [
        {
            "file": "fonts.googleapis.com/cssded4.css",
            "query": "family=Open+Sans:300,400&subset=latin,latin-ext&display=swap",
        }
    ], refs
    url = lib_call("m.googleFontSourceUrl(a[0], a[1])", refs[0]["file"], refs[0]["query"])
    assert url == (
        "https://fonts.googleapis.com/css?family=Open+Sans:300,400&subset=latin,latin-ext"
        "&display=swap"
    ), url


def test_a_v1_stylesheet_whose_hash_starts_with_2_is_not_sent_to_css2():
    # southamptonfriends.org run 47658592493: httrack named `css?family=...` as
    # css2df1.css (css + hash 2df1). Read as css2, Google answered 400 to the v1
    # query, the stylesheet was never self-hosted, and every page 404ed it.
    q = (
        "family=Aleo%3A400%2C400i%2C700%2C700i%7CMontserrat%3A400%2C400i%2C700%2C700i"
        "&display=swap&ver=1.1.1"
    )
    f = "fonts.googleapis.com/css2df1.css"
    assert lib_call("m.googleFontApi(a[0], a[1])", f, q) == "css"
    assert lib_call("m.googleFontSourceUrl(a[0], a[1])", f, q) == (
        "https://fonts.googleapis.com/css?" + q
    )
    # The other API stays as a fallback for a guess the query cannot settle.
    urls = lib_call("m.googleFontSourceUrls(a[0], a[1])", f, q)
    assert urls == [
        "https://fonts.googleapis.com/css?" + q,
        "https://fonts.googleapis.com/css2?" + q,
    ], urls


def test_a_css2_stylesheet_is_still_sent_to_css2():
    css2 = "fonts.googleapis.com/css2a1b2.css"
    assert lib_call("m.googleFontApi(a[0], a[1])", css2, "family=Inter:wght@400;700") == "css2"
    # No family syntax to read: the stem decides (css2 + 4-hex hash vs css + 4-hex).
    assert lib_call("m.googleFontApi(a[0], a[1])", css2, "display=swap") == "css2"
    assert lib_call("m.googleFontApi(a[0], a[1])", "fonts.googleapis.com/css2df1.css", "display=swap") == "css"


def test_the_font_fetch_falls_back_to_the_other_api_on_a_400():
    src = (REPO / "scripts" / "sync-runtime-assets.mjs").read_text(encoding="utf-8")
    assert "googleFontSourceUrls(file, query)" in src, "the fetch no longer tries both APIs"
    assert "res.status !== 400" in src, "a 400 from one API no longer moves on to the other"


def test_relative_wordpress_assets_in_a_page_are_found_for_the_static_pass():
    # canadatokeywestcoastalrun.org /635/, 2026-12-06: httrack left a relative src to
    # a .webp it never downloaded; nothing fetched it and the gate failed.
    html = (
        '<img src="../wp-content/smush-webp/2015/07/a-169x300.jpg.webp" '
        "srcset='../wp-content/uploads/b-300x169.jpg 300w, ../wp-content/uploads/b.jpg 1024w'>"
        '<a href="../other-page/">x</a><img src="https://cdn.example/x.png">'
        '<link href="../wp-includes/css/dashicons.min.css?ver=6" rel="stylesheet">'
        '<img src="data:image/gif;base64,R0lGOD"><a href="../../../../etc/passwd.js">'
        '<img src="../wp-content/uploads/c,d.png" srcset="../wp-content/uploads/e.png 1x,../wp-content/uploads/f.png 2x">'
    )
    got = sorted(lib_call("m.relativeAssetPaths(a[0], a[1])", html, "/635/"))
    assert got == [
        "/wp-content/smush-webp/2015/07/a-169x300.jpg.webp",
        "/wp-content/uploads/b-300x169.jpg",
        "/wp-content/uploads/b.jpg",
        "/wp-content/uploads/c,d.png",
        "/wp-content/uploads/e.png",
        "/wp-content/uploads/f.png",
        "/wp-includes/css/dashicons.min.css",
    ], got


def test_lazy_load_background_urls_are_found_for_the_static_pass():
    # letsdanceactivities.org, 2026-12-12: Smush lazy-load slider slides carry
    # data-bg-image="url('/wp-content/...')"; only the on-screen slide was fetched.
    html = (
        """<div class="slide lazyload" data-bg-image="url('/wp-content/uploads/2022/08/Book-1920x1080.png')"></div>"""
        '<div data-bg="../wp-content/uploads/2023/07/science-1750x1080.png"></div>'
        '<div data-bg-image="url(&quot;/wp-content/uploads/2023/07/money-1750x1080.png&quot;)"></div>'
        "<div style=\"background-image:url(&#039;../wp-content/uploads/a.jpg&#039;);color:red\"></div>"
        '<div style="color:red"></div><div data-bg-image="url(https://cdn.example/x.png)"></div>'
    )
    got = sorted(lib_call("m.relativeAssetPaths(a[0], a[1])", html, "/about/"))
    assert got == [
        "/wp-content/uploads/2022/08/Book-1920x1080.png",
        "/wp-content/uploads/2023/07/money-1750x1080.png",
        "/wp-content/uploads/2023/07/science-1750x1080.png",
        "/wp-content/uploads/a.jpg",
    ], got


def test_gstatic_font_urls_are_rewritten_to_self_hosted_paths():
    css = "@font-face{src:url(https://fonts.gstatic.com/s/opensans/v40/a.woff2) format('woff2')}"
    got = lib_call("m.localizeGstatic(a[0])", css)
    assert got["urls"] == ["https://fonts.gstatic.com/s/opensans/v40/a.woff2"], got
    assert "url(/fonts.gstatic.com/s/opensans/v40/a.woff2)" in got["css"], got
    assert "https://" not in got["css"], got


def test_a_gstatic_font_url_with_a_query_gets_an_uploadable_name():
    # e2inc PR 43 (2026-12-12): /l/font?kit=... was saved with '?' in its name
    # and upload-pages-artifact refused the build.
    css = (
        "@font-face{src:url(https://fonts.gstatic.com/l/font?kit=Uc&skey=c4&v=v20) format('woff2')}"
        "@font-face{src:url(https://fonts.gstatic.com/l/font?kit=Ot&v=v20) format('woff')}"
        "@font-face{src:url(https://fonts.gstatic.com/l/font?kit=Uc&skey=c4&v=v20) format('woff2')}"
    )
    got = lib_call("m.localizeGstatic(a[0])", css)
    assert len(got["urls"]) == 2, got
    for url, path in got["paths"].items():
        assert not any(c in path for c in '"?:<>|*'), path
        assert path.startswith("/fonts.gstatic.com/l/font-"), path
        assert f"url({path})" in got["css"], got
    assert got["paths"]["https://fonts.gstatic.com/l/font?kit=Uc&skey=c4&v=v20"].endswith(".woff2"), got
    assert got["paths"]["https://fonts.gstatic.com/l/font?kit=Ot&v=v20"].endswith(".woff"), got
    assert "?" not in got["css"] and "https://" not in got["css"], got


def test_divi_split_testing_gate_is_turned_off():
    # nj4israel.org PR 101 (2026-12-13): Divi waited for an admin-ajax POST
    # that never succeeds on Pages, so the phone menu stayed empty.
    page = 'var et_pb_custom = {"is_ab_testing_active":"1","is_cache_plugin_active":"yes"};'
    got = lib_call("m.disableDiviAbTestGate(a[0])", page)
    assert '"is_ab_testing_active":""' in got and '"1"' not in got, got
    assert '"is_cache_plugin_active":"yes"' in got, got
    off = 'var et_pb_custom = {"is_ab_testing_active":""};'
    assert lib_call("m.disableDiviAbTestGate(a[0])", off) == off


def test_httrack_redirect_stub_target_is_resolved_on_site_only():
    # browncanyonranch.org /beta/visitors/ is an httrack "Page has moved" stub.
    stub = '<META HTTP-EQUIV="Refresh" CONTENT="0; URL=../../visitors/index.html"><TITLE>Page has moved</TITLE>'
    got = lib_call("m.metaRefreshTarget(a[0], a[1], a[2])", stub, "/beta/visitors/", "browncanyonranch.org")
    assert got == "/visitors/index.html", got
    own = '<meta http-equiv="refresh" content="0; url=https://www.browncanyonranch.org/visitors/">'
    got = lib_call("m.metaRefreshTarget(a[0], a[1], a[2])", own, "/x/", "browncanyonranch.org")
    assert got == "/visitors/", got
    off = '<meta http-equiv="refresh" content="0; url=https://elsewhere.example/">'
    assert lib_call("m.metaRefreshTarget(a[0], a[1], a[2])", off, "/x/", "browncanyonranch.org") is None
    assert lib_call("m.metaRefreshTarget(a[0], a[1], a[2])", "<p>hi</p>", "/x/", "b.org") is None


def test_an_own_subdomain_or_script_path_miss_is_still_fatal():
    got = classify(
        [
            "/cdn.browncanyonranch.org/wp-content/x.css (HTTP 403)",
            "/index.php/wp-json/x (HTTP 403)",
        ]
    )
    assert got == [False, False], got


def test_an_email_link_with_child_markup_is_decoded():
    h = _cf("info@example.org")
    html = (
        f'<a href="/cdn-cgi/l/email-protection#{h}"><span class=\'__cf_email__\' '
        f"data-cfemail='{h}'>[email&#160;protected]</span></a>"
    )
    out = decode_emails(html)
    assert "cdn-cgi" not in out and "data-cfemail" not in out, out
    assert "mailto:info@example.org" in out, out


def test_an_httrack_localized_email_link_is_decoded():
    # 2026-12-06 overnight QA: httrack rewrites the link before the runtime sync
    # decodes it, so it arrives page-relative with a .html suffix and no leading
    # slash on a root page. Four 702 copies (makeacalendarinvite, browncanyonranch,
    # instituteofforgiveness, nj4israel) shipped every email link pointing at
    # cdn-cgi/l/email-protection.html, which does nothing on GitHub Pages.
    h = _cf("info@example.org")
    html = (
        f'<a href="cdn-cgi/l/email-protection.html#{h}">Email</a>'
        f'<a href="../../cdn-cgi/l/email-protection.html#{h}">Email</a>'
        '<a href="../cdn-cgi/l/email-protection.html">info@example.org</a>'
    )
    out = decode_emails(html)
    assert "email-protection" not in out, out
    assert out.count('href="mailto:info@example.org"') == 3, out


def test_a_page_mentioning_email_protection_in_prose_is_untouched():
    html = '<p>We use email-protection.html links</p><a href="/about/">About</a>'
    assert decode_emails(html) == html
    # Near misses in a real quoted href: not the cdn-cgi/l/ path, so left alone.
    for href in ("/mycdn-cgi/l/email-protection#abcd", "/blog/email-protection.html#abcd"):
        near = f'<a href="{href}">x</a>'
        assert decode_emails(near) == near, near


def test_a_malformed_percent_escape_in_a_refresh_target_is_ignored():
    bad = '<meta http-equiv="refresh" content="0; url=/a%E0%A4%A/">'
    assert lib_call("m.metaRefreshTarget(a[0], a[1], a[2])", bad, "/x/", "b.org") is None


def test_wpmu_dev_analytics_is_stripped_and_other_scripts_kept():
    html = (
        '<script src="https://analytics.wpmucdn.com/matomo.js"></script>'
        "<script>var _paq=[];u='https://analytics1.wpmudev.com/';</script>"
        '<script src="/wp-includes/js/jquery/jquery.min.js"></script>'
    )
    out = lib_call("m.stripHostAnalytics(a[0])", html)
    assert "wpmucdn" not in out and "wpmudev" not in out, out
    assert "jquery.min.js" in out, out


def test_divi_animations_are_revealed_once_and_only_where_present():
    page = '<html><head></head><body><div class="et_pb_text et_animated">x</div></body></html>'
    once = lib_call("m.revealDiviAnimations(a[0])", page)
    assert "ffc-divi-reveal" in once and once.index("ffc-divi-reveal") < once.index("</head>"), once
    assert lib_call("m.revealDiviAnimations(a[0])", once) == once
    plain = "<html><head></head><body>hi</body></html>"
    assert lib_call("m.revealDiviAnimations(a[0])", plain) == plain


FOOTER_LIB = REPO / "scripts" / "ffc-footer-lib.mjs"


def footer_call(expr, *args):
    code = (
        "import(process.argv[1]).then(m => { const a = JSON.parse(process.argv[2]);"
        f" process.stdout.write(JSON.stringify({expr})); }})"
    )
    r = subprocess.run(
        [NODE, "-e", code, FOOTER_LIB.as_uri(), json.dumps(list(args))],
        capture_output=True, text=True, encoding="utf-8", env=dict(os.environ),
    )
    assert r.returncode == 0, f"node failed rc={r.returncode}: {r.stderr[:300]}"
    return json.loads(r.stdout)


def test_ffc_footer_is_added_once_before_body_close_with_supported_by():
    page = "<html><body><main>hi</main></body></html>"
    out = footer_call("m.injectFfcFooter(a[0], a[1])", page, ["privacy-policy", "cookie-policy"])
    assert out.index('id="ffc-standard-footer"') < out.index("</body>"), out
    assert "Supported by" in out and "project of" not in out.lower(), out
    assert 'href="/privacy-policy/"' in out and 'href="/terms-of-service/"' not in out, out
    assert "cookie-consent=" in out, out
    again = footer_call("m.injectFfcFooter(a[0], a[1])", out, ["privacy-policy"])
    assert again == out


def test_ffc_footer_goes_before_the_last_body_close_not_one_inside_a_script():
    page = '<html><body><script>var t="<body></body>";</script><p>x</p></body></html>'
    out = footer_call("m.injectFfcFooter(a[0], a[1])", page, ["privacy-policy"])
    assert 'var t="<body></body>";</script>' in out, out
    assert out.index('id="ffc-standard-footer"') > out.index("<p>x</p>"), out


def test_ffc_footer_skips_redirect_stubs():
    stub = '<html><head><meta http-equiv="refresh" content="0; url=/x/"></head><body>x</body></html>'
    assert footer_call("m.injectFfcFooter(a[0], a[1])", stub, ["privacy-policy"]) == stub


def test_ffc_footer_has_no_fixed_brand_colours_and_matches_the_site_at_load():
    out = footer_call("m.ffcFooterHtml(a[0])", ["privacy-policy"])
    for fixed in ("#111", "#2EA3F2", "#0a58ca", "system-ui"):
        assert fixed not in out, fixed
    assert 'id="ffc-brand-match"' in out and "#colophon" in out, out[-600:]


def test_cookie_notice_links_only_a_policy_page_the_copy_has():
    no_cookie = footer_call("m.ffcFooterHtml(a[0])", ["privacy-policy"])
    assert 'href="/cookie-policy/"' not in no_cookie, no_cookie
    assert "See our <a href=\"/privacy-policy/\"" in no_cookie, no_cookie
    both = footer_call("m.ffcFooterHtml(a[0])", ["privacy-policy", "cookie-policy"])
    assert "See our <a href=\"/cookie-policy/\"" in both, both
    none = footer_call("m.ffcFooterHtml(a[0])", [])
    assert "See our" not in none and "__FFC_POLICY_LINK__" not in none, none


WRAP_LIB = REPO / "scripts" / "ffc-wrap-policy-pages.mjs"


def wrap_call(expr, *args):
    code = (
        "import(process.argv[1]).then(m => { const a = JSON.parse(process.argv[2]);"
        f" process.stdout.write(JSON.stringify({expr})); }})"
    )
    r = subprocess.run(
        [NODE, "-e", code, WRAP_LIB.as_uri(), json.dumps(list(args))],
        capture_output=True, text=True, encoding="utf-8", env=dict(os.environ),
    )
    assert r.returncode == 0, f"node failed rc={r.returncode}: {r.stderr[:300]}"
    return json.loads(r.stdout)


SHELL = (
    '<html><head><title>Home | Site</title><link rel="canonical" href="https://site.org/">'
    '<meta name="description" content="home"></head><body>'
    '<header id="masthead">Site nav</header><div id="main-nav">x</div>'
    '<main id="main"><div><main-ish>not a tag</main-ish><p>Home hero</p></div></main>'
    '<footer id="colophon">Site footer</footer>'
    '<footer id="ffc-standard-footer">Supported by Free For Charity</footer></body></html>'
)
TEMPLATE_POLICY = (
    '<html><head><title>Privacy Policy | Site</title></head><body>'
    '<header>TEMPLATE HEADER</header><div id="cookie-consent">TEMPLATE BANNER</div>'
    '<main class="bg-[#FBF6EC] pt-[140px]"><h1 class="text-[#3D1E4D]">Privacy Policy</h1>'
    '<p style="color:#2A1430">We respect your privacy.</p><script>self.__next_f=1</script></main>'
    '<footer>Website hosted by Free For Charity</footer></body></html>'
)


def test_policy_page_is_wrapped_in_the_sites_own_header_and_footer():
    out = wrap_call("m.wrapPolicyPage(a[0], a[1], 'privacy-policy')", SHELL, TEMPLATE_POLICY)
    assert "Site nav" in out and "Site footer" in out and out.count("ffc-standard-footer") == 1, out
    assert "TEMPLATE HEADER" not in out and "TEMPLATE BANNER" not in out, out
    assert "Website hosted by" not in out and "Home hero" not in out, out
    assert "<h1>Privacy Policy</h1>" in out and "<p>We respect your privacy.</p>" in out, out
    assert "#3D1E4D" not in out and "__next_f" not in out, out
    assert "<title>Privacy Policy | Site</title>" in out, out
    assert 'href="https://site.org/"' not in out and 'href="/privacy-policy/"' in out, out
    assert 'content="home"' not in out, out


def test_divi_style_page_without_main_uses_main_content():
    shell = ('<html><body><header id="main-header">Nav</header><div id="et-main-area">'
             '<div id="main-content"><div class="et_pb_section">Hero</div></div>'
             '<footer id="main-footer">Foot</footer></div></body></html>')
    out = wrap_call("m.wrapPolicyPage(a[0], a[1], 'terms-of-service')", shell, TEMPLATE_POLICY)
    assert "Hero" not in out and "Nav" in out and "Foot" in out and "Privacy Policy" in out, out


def test_wrap_refuses_rather_than_guessing_when_no_region_exists():
    assert wrap_call("m.wrapPolicyPage(a[0], a[1], 'x')", "<html><body>plain</body></html>", TEMPLATE_POLICY) is None


def test_wrapped_page_lifts_the_shells_relative_urls_one_level():
    shell = ('<html><head><link rel="stylesheet" href="wp-content/a.css">'
             '<meta property="og:url" content="https://site.org/"></head><body>'
             '<a href="about/index.html">About</a><a href="#top">Top</a>'
             '<img src="wp-content/logo.gif" srcset="wp-content/l1.gif 1x, wp-content/l2.gif 2x">'
             '<div style="background:url(\'wp-content/bg.jpg\')"></div>'
             '<a href="/root/">R</a><a href="https://x.org/">X</a><a href="mailto:a@b.org">M</a>'
             '<main><p>home</p></main><footer><a href="donate/index.html">D</a></footer></body></html>')
    out = wrap_call("m.wrapPolicyPage(a[0], a[1], 'privacy-policy')", shell, TEMPLATE_POLICY)
    for want in ('href="../wp-content/a.css"', 'href="../about/index.html"', 'href="#top"',
                 'src="../wp-content/logo.gif"', '../wp-content/l1.gif 1x', ' ../wp-content/l2.gif 2x',
                 "url('../wp-content/bg.jpg')", 'href="/root/"', 'href="https://x.org/"',
                 'href="mailto:a@b.org"', 'href="../donate/index.html"'):
        assert want in out, (want, out)
    assert "og:url" not in out, out


def test_a_data_id_attribute_is_not_taken_for_the_content_region():
    shell = '<html><body><div data-id="content"><p>x</p></div></body></html>'
    assert wrap_call("m.contentRegion(a[0])", shell) is None


def test_inline_script_url_calls_are_not_rewritten_but_css_urls_are():
    shell = ('<html><head><title>Home</title><meta name="twitter:title" content="h">'
             '<script>var u = new URL(location.href); c.toDataURL(x)</script>'
             '<style>.a{background:url(wp-content/a.png)}</style></head><body>'
             '<div style="background-image:url(&quot;wp-content/x.jpg&quot;)"></div>'
             '<main><p>home</p></main></body></html>')
    policy = TEMPLATE_POLICY.replace('<title>', "<title>$' $& ", 1) if '<title>' in TEMPLATE_POLICY else TEMPLATE_POLICY
    out = wrap_call("m.wrapPolicyPage(a[0], a[1], 'privacy-policy')", shell, policy)
    assert 'new URL(location.href)' in out and 'toDataURL(x)' in out, out
    assert 'url(../wp-content/a.png)' in out, out
    assert 'url(&quot;../wp-content/x.jpg&quot;)' in out, out
    assert 'twitter:title' not in out, out
    assert out.count('<title>') == 1 and '</html>' not in out.split('</title>')[0], out


def test_a_policy_page_the_clone_already_had_is_not_rewrapped():
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        root = pathlib.Path(d)
        (root / "index.html").write_text(SHELL, encoding="utf-8")
        (root / "privacy-policy").mkdir()
        (root / "terms-of-service").mkdir()
        wp = '<html><body><main><h1>WP privacy</h1></main></body></html>'
        nxt = TEMPLATE_POLICY.replace('</head>', '<script src="/_next/static/chunks/a.js" async></script></head>', 1)
        (root / "privacy-policy" / "index.html").write_text(wp, encoding="utf-8")
        (root / "terms-of-service" / "index.html").write_text(nxt, encoding="utf-8")
        done = wrap_call("m.wrapPolicyPages(a[0])", str(root))
        assert done == ["terms-of-service"], done
        assert (root / "privacy-policy" / "index.html").read_text(encoding="utf-8") == wp


def test_a_route_html_export_is_wrapped_without_lifting():
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        root = pathlib.Path(d)
        shell = SHELL.replace('</head>', '<link rel="stylesheet" href="wp-content/a.css"></head>', 1)
        (root / "index.html").write_text(shell, encoding="utf-8")
        nxt = TEMPLATE_POLICY.replace('</head>', '<script src="/_next/static/chunks/a.js" async></script></head>', 1)
        (root / "privacy-policy.html").write_text(nxt, encoding="utf-8")
        done = wrap_call("m.wrapPolicyPages(a[0])", str(root))
        out = (root / "privacy-policy.html").read_text(encoding="utf-8")
        assert done == ["privacy-policy"], done
        assert 'id="ffc-policy-content"' in out and 'href="wp-content/a.css"' in out, out
        # served at /privacy-policy (no folder), so the canonical has no trailing slash
        assert '<link rel="canonical" href="/privacy-policy">' in out, out


def test_css_urls_with_query_ampersands_are_still_lifted():
    out = wrap_call("m.liftRelativeUrls(a[0], 1)",
                    '<div style="background:url(wp-content/a.png?a=1&amp;b=2)"></div>')
    assert 'url(../wp-content/a.png?a=1&amp;b=2)' in out, out


def test_an_elementor_shell_without_main_uses_the_wp_page_block():
    shell = ('<html><head></head><body><header id="masthead">H</header>'
             '<div data-elementor-type="wp-page" data-elementor-id="2" class="elementor">HOME</div>'
             '<footer>F</footer></body></html>')
    region = wrap_call("m.contentRegion(a[0])", shell)
    assert shell[region[0]:region[1]] == "HOME", region


def test_a_policy_page_with_article_and_no_main_still_yields_its_body():
    page = '<html><body><div><article class="x"><h1 class="big">Privacy</h1><p>Text</p></article></div></body></html>'
    out = wrap_call("m.policyBody(a[0])", page)
    assert out == "<h1>Privacy</h1><p>Text</p>", out


def test_an_older_template_policy_page_with_neither_main_nor_article_yields_its_body():
    # canadatokeywestcoastalrun.org 2026-12-14: five policy pages kept the FFC look.
    page = ('<html><body><header>FFC</header><div class="pt-[140px] pb-[54px]">'
            '<div class="py-[27px]"><h1 class="t">Cookie Policy</h1><p>Text</p></div></div>'
            '<footer>FFC footer</footer></body></html>')
    out = wrap_call("m.policyBody(a[0])", page)
    assert out == "<div><h1>Cookie Policy</h1><p>Text</p></div>", out


def test_a_coming_soon_home_page_still_wraps_policy_pages_in_the_sites_look():
    # lifelessonslearned.us.org 2026-12-14: the CMP coming-soon shell has no
    # content region, so policy pages kept the template look and a 2nd banner.
    shell = ('<html><head><link rel="stylesheet" href="wp-content/cmp.css"></head>'
             '<body class="cmp"><div id="background-wrapper"><h1>COMING SOON</h1></div>'
             '<footer id="ffc-standard-footer">Supported by Free For Charity</footer>'
             '<div id="ffc-cookie-notice"></div></body></html>')
    out = wrap_call("m.wrapPolicyPage(a[0], a[1], 'privacy-policy')", shell, TEMPLATE_POLICY)
    assert out and "COMING SOON" not in out and "<h1>Privacy Policy</h1>" in out, out
    assert 'href="../wp-content/cmp.css"' in out and out.count("ffc-cookie-notice") == 1, out
    assert "TEMPLATE BANNER" not in out and '<body class="cmp">' in out, out
    # A real page whose content region is not recognised keeps its menu: no wrap.
    menu = shell.replace('<div id="background-wrapper">', '<nav>MENU</nav><div>')
    assert wrap_call("m.wrapPolicyPage(a[0], a[1], 'privacy-policy')", menu, TEMPLATE_POLICY) is None


def test_cloudflare_web_analytics_beacon_is_stripped():
    page = ('<p>x</p><script defer src="https://static.cloudflareinsights.com/beacon.min.js/v8"'
            " data-cf-beacon='{\"token\":\"t\"}'></script><script>keep()</script>")
    out = lib_call("m.stripHostAnalytics(a[0])", page)
    assert "cloudflareinsights" not in out and "keep()" in out, out


def test_the_cookie_accept_button_cannot_be_restyled_white_on_white():
    html = footer_call("m.ffcFooterHtml(a[0])", ["privacy-policy"])
    accept = html[html.index('data-ffc-consent="accept"'):][:400]
    assert "background:#333!important" in accept and "color:#fff!important" in accept, accept
    assert '"important"' in html and "<140" in html, "brand colour applied without a contrast check"


def test_tracking_cookies_set_before_consent_are_stripped():
    # facinggiantsnc.org 2026-12-14: a Hummingbird bundle of sourcebuster and
    # WooCommerce order attribution set sbjs_* cookies before the notice.
    assert lib_call("m.isTrackingOnlyBundle(a[0])",
                    "/**handles:sourcebuster-js,wc-order-attribution**/\nvar x") is True
    assert lib_call("m.isTrackingOnlyBundle(a[0])",
                    "/**handles:jquery-core,wc-order-attribution**/") is False
    assert lib_call("m.isTrackingOnlyBundle(a[0])", "var handles = 1") is False
    page = ('<script src="../wp-content/uploads/hummingbird-assets/abc.js?ver=1"></script>'
            '<script id="wc-order-attribution-js-extra">var wc_order_attribution = {};</script>'
            '<script src="/wp-content/plugins/woocommerce/assets/js/sourcebuster/sourcebuster.min.js">'
            '</script><script src="keep.js"></script><script>keep()</script>'
            '<script>var wc_order_attribution = {}; initSlider();</script>')
    out = lib_call("m.stripConsentlessTracking(a[0], s => s.includes('abc.js'))", page)
    assert out == ('<script src="keep.js"></script><script>keep()</script>'
                   '<script>var wc_order_attribution = {}; initSlider();</script>'), out
    assert lib_call("m.stripConsentlessTracking(a[0])", page).count("abc.js") == 1


def test_a_transparent_site_footer_takes_its_colour_from_a_full_width_child():
    # nochaos 2026-12-14: the theme footer was transparent and its black came
    # from an inner full-width row, so the FFC strip came out white under black.
    html = footer_call("m.ffcFooterHtml(a[0])", ["privacy-policy"])
    assert "function down(el)" in html and "?down(src):null" in html, html[-1500:]


def test_a_wrapped_policy_page_does_not_keep_the_home_pages_body_and_menu_state():
    # canadatokeywestcoastalrun.org 2026-12-14: Altitude Pro made the header
    # transparent on "home" pages, so the title and menu vanished on policy pages.
    shell = SHELL.replace("<body>", '<body class="home blog front-page custom-bg">').replace(
        '<div id="main-nav">x</div>',
        '<ul><li class="menu-item current-menu-item current_page_item">Home</li></ul>')
    out = wrap_call("m.wrapPolicyPage(a[0], a[1], 'privacy-policy')", shell, TEMPLATE_POLICY)
    assert '<body class="page custom-bg">' in out, out[:400]
    assert '<li class="menu-item">Home</li>' in out, out


def test_the_404_page_gets_the_sites_shell_and_a_base_for_any_depth():
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        out = pathlib.Path(d)
        (out / "index.html").write_text(SHELL.replace(
            "Site nav", '<a href="#content">Skip</a><a href="about/">About</a>'),
                                        encoding="utf-8")
        ffc = ('<html><head><title>404</title></head><body><header>FFC</header>'
               '<p>EIN 46-2471893</p><script src="/_next/static/a.js"></script></body></html>')
        (out / "404.html").write_text(ffc, encoding="utf-8")
        code = ("import(process.argv[1]).then(m => process.stdout.write(JSON.stringify("
                "m.wrapNotFoundPages(process.argv[2], '/FFC-EX-x.org'))))")
        r = subprocess.run([NODE, "-e", code, WRAP_LIB.as_uri(), d], capture_output=True,
                           text=True, encoding="utf-8", env=dict(os.environ))
        assert r.returncode == 0, r.stderr[:300]
        assert len(json.loads(r.stdout)) == 1, r.stdout
        page = (out / "404.html").read_text(encoding="utf-8")
        assert "<base" not in page and 'content="noindex"' in page, page[:300]
        assert "46-2471893" not in page and "Page not found" in page, page
        assert '<a href="/FFC-EX-x.org/about/">About</a>' in page, page
        assert '<a href="#content">Skip</a>' in page and 'href="/FFC-EX-x.org/">Go to' in page
        assert "Supported by Free For Charity" in page


def test_a_policy_page_lifts_the_importmap_paths_of_the_home_page():
    # Krystal copies 2026-12-14: the block theme's importmap kept "./wp-content/",
    # so on /privacy-policy/ the phone menu's module 404'd and the menu was empty.
    html = ('<script type="importmap">{"imports":{"a":"./wp-content/p/i.js",'
            '"b":"wp-includes\\/js/y.js"}}</script>'
            '<script type="application/ld+json">{"u":"./wp-content/l.png"}</script>')
    out = wrap_call("m.liftRelativeUrls(a[0], 1)", html)
    assert '"a":"../wp-content/p/i.js"' in out and '"b":"..\\/wp-includes\\/js/y.js"' in out, out
    assert '"u":"./wp-content/l.png"' in out, out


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
