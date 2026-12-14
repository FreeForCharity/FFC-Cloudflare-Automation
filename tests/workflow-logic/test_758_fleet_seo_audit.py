"""Unit tests for 758 (Fleet SEO Audit).

The workflow's steps call `scripts/fleet-seo-audit-lib.js` (domain list, per-site audit, report),
so exercising the module directly tests the shipped logic. `auditSite` takes an injected fetch,
which the tests replace with a fixture map, so no test touches the network.

The guards that matter most: an unreachable site is reported as unreachable and never as clean,
robots.txt blocking the site and noindex are errors, and only well-formed domains reach the audit.
"""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_extract import child_env, load_workflow
from wf_report import harden_report_streams

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
LIB = REPO_ROOT / "scripts" / "fleet-seo-audit-lib.js"
WF_FILE = "758-website-fleet-seo-audit.yml"


def _node(body: str, *argv: str) -> object:
    code = f"const l=require({json.dumps(str(LIB))});(async()=>{{{body}}})().catch(e=>{{console.error(e);process.exit(1)}});"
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


GOOD_PAGE = """<!doctype html><html lang="en"><head>
<title>Helping Hands Food Pantry | Feeding Centre County</title>
<meta name="description" content="Helping Hands Food Pantry provides free groceries to families in Centre County every week. Find hours and volunteer.">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="canonical" href="https://example.org/">
<meta property="og:image" content="https://example.org/og.png">
<script type="application/ld+json">{"@context":"https://schema.org","@type":"NGO","name":"Helping Hands"}</script>
</head><body><h1>Helping Hands</h1><img src="a.png" alt="Volunteers"><img src="b.png" alt=""></body></html>"""


def check_page(html: str, url: str = "https://example.org/") -> dict:
    return _node(
        "process.stdout.write(JSON.stringify(l.checkPage(process.argv[1], process.argv[2])));",
        html,
        url,
    )


def codes(findings: list) -> set:
    return {f["code"] for f in findings}


def audit(responses: dict, domain: str = "example.org", max_pages: int = 10) -> dict:
    """Run auditSite against a fixture map url -> {status, body, location?, type?}."""
    body = (
        "const map=JSON.parse(process.argv[1]);"
        "const fetchFn=async(url,opts)=>{const r=map[url];"
        "if(!r) return {ok:false,status:404,url,headers:{get:()=>null},text:async()=>''};"
        "if(r.throw) throw new Error(r.throw);"
        "if(r.location && opts.redirect==='follow'){const t=map[r.location];"
        "return {ok:t.status<400,status:t.status,url:r.location,headers:{get:(h)=>h==='content-type'?(t.type||'text/html'):null},text:async()=>t.body||''};}"
        "return {ok:r.status>=200&&r.status<300,status:r.status,url,"
        "headers:{get:(h)=>h==='location'?(r.location||null):h==='content-type'?(r.type||'text/html'):null},"
        "text:async()=>r.body||''};};"
        "const res=await l.auditSite(process.argv[2],fetchFn,{maxPages:Number(process.argv[3])});"
        "process.stdout.write(JSON.stringify(res));"
    )
    return _node(body, json.dumps(responses), domain, str(max_pages))


def healthy_site() -> dict:
    return {
        "https://example.org/": {"status": 200, "body": GOOD_PAGE},
        "http://example.org/": {"status": 301, "location": "https://example.org/"},
        "https://example.org/robots.txt": {
            "status": 200,
            "type": "text/plain",
            "body": "User-agent: *\nAllow: /\nSitemap: https://example.org/sitemap.xml\n",
        },
        "https://example.org/sitemap.xml": {
            "status": 200,
            "type": "application/xml",
            "body": "<urlset><url><loc>https://example.org/</loc></url>"
            "<url><loc>https://example.org/about/</loc></url></urlset>",
        },
        "https://example.org/about/": {
            "status": 200,
            "body": GOOD_PAGE.replace("Feeding Centre County", "About our pantry"),
        },
    }


# ---------------------------------------------------------------- page checks


def test_a_well_formed_page_has_no_errors_or_warnings():
    r = check_page(GOOD_PAGE)
    bad = [f for f in r["findings"] if f["severity"] != "notice"]
    assert bad == [], bad
    assert r["signals"]["jsonLdTypes"] == ["NGO"], r["signals"]
    # alt="" is correct for a decorative image and must not count as missing.
    assert r["signals"]["imgMissingAlt"] == 0, r["signals"]


def test_missing_basics_are_reported():
    r = check_page("<html><head></head><body><img src=x></body></html>")
    c = codes(r["findings"])
    for expected in (
        "title-missing",
        "description-missing",
        "h1-missing",
        "canonical-missing",
        "lang-missing",
        "viewport-missing",
        "img-alt-missing",
        "jsonld-missing",
    ):
        assert expected in c, (expected, c)


def test_noindex_is_an_error():
    r = check_page(GOOD_PAGE.replace("<head>", '<head><meta name="robots" content="noindex, follow">'))
    errors = [f["code"] for f in r["findings"] if f["severity"] == "error"]
    assert errors == ["noindex"], errors


def test_title_length_bounds():
    long_title = "x" * 80
    r = check_page(GOOD_PAGE.replace("Helping Hands Food Pantry | Feeding Centre County", long_title))
    assert "title-long" in codes(r["findings"])
    r = check_page(GOOD_PAGE.replace("Helping Hands Food Pantry | Feeding Centre County", "Home"))
    assert "title-short" in codes(r["findings"])


def test_tags_inside_comments_and_scripts_do_not_count():
    html = GOOD_PAGE.replace(
        "<body>", "<body><!-- <h1>old</h1> --><script>var s='<h1>x</h1>';</script>"
    )
    r = check_page(html)
    assert r["signals"]["h1Count"] == 1, r["signals"]


def test_invalid_jsonld_is_reported():
    html = GOOD_PAGE.replace('"name":"Helping Hands"}', '"name":"Helping Hands"')
    assert "jsonld-invalid" in codes(check_page(html)["findings"])


# ---------------------------------------------------------------- robots + sitemap


def test_robots_blocks_all_only_for_the_wildcard_group():
    r = _node(
        "process.stdout.write(JSON.stringify([l.checkRobots(process.argv[1]),l.checkRobots(process.argv[2])]));",
        "User-agent: *\nDisallow: /\n",
        "User-agent: BadBot\nDisallow: /\n\nUser-agent: *\nDisallow: /admin\nSitemap: https://e.org/s.xml\n",
    )
    assert r[0]["blocksAll"] is True, r
    assert r[1]["blocksAll"] is False, r
    assert r[1]["sitemaps"] == ["https://e.org/s.xml"], r


def test_sitemap_parse_kinds():
    r = _node(
        "process.stdout.write(JSON.stringify([l.parseSitemap(process.argv[1]),l.parseSitemap(process.argv[2])]));",
        "<sitemapindex><sitemap><loc>https://e.org/a.xml</loc></sitemap></sitemapindex>",
        "<urlset><url><loc> https://e.org/x?a=1&amp;b=2 </loc></url></urlset>",
    )
    assert r[0] == {"kind": "index", "locs": ["https://e.org/a.xml"]}, r
    assert r[1] == {"kind": "urlset", "locs": ["https://e.org/x?a=1&b=2"]}, r


# ---------------------------------------------------------------- whole-site audit


def test_healthy_site_has_no_errors():
    r = audit(healthy_site())
    assert r["reachable"] is True, r
    assert r["pagesChecked"] == 2, r
    errors = [f for f in r["findings"] if f["severity"] == "error"]
    assert errors == [], errors


def test_unreachable_site_is_never_clean():
    r = audit({"https://example.org/": {"throw": "ECONNREFUSED"}})
    assert r["reachable"] is False, r
    assert codes(r["findings"]) == {"unreachable"}, r
    s = _node(
        "process.stdout.write(JSON.stringify(l.summarize([JSON.parse(process.argv[1])])));",
        json.dumps(r),
    )
    assert s["unreachable"] == ["example.org"], s
    assert s["clean"] == 0, s


def test_robots_blocking_and_missing_sitemap_are_errors():
    site = healthy_site()
    site["https://example.org/robots.txt"]["body"] = "User-agent: *\nDisallow: /\n"
    del site["https://example.org/sitemap.xml"]
    r = audit(site)
    errors = {f["code"] for f in r["findings"] if f["severity"] == "error"}
    assert errors == {"robots-blocks-all", "sitemap-missing"}, errors


def test_http_serving_without_redirect_is_flagged():
    site = healthy_site()
    site["http://example.org/"] = {"status": 200, "body": GOOD_PAGE}
    assert "http-no-https-redirect" in codes(audit(site)["findings"])


def test_broken_sitemap_url_and_duplicate_titles():
    site = healthy_site()
    site["https://example.org/sitemap.xml"]["body"] = (
        "<urlset><url><loc>https://example.org/gone/</loc></url>"
        "<url><loc>https://example.org/about/</loc></url></urlset>"
    )
    site["https://example.org/about/"]["body"] = GOOD_PAGE
    c = codes(audit(site)["findings"])
    assert "sitemap-url-broken" in c, c
    assert "title-duplicate" in c, c


def test_max_pages_caps_the_sample():
    site = healthy_site()
    locs = "".join(f"<url><loc>https://example.org/p{i}/</loc></url>" for i in range(20))
    site["https://example.org/sitemap.xml"]["body"] = f"<urlset>{locs}</urlset>"
    for i in range(20):
        site[f"https://example.org/p{i}/"] = {"status": 200, "body": GOOD_PAGE.replace("Feeding", f"Page {i}")}
    assert audit(site, max_pages=3)["pagesChecked"] == 4  # home + 3


def test_robots_html_fallback_is_not_parsed_as_robots():
    # Some hosts answer every path with the home page. That is not a robots.txt.
    site = healthy_site()
    site["https://example.org/robots.txt"] = {"status": 200, "type": "text/html", "body": GOOD_PAGE}
    r = audit(site)
    assert "robots-missing" in codes(r["findings"]), r["findings"]
    assert r["sitemap"] == "https://example.org/sitemap.xml", r


# ---------------------------------------------------------------- domains + workflow


def test_domain_from_repo_and_validation():
    r = _node(
        "process.stdout.write(JSON.stringify(['FFC-EX-Example.org','FFC-EX-nodot','FFC-IN-ffcadmin.org','FFC-EX-a b.org','FFC-EX-$(x).org'].map(l.domainFromRepo)));"
    )
    assert r == ["example.org", None, None, None, None], r


def test_report_lists_unreachable_sites_separately():
    entries = [
        {"domain": "a.org", "reachable": True, "pagesChecked": 1, "findings": []},
        {"domain": "b.org", "reachable": False, "pagesChecked": 0, "findings": [{"severity": "error", "code": "unreachable", "message": "x"}]},
    ]
    md = _node(
        "process.stdout.write(JSON.stringify(l.renderMarkdown(JSON.parse(process.argv[1]),'',null)));",
        json.dumps(entries),
    )
    assert "1 are clean, 1 could not be reached" in md, md
    assert "Not checked (unreachable, so not counted as clean):** b.org" in md, md


def test_workflow_is_read_only_and_scheduled():
    wf = load_workflow(WF_FILE)
    on = wf.get(True, wf.get("on"))
    assert "workflow_dispatch" in on, on
    assert [s["cron"] for s in on["schedule"]] == ["45 7 * * 1"], on
    assert wf["permissions"] == {"contents": "read"}, wf["permissions"]
    for job in wf["jobs"].values():
        assert "environment" not in job, job
        assert "permissions" not in job, job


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
