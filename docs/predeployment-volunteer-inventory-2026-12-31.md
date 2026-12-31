# Pre-deployment volunteer repository screening — 2026-12-31

Read-only point-in-time evidence (16:30–16:35 UTC), not an access grant or a
replacement for workflow 703's inventory. Tracking
[#2190](https://github.com/FreeForCharity/FFC-Cloudflare-Automation/issues/2190).

## Screening

- 208 unarchived public FFC-EX repositories enumerated in full.
- 85 match the inventory's GitHub Pages + Live classification: excluded,
  not asserted freshly live.
- 123 remaining: 41 Pages disabled; 10 current public CNAMEs (excluded);
  72 Pages enabled with absent CNAME (71) or a staging CNAME (1).
- 36 of the 72 held/excluded on non-charity, known maintainer, active hold,
  migration/retirement, pending review or for-profit/left-FFC grounds. The
  36 remaining are initial candidates, including 11 strongest technical
  candidates; 25 have incomplete/ambiguous DNS evidence.
- **Zero approved grant entries.** Owner/charity approval, current cutover
  scope, advertised preview/production status, human-review protection,
  workflow/secret/deployment isolation and effective access are unverified.
  The exact current inventory must be refreshed before any grant.

Sources: [sites-list README](https://github.com/FreeForCharity/FFC-Cloudflare-Automation/blob/main/sites-list/README.md),
[sites_list.json snapshot](https://github.com/FreeForCharity/FFC-Cloudflare-Automation/blob/c6f787e5d04add2124b8073730f56d742caa1215/sites-list/sites_list.json)
(last commit Dec 29 23:59:54 UTC), the same folder's `build_queue.json`,
`site_maintainers.csv`, `pending_applications.json` and `host_shutdown.json`;
current GitHub REST repo/Pages-enabled metadata and `public/CNAME`, DNS
Google DoH A/AAAA apex/www and direct HTTP GitHub Pages preview checks.
All 36 shortlisted previews returned HTTP 200 without redirects. Workflow runs
could not be enumerated through the connector to prove no same-day cutover;
absence of a ticket is not proof. Public DNS alone cannot establish origin
behind Cloudflare proxying.

## Strongest technical candidates (not approved)

All names are prefixed `FreeForCharity/FFC-EX-`; default branch main.
DNS apex/www checks complete and not pointing directly at GitHub, preview
HTTP 200, no public CNAME observed. Recheck repository HEAD, owner and cutover
state before use. Do not copy these rows into the grant registry.

| Domain | Repo ID | Observed main commit |
|---|---:|---|
| eastridgepto.org | 1455554462 | 01aa7b6e9e853209151e89b29e5150c45912ac4c |
| vtyouthchat.org | 1360755039 | ecd8d1875464005b63cbf4d48bf3c9f16962c47e |
| oakgrovecommunitycloset.org | 1367855867 | f5e9451ce3dce5a7e0fe11daa16a4fd1ca573046 |
| hsfreeclinic.org | 1413752878 | 314ffa2857aa6c2807243751b610b7cb4964c973 |
| mindfulmovesproject.org | 1335064058 | 01b1fe8d25166675bdd18984af75429ec44b19bf |
| npfan.org | 1513036923 | 9aa2e235eae97b110a4a20eaadd2facda8d4ea73 |
| stocktonbrainboosters.org | 1489219880 | 196f26c80226a6d2dc3c8f45957ce9a3088e90d4 |
| viewpointnorth.org | 1360754959 | 9fbb508fbc95b802e2b019b13688196ac16bb34d |
| thecoreyvmoorejrinitiative.org | 1309049623 | c86212871e64f80a37d3556652104267c3aafc90 |
| seaquaculture.org | 1518093988 | dbaa9b6b9c3a08a1bc5070188d2e5446a792650f |
| tribute-aviation.org | 1360754883 | e9228eb4cdd28ce65b1947211507dfbd10aa4bb7 |

Eastridge has an explicit build-ready marker; Mindful Moves has a data-quality
issue; some have broader host-retirement or migration references which must be
resolved by the owner. Do not confuse tribute-aviation.org and
tribute-aviation.com (the latter has a public CNAME).

## Held: Cloudflare-proxied DNS, origin unknown (5)

ohiomtawest.org, bringingpeople2people.org, ieeeforthuachuca.org,
cityarts.net, wamhelp.org.

## Held: DNS incomplete/timeouts (20)

3dmc2.org, yourexpressivearts.org, restoreohioswild.org,
thrivecollectionagency.org, graftonareahistory.org, galatians62.com,
everyvoicematters.org, ptpnpo.org, tamkeensports.org, teamwrangler.org,
nolefturns.org, qtbb.org, stepsforsmilesusa.org, burnsurvivorscharity.org,
seniorassistancemission.org, vcof.org, james3atheart.org, caresus.org,
dmgasatx.org, birthfree.org.

The 36 are not the full set of new applicants or staged repositories; the
screen intentionally excludes unresolved holds and known site maintainers.
Use the current inventory and fresh facts, not this dated list, when determining
scope. No private participant, applicant or contact data retained.
