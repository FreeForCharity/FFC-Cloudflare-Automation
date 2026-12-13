"""Unit tests for 507 (Search Console Performance Report).

`scripts/google-search-console-report.js` takes an injected fetch, so every test runs against a
fake Google: a token endpoint and the Search Console REST paths. A throwaway RSA key is generated
per run, so the real JWT signing path is exercised. No network, no credential.

What is locked down: a property whose reads failed is an error and never "0 clicks"; the fleet
gap list names sites with no property (sc-domain and URL-prefix properties both count); search
queries stay out unless asked for (this repo and its artifacts are public); the workflow only
reads and runs on the ungated read lane.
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
LIB = REPO_ROOT / "scripts" / "google-search-console-report.js"
WF_FILE = "507-google-search-console-report.yml"

# Builds a fake fetch from a scenario: { sites: [...], analytics: {siteUrl: rows|"fail"},
# sitemaps: {siteUrl: [...]|"fail"}, tokenFail: bool }. Logs every call in `calls`.
FAKE = r"""
const crypto = require('crypto');
const { privateKey } = crypto.generateKeyPairSync('rsa', { modulusLength: 2048 });
const key = { client_email: 'sa@x.iam.gserviceaccount.com', private_key_id: 'k1',
  private_key: privateKey.export({ type: 'pkcs8', format: 'pem' }), token_uri: 'https://oauth2.example/token' };
const sc = JSON.parse(process.argv[1]);
const calls = [];
const resp = (status, obj) => ({ ok: status < 300, status, json: async () => obj, text: async () => JSON.stringify(obj) });
const fetchFn = async (url, opts) => {
  calls.push({ url, method: opts.method || 'GET', body: opts.body || null });
  if (url === key.token_uri) {
    const form = new URLSearchParams(opts.body);
    const parts = form.get('assertion').split('.');
    const claims = JSON.parse(Buffer.from(parts[1], 'base64url').toString());
    if (sc.tokenFail) return resp(400, { error: 'unauthorized_client' });
    return resp(200, { access_token: 'tok-' + claims.sub + '-' + claims.scope });
  }
  if (opts.headers.authorization !== 'Bearer tok-admin@ffc.org-https://www.googleapis.com/auth/webmasters') return resp(401, {});
  const path = url.replace('https://searchconsole.googleapis.com/webmasters/v3', '');
  if (path === '/sites') return resp(200, sc.sites.length ? { siteEntry: sc.sites } : {});
  const m = /^\/sites\/([^/]+)\/(searchAnalytics\/query|sitemaps)$/.exec(path);
  const site = decodeURIComponent(m[1]);
  if (m[2] === 'sitemaps') {
    const v = (sc.sitemaps || {})[site];
    if (v === 'fail') return resp(403, { error: 'forbidden' });
    return resp(200, v ? { sitemap: v } : {});
  }
  const a = (sc.analytics || {})[site];
  if (a === 'fail') return resp(500, { error: 'boom' });
  const dims = JSON.parse(opts.body).dimensions;
  if (dims.length === 0) return resp(200, a ? { rows: [a.total] } : {});
  if (dims[0] === 'query') return resp(200, a ? { rows: a.queries || [] } : {});
  return resp(200, a ? { rows: a.pages || [] } : {});
};
"""


def run(scenario: dict, opts: dict | None = None, actions: str = "false") -> dict:
    body = (
        FAKE
        + f"const l=require({json.dumps(str(LIB))});"
        + "const opts=JSON.parse(process.argv[2]); if(opts.now) opts.now=new Date(opts.now);"
        + "l.buildReport(fetchFn,key,'admin@ffc.org',opts).then(r=>process.stdout.write(JSON.stringify({r,calls})),"
        + "e=>process.stdout.write(JSON.stringify({error:e.message,calls})));"
    )
    proc = subprocess.run(
        ["node", "-e", body, json.dumps(scenario), json.dumps(opts or {"now": "2026-12-13T12:00:00Z"})],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        # Pinned: under GITHUB_ACTIONS=true the token is masked with a `::add-mask::` line on
        # stdout, ahead of the JSON this harness parses (that is how CI first failed).
        env=child_env(GITHUB_ACTIONS=actions),
    )
    if proc.returncode != 0:
        raise AssertionError(f"node failed: {proc.stderr}")
    if actions == "true":
        return {"stdout": proc.stdout}
    return json.loads(proc.stdout)


def lib(expr: str, *argv: str) -> object:
    proc = subprocess.run(
        ["node", "-e", f"const l=require({json.dumps(str(LIB))});process.stdout.write(JSON.stringify({expr}));", *argv],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        env=child_env(),
    )
    if proc.returncode != 0:
        raise AssertionError(proc.stderr)
    return json.loads(proc.stdout)


ROW = {"keys": [], "clicks": 12, "impressions": 340, "ctr": 0.0353, "position": 14.27}


def base() -> dict:
    return {
        "sites": [
            {"siteUrl": "sc-domain:a.org", "permissionLevel": "siteOwner"},
            {"siteUrl": "https://www.b.org/", "permissionLevel": "siteFullUser"},
            {"siteUrl": "https://c.org/", "permissionLevel": "siteUnverifiedUser"},
        ],
        "analytics": {
            "sc-domain:a.org": {
                "total": ROW,
                "queries": [{"keys": ["food pantry"], "clicks": 5, "impressions": 50, "position": 3.33}],
                "pages": [{"keys": ["https://a.org/"], "clicks": 9, "impressions": 200, "position": 5.0}],
            },
            "https://www.b.org/": {"total": {**ROW, "clicks": 40}},
        },
        "sitemaps": {"sc-domain:a.org": [{"path": "https://a.org/sitemap.xml", "errors": "0", "warnings": "1"}]},
    }


def test_token_is_minted_by_dwd_for_the_admin_with_webmasters_scope():
    out = run(base())
    assert "error" not in out, out
    assert out["calls"][0]["url"] == "https://oauth2.example/token", out["calls"][0]


def test_the_token_is_masked_in_ci():
    out = run(base(), actions="true")["stdout"]
    first, rest = out.split("\n", 1)
    assert first.startswith("::add-mask::tok-admin@ffc.org"), first
    assert json.loads(rest)["r"]["propertiesVisible"] == 2, rest[:200]


def test_totals_sorted_by_clicks_and_unverified_properties_skipped():
    r = run(base())["r"]
    assert [p["siteUrl"] for p in r["properties"]] == ["https://www.b.org/", "sc-domain:a.org"], r
    a = r["properties"][1]
    assert a["totals"] == {"clicks": 12, "impressions": 340, "ctr": 3.53, "position": 14.3}, a
    assert a["sitemaps"] == [
        {"path": "https://a.org/sitemap.xml", "lastDownloaded": None, "isPending": False, "errors": 0, "warnings": 1}
    ], a
    assert r["propertiesVisible"] == 2, r


def test_queries_are_left_out_unless_asked_for():
    out = run(base())
    assert "topQueries" not in out["r"]["properties"][1], out["r"]["properties"][1]
    assert not any('"query"' in (c["body"] or "") for c in out["calls"]), out["calls"]
    r = run(base(), {"now": "2026-12-13T12:00:00Z", "includeQueries": True})["r"]
    assert r["properties"][1]["topQueries"][0]["query"] == "food pantry", r


def test_a_failed_read_is_an_error_not_zero_clicks():
    sc = base()
    sc["analytics"]["sc-domain:a.org"] = "fail"
    sc["sitemaps"]["sc-domain:a.org"] = "fail"
    p = [x for x in run(sc)["r"]["properties"] if x["siteUrl"] == "sc-domain:a.org"][0]
    assert "totals" not in p, p
    assert len(p["errors"]) == 2, p
    md = lib("l.renderMarkdown({window:{startDate:'a',endDate:'b',days:1},propertiesVisible:1,notFound:[],fleetMissing:null,properties:[JSON.parse(process.argv[1])]},'')", json.dumps(p))
    assert "| sc-domain:a.org | error |" in md, md


def test_token_failure_fails_the_whole_report():
    out = run({**base(), "tokenFail": True})
    assert "DWD token exchange failed" in out.get("error", ""), out


def test_fleet_gap_counts_both_property_kinds():
    r = run(base(), {"now": "2026-12-13T12:00:00Z", "fleet": ["a.org", "B.org", "c.org", "d.org"]})["r"]
    # c.org's property is unverified, so it is not coverage.
    assert r["fleetMissing"] == ["c.org", "d.org"], r
    assert r["fleetSize"] == 4, r


def test_domains_filter_and_not_found():
    r = run(base(), {"now": "2026-12-13T12:00:00Z", "domains": ["a.org", "zzz.org"]})["r"]
    assert [p["siteUrl"] for p in r["properties"]] == ["sc-domain:a.org"], r
    assert r["notFound"] == ["zzz.org"], r


def test_window_ends_three_days_back():
    w = lib("l.dateWindow(28,new Date('2026-12-13T12:00:00Z'))")
    assert w == {"startDate": "2026-11-13", "endDate": "2026-12-10"}, w


def test_domain_of_property():
    r = lib("['sc-domain:A.org','https://www.b.org/','http://c.org/x/','nonsense'].map(l.domainOfProperty)")
    assert r == ["a.org", "b.org", "c.org", None], r


def test_workflow_reads_on_the_ungated_lane():
    wf = load_workflow(WF_FILE)
    assert wf["permissions"] == {"contents": "read", "id-token": "write"}, wf["permissions"]
    jobs = list(wf["jobs"].values())
    assert [j["environment"] for j in jobs] == ["google-prod-read"], jobs
    text = (REPO_ROOT / ".github" / "workflows" / WF_FILE).read_text(encoding="utf-8")
    assert "read-all-cbm-google-workspace-service-account-key" in text
    assert "wr-all-" not in text
    on = wf.get(True, wf.get("on"))
    assert on["workflow_dispatch"]["inputs"]["include_queries"]["default"] is False, on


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
