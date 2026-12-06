"""Regression anchors for every way workflow 702 failed on 2026-12-06.

That night 702 ran 97 times for about 25 sites, 29 runs failed and 2 hit the
30-minute timeout. The full catalogue (cause, run ids, fix, coverage) is
docs/702-failure-catalogue.md. This module holds one test per cause that is
fixed in code, each pinned to the run it came from, so that a later refactor
which quietly drops the fix fails here, by name, before it fails a gated run.

Three kinds of anchor:

* **Fixture tests** call the exported function that carries the fix with the
  input shape that failed.
* **Self-test anchors** assert that a script's own `--self-test` still runs a
  named case and still passes, for fixes whose function is not exported. A
  case that is deleted or renamed fails here.
* **Former pending anchors** cover fixes from PR #1916. They printed `SKIP`
  until #1916 merged (2026-12-06 08:06Z); now a missing fix is a FAIL.

The causes with no code fix yet (Gutenverse lazy CSS, the timeout input, the
GraphQL fallback, plain-HTML targets) are covered by the preflight script's
tests and the workflow tests, or listed as open in the catalogue.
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
SCRIPTS = REPO / "scripts"
NODE = shutil.which("node") or "node"


class Pending(AssertionError):
    """The #1916 fix this anchor covers is missing. Since #1916 merged this is a
    failure (an AssertionError), not a SKIP: a revert must turn the suite red."""


def node_eval(module: str, expr: str, *args) -> object:
    """Evaluate `expr` with `m` = the module and `a` = the JSON-decoded args."""
    code = (
        "import(process.env.FFC_MODULE_URL).then(async m => {"
        " const a = JSON.parse(process.env.FFC_ARGS);"
        f" const r = await ({expr});"
        " console.log(JSON.stringify(r === undefined ? null : r));"
        "})"
    )
    r = subprocess.run(
        # Module and arguments travel in the environment, not argv: the CLI
        # scripts run their main() when process.argv[1] names them.
        [NODE, "-e", code],
        capture_output=True, text=True, encoding="utf-8", timeout=120,
        env={**os.environ, "FFC_MODULE_URL": (SCRIPTS / module).as_uri(), "FFC_ARGS": json.dumps(list(args))},
    )
    assert r.returncode == 0, f"node failed rc={r.returncode}: {r.stderr[:400]}"
    return json.loads(r.stdout.strip().splitlines()[-1])


def exports(module: str) -> list[str]:
    return node_eval(module, "Object.keys(m)")  # type: ignore[return-value]


def require_export(module: str, name: str) -> None:
    if name not in exports(module):
        raise Pending(f"{module} does not export {name} (it landed in PR #1916; was it reverted?)")


_SELF_TEST_CACHE: dict[str, subprocess.CompletedProcess] = {}


def self_test(script: str) -> subprocess.CompletedProcess:
    if script not in _SELF_TEST_CACHE:
        _SELF_TEST_CACHE[script] = subprocess.run(
            [NODE, str(SCRIPTS / script), "--self-test"],
            capture_output=True, text=True, encoding="utf-8", env=dict(os.environ), timeout=300,
        )
    return _SELF_TEST_CACHE[script]


def assert_self_test_case(script: str, label: str) -> None:
    proc = self_test(script)
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, f"{script} --self-test failed rc={proc.returncode}: {out[-800:]}"
    assert label in out, f"{script} --self-test no longer runs the case {label!r}"


# ---------------------------------------------------------------- self-tests


def test_clone_site_static_self_test_passes():
    # Not in 722's "Script self-tests" list, so until this module it ran nowhere
    # in CI: a broken case would first show up inside a gated 702 run.
    proc = self_test("clone-site-static.mjs")
    assert proc.returncode == 0, (proc.stdout + proc.stderr)[-800:]
    assert "passed" in proc.stdout, proc.stdout[-400:]


def test_rsc_prefetch_of_a_static_clone_route_is_not_a_missing_asset():
    # browncanyonranch.org 47600769544 / 47612054028, nj4israel.org 47613500831:
    # every exported page failed the gate on `<route>/__next._tree.txt?_rsc=`,
    # which Next's router requests for in-view links and a static page never has.
    assert_self_test_case("verify-no-legacy.mjs", "an RSC prefetch of a static clone route is excused")
    # ...and the excuse is narrow: a route with no local page still fails.
    assert_self_test_case("verify-no-legacy.mjs", "an RSC prefetch of a route with no local page is not")


def test_a_repo_without_site_config_still_builds():
    # armstrongacesbaseball.org 47599540415, falloutshelterecovillage.org 47599545672:
    # `Module not found: ./src/lib/site.config` from src/app/sitemap.ts.
    assert_self_test_case("integrate-clone-into-nextjs.mjs", "a repo with no site.config gets one naming the cloned domain")


def test_template_tests_for_moved_routes_are_parked():
    # makeacalendarinvite.org 47599538710 / 47600766362 / 47604918844: TS2307
    # "Cannot find module '../../src/app/<policy>/page'" from template tests.
    assert_self_test_case(
        "integrate-clone-into-nextjs.mjs",
        "tests importing a moved route are parked with a .disabled suffix, not deleted",
    )
    # 47604918844 was the relative --repo path variant of the same bug.
    assert_self_test_case("integrate-clone-into-nextjs.mjs", "orphaned tests are parked when --repo is a relative path")


# ---------------------------------------------------------------- fixtures


def test_runtime_sync_misses_no_origin_can_serve_are_not_fatal():
    # The exact `unavailable` lists that failed "Mirror runtime-loaded assets":
    # browncanyonranch.org 47599542276, coronado... 47599543979 / 47600771197.
    unavailable = [
        "/fonts.googleapis.com/cssded4.css (HTTP 403)",
        "/cdn-cgi/rum (HTTP 404)",
        "/fonts.googleapis.com/cssded4.css (HTTP 404)",
        "/fonts.googleapis.com/css5bd2.css (HTTP 404)",
        "/wp-admin/admin-ajax.php (HTTP 400)",
    ]
    got = node_eval(
        "runtime-assets-lib.mjs", "a[0].map(x => m.isNonFatalMiss(x, a[1]))",
        unavailable, "coronadonationalforestheritagesociety.org",
    )
    assert got == [True] * len(unavailable), got
    # The guard must still bite on a real first-party miss.
    assert node_eval(
        "runtime-assets-lib.mjs", "m.isNonFatalMiss(a[0], a[1])",
        "/wp-content/uploads/2024/08/18-3.png (HTTP 403)", "armstrongacesbaseball.org",
    ) is False


def test_divi_font_named_only_in_css_is_found_for_localizing():
    # coronado... 47602878634 / armstrongacesbaseball.org 47600767996: the gate
    # saw the clone still loading Divi's modules.woff/.ttf from the live host.
    css = (
        "@font-face{font-family:ETmodules;"
        "src:url(//coronadonationalforestheritagesociety.org/wp-content/themes/Divi/core/admin/fonts/modules/all/modules.woff) format('woff'),"
        "url(https://coronadonationalforestheritagesociety.org/wp-content/themes/Divi/core/admin/fonts/modules/all/modules.ttf) format('truetype')}"
    )
    got = node_eval("runtime-assets-lib.mjs", "m.ownOriginAssetPaths(a[0], a[1])", css,
                    "coronadonationalforestheritagesociety.org")
    assert "/wp-content/themes/Divi/core/admin/fonts/modules/all/modules.woff" in got, got
    assert "/wp-content/themes/Divi/core/admin/fonts/modules/all/modules.ttf" in got, got


def test_cloudflare_email_obfuscation_is_decoded():
    # makeacalendarinvite.org 47606945937 / browncanyonranch.org 47602876501:
    # /cdn-cgi/scripts/.../email-decode.min.js is edge-only, so every page using
    # Cloudflare email protection failed the gate.
    email = "info@example.org"
    key = 0x2A
    enc = f"{key:02x}" + "".join(f"{ord(c) ^ key:02x}" for c in email)
    html = (
        f'<a href="/cdn-cgi/l/email-protection#{enc}">[email&#160;protected]</a>'
        '<script src="/cdn-cgi/scripts/5c5dd728/cloudflare-static/email-decode.min.js"></script>'
    )
    out = node_eval("runtime-assets-lib.mjs", "m.decodeCfEmails(a[0])", html)
    text = out if isinstance(out, str) else json.dumps(out)
    assert "mailto:info@example.org" in text, text
    assert "email-decode.min.js" not in text, text


def test_anchor_only_menus_are_seeded_from_the_sitemap():
    # Menus that link only #anchors left most pages unreachable to httrack, so
    # the clone shipped a home page and little else. The fix seeds the crawl
    # with every page the site's own sitemap lists. clone-site-static.mjs runs
    # its CLI at import (no main guard), so its exports are only reachable
    # through its own --self-test.
    assert_self_test_case(
        "clone-site-static.mjs", "sitemap: child sitemaps and same-site pages are split; other hosts dropped"
    )


def test_a_redesign_header_and_footer_are_removed_from_the_layout():
    # browncanyonranch.org 47612054028 (footer linked /visitor-info/) and
    # soulcap.org 47613524760 (404 page linked /news-events/, /community/,
    # /resources/, /contact/): the redesign's own chrome linked routes the
    # integration had just removed. Self-test anchor for the same reason as
    # above: integrate-clone-into-nextjs.mjs runs its CLI at import.
    assert_self_test_case("integrate-clone-into-nextjs.mjs", "a redesign Header/Footer is removed from the root layout")


def test_a_host_bot_challenge_page_is_not_accepted_as_the_site():
    # cvrs-us.org 47616153940 "succeeded" with an Imunify360 "One moment,
    # please..." page as its whole copy: a challenge page is self-contained.
    label = "a host challenge page is recognised; a normal page is not"
    proc = self_test("clone-site-static.mjs")
    if label not in proc.stdout + proc.stderr:
        raise Pending("clone-site-static.mjs has no challenge-page check (it landed in PR #1916; was it reverted?)")
    assert_self_test_case("clone-site-static.mjs", label)


def test_wpmu_dev_analytics_are_stripped_from_copies():
    # nj4israel.org: analytics.wpmucdn.com beacons left in the copy.
    require_export("runtime-assets-lib.mjs", "stripHostAnalytics")
    html = '<head><script src="https://analytics.wpmucdn.com/v1/beacon.js" async></script><title>x</title></head>'
    out = node_eval("runtime-assets-lib.mjs", "m.stripHostAnalytics(a[0])", html)
    text = out if isinstance(out, str) else json.dumps(out)
    assert "wpmucdn" not in text, text
    assert "<title>x</title>" in text, text


def test_divi_entrance_animations_are_revealed():
    # nj4israel.org: `.et_animated` content stays at opacity 0 without Divi's JS.
    require_export("runtime-assets-lib.mjs", "revealDiviAnimations")
    html = '<html><head></head><body><div class="et_pb_module et_animated">Our history</div></body></html>'
    out = node_eval("runtime-assets-lib.mjs", "m.revealDiviAnimations(a[0])", html)
    text = out if isinstance(out, str) else json.dumps(out)
    assert "Our history" in text, text
    assert text != json.dumps(html) and text != html, "revealDiviAnimations left the page unchanged"


def test_an_aborted_request_for_a_present_video_is_not_missing():
    # lifelessonslearned.us.org 47617061470: Chromium aborts its first range
    # request for lllt1.mp4, which IS in the export.
    proc = self_test("verify-no-legacy.mjs")
    if "an aborted request for a present video is excused" not in proc.stdout + proc.stderr:
        raise Pending("verify-no-legacy.mjs has no video-abort case (it landed in PR #1916; was it reverted?)")
    assert_self_test_case("verify-no-legacy.mjs", "an aborted request for a present video is excused")


def test_every_cloned_page_gets_the_ffc_footer_and_cookie_notice():
    # Footer/cookie step was added late on 2026-12-06, so earlier copies lack it.
    lib = SCRIPTS / "ffc-footer-lib.mjs"
    if not lib.exists():
        raise Pending("scripts/ffc-footer-lib.mjs does not exist (it landed in PR #1916; was it reverted?)")
    names = exports("ffc-footer-lib.mjs")
    assert "injectFfcFooter" in names and "FFC_FOOTER_MARKER" in names, names
    marker = node_eval("ffc-footer-lib.mjs", "m.FFC_FOOTER_MARKER")
    html = "<html><body><main>Charity</main></body></html>"
    once = node_eval("ffc-footer-lib.mjs", "m.injectFfcFooter(a[0], [])", html)
    text = once if isinstance(once, str) else json.dumps(once)
    assert marker in text and "Charity" in text, text
    twice = node_eval("ffc-footer-lib.mjs", "m.injectFfcFooter(a[0], [])", text)
    assert (twice if isinstance(twice, str) else json.dumps(twice)).count(marker) == text.count(marker), "footer injected twice"


def test_template_e2e_specs_that_open_the_home_page_are_parked():
    # emc-professional #16, harmony #18, exceptionalriders #18: all four E2E
    # shards red because template specs open '/' and expect the React home page.
    assert_self_test_case("integrate-clone-into-nextjs.mjs", "a spec that opens '/' is parked; one that opens only a policy page stays")


def test_a_hacked_site_can_be_copied_by_listed_pages_only():
    # tribute-aviation.com: 8 real pages among 631 spam posts at root-level
    # slugs; sitemap seeding pulled all 639 and run 47626161540 timed out.
    for label in (
        "--only: links to copied pages stay, links to uncopied pages are unlinked",
        "--only: httrack filters admit the listed pages and WordPress assets only",
        "--only: paths are normalized and a wildcard or foreign URL is refused",
    ):
        assert_self_test_case("clone-site-static.mjs", label)


def test_a_stalled_asset_gives_up_after_30_seconds_and_the_log_says_where():
    # soulcap.org hit httrack's 600 s budget twice (~12 s a page) with no
    # record of which links stalled.
    src = (SCRIPTS / "clone-site-static.mjs").read_text(encoding="utf-8")
    assert "'-T30'," in src and "'-R1'," in src, "per-link timeout/retry missing from the httrack args"
    assert "hts-log.txt" in src and "by host:" in src, "timeout diagnostics missing"


def test_off_host_uploads_are_carried_with_the_copy():
    # Krystal copies (teamwrangell #8, lighthouseycs #9, muckfichigan #9) load
    # images from *.oidev.org / *.oitemplates.org, which die with the reseller.
    assert_self_test_case(
        "clone-site-static.mjs",
        "off-host uploads: another host's /wp-content/ and pasted-image hosts are carried; own host and others are not",
    )



def test_a_template_site_config_is_renamed_for_the_cloned_site():
    # emc #16, exceptionalriders #18, harmony #18 and five Krystal copies: 720
    # repos kept the template's FFC identity, so policy pages named FFC as the
    # charity and the drift check failed on CNAME vs siteConfig.url.
    assert_self_test_case(
        "integrate-clone-into-nextjs.mjs",
        "a template site.config gets the cloned site's name and domain, and loses FFC's EIN, phone, email and addresses",
    )
    assert_self_test_case("integrate-clone-into-nextjs.mjs", "a site.config the charity already edited is left alone")
    assert_self_test_case("integrate-clone-into-nextjs.mjs", "the template's FFC board is removed from the team list")
    assert_self_test_case("integrate-clone-into-nextjs.mjs", "security.txt is rebuilt for the domain, without the template path or FFC contact")



def test_a_page_forwarding_to_a_page_dead_on_the_live_site_too_is_not_a_verify_failure():
    # e2inc.org run 47665878374: /index.php/contact-us/ forwards to /contact-us/,
    # which 404s on the live site as well; verify failed it as a navigation error.
    assert_self_test_case(
        "verify-no-legacy.mjs",
        "a forwarding target the copy lacks is excused only when the source 404s it too",
    )


def test_a_copy_gets_no_cname_before_cutover():
    # nu4children.org PR 48: 702 wrote public/CNAME while site.config url and
    # security.txt named the github.io project path, so the drift check and the
    # security.txt test failed, and the build dropped the preview's base path.
    assert_self_test_case(
        "integrate-clone-into-nextjs.mjs",
        "a repo with no CNAME gets none before cutover, not --domain and not the clone's",
    )
    assert_self_test_case(
        "integrate-clone-into-nextjs.mjs",
        "without a CNAME the config and security.txt name the github.io project path the drift check reads",
    )
    assert_self_test_case(
        "integrate-clone-into-nextjs.mjs",
        "a charity's own config whose url disagrees with the kept CNAME gets only url and security.txt aligned",
    )


def test_a_retired_config_passes_the_copy_metadata_test():
    # educationandempowerment.org named "Who We Are"; edu, lifelessons and
    # my-missions had descriptions under the template's 50-character minimum;
    # emc repeated its name in tagline, mission and description.
    assert_self_test_case(
        "integrate-clone-into-nextjs.mjs",
        'a front page called "Who We Are" never names the charity; the part the domain spells wins',
    )
    assert_self_test_case(
        "integrate-clone-into-nextjs.mjs",
        "a description over 50 characters comes from the first real paragraph, else names the site",
    )
    assert_self_test_case(
        "integrate-clone-into-nextjs.mjs",
        "the tagline is the description's short first sentence, else the name",
    )


def test_a_file_named_from_a_script_built_url_does_not_fail_the_lockout_check():
    # lighthouseycs.org run 47639686741: 60 good pages, failed on one httrack
    # junk file, give/p,window.location.html, holding a GiveWP error body.
    assert_self_test_case("clone-blocked-pages.mjs", "a file httrack named from a script-built URL is not judged")


def test_a_page_that_hops_to_another_page_of_the_copy_is_not_a_verify_failure():
    # e2inc.org 47639902794: /index.php/our-stories/ forwards itself to
    # /our-stories/ on load, so Playwright reported "Execution context was
    # destroyed" and the self-contained gate failed 37/38. The destination is
    # its own checked page, so a same-origin hop to a page the copy holds passes.
    assert_self_test_case("verify-no-legacy.mjs", "a hop to a different local page is a local hop")
    # ...and the excuse stays narrow: a reload, an off-site hop, the home page
    # and a hop to a page the copy lacks all keep failing.
    assert_self_test_case(
        "verify-no-legacy.mjs", "a reload of the same page (slash or query aside) is not a local hop"
    )
    assert_self_test_case("verify-no-legacy.mjs", "an off-site hop is not a local hop")
    assert_self_test_case(
        "verify-no-legacy.mjs", "a reload spelled as index.html is not a local hop"
    )
    assert_self_test_case(
        "verify-no-legacy.mjs", "a sub-page that bounces to the home page still fails"
    )
    assert_self_test_case("verify-no-legacy.mjs", "a hop to a non-page file is not a local hop")
    assert_self_test_case("verify-no-legacy.mjs", "a home page that hops locally still fails")
    assert_self_test_case(
        "verify-no-legacy.mjs", "a local hop to a page the copy does not hold is not excused"
    )


def test_a_page_that_only_forwards_gets_its_target_fetched():
    # e2inc.org 47654213294: WordPress on PATHINFO permalinks served
    # /index.php/our-stories/ and /index.php/contact-us/ as on-load forwards to
    # /our-stories/ and /contact-us/; httrack captured only the forwarding pages
    # and the self-contained gate refused the copy 35/37. The clone step now
    # reads each page's same-site forward target and fetches the missing ones.
    assert_self_test_case(
        "clone-site-static.mjs",
        "forward targets: meta refresh and a JS location hop to the same site are found",
    )
    assert_self_test_case(
        "clone-site-static.mjs",
        "forward targets: another host and a hop back to the same page are ignored",
    )
    assert_self_test_case(
        "clone-site-static.mjs", "a captured file maps back to the page path it was served at"
    )
    # ...and it stays narrow: only real navigation counts, nothing is decoded
    # twice, and admin/feed paths, dot segments and --exclude prefixes are refused.
    assert_self_test_case(
        "clone-site-static.mjs",
        "forward targets: data attributes, property writes and var declarations are not navigation",
    )
    assert_self_test_case(
        "clone-site-static.mjs", "forward targets: a meta refresh target is not decoded twice"
    )
    assert_self_test_case(
        "clone-site-static.mjs", "forward targets: a page path with a literal % does not throw"
    )
    assert_self_test_case(
        "clone-site-static.mjs",
        "forward targets: whitespace, dot segments, admin/feed paths and excluded prefixes are refused",
    )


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
