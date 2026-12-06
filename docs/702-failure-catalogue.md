# Workflow 702 failure catalogue (2026-12-05/06)

Workflow 702 (`702-ffc-ex-clone-deploy.yml`, faithful static clone of a live WordPress site into an
`FFC-EX-<domain>` repo) ran **97 times for 28 sites** between 2026-12-05 00:00Z and 2026-12-06
06:48Z, during the host-shutdown night. 18 runs succeeded (one per site that got a copy), 29 failed,
36 were cancelled and 14 were still queued or waiting when this was measured. A further 7 runs
dispatched at 06:42-06:48Z then failed at the PAT step on the shared rate limit (cause 13). Each
success cost on average about three dispatches and, measured by the overnight gate-taps thread,
about three `github-prod` taps.

Every failed run is listed below under exactly one cause; the counts add up to 29. Run ids are in
`FreeForCharity/FFC-Cloudflare-Automation`. "Fixed" names where the fix lives; "Test" names the
regression anchor (`tests/workflow-logic/test_702_failure_catalogue.py` unless stated).

## Failures that stopped a run

| #   | Cause                                                                                                                           | Runs | Run ids (examples)                                                                                             | Failed step                  | Fixed                                                                              | Test                                                                                           |
| --- | ------------------------------------------------------------------------------------------------------------------------------- | ---- | -------------------------------------------------------------------------------------------------------------- | ---------------------------- | ---------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------- |
| 1   | Target repo is a plain-HTML mirror (no `package.json` / lockfile), so `npm ci` stops with `EUSAGE`                              | 9    | 47613501567 cvrs-us, 47613517558 nochaos, 47613518925 emc-professional, 47613543273 my-missions                | Verify Next.js build         | Hand-seeded on the night; #1936 (merged) seeds from the template in the build job  | `test_702_clone_preflight_script.py` (build mode reported before the gate)                     |
| 2   | Template tests import policy routes the integration moved (`TS2307 Cannot find module ../../src/app/<policy>/page`)             | 3    | 47599538710, 47600766362, 47604918844 (makeacalendarinvite; the last is the relative `--repo` path variant)    | Verify Next.js build         | #1896 (tests parked with `.disabled`)                                              | `test_template_tests_for_moved_routes_are_parked`                                              |
| 3   | Repo created before `site.config` existed (`Module not found: ./src/lib/site.config` from `sitemap.ts`)                         | 2    | 47599540415 armstrongacesbaseball, 47599545672 falloutshelterecovillage                                        | Verify Next.js build         | #1896 (writes a minimal `site.config.ts` only when none exists)                    | `test_a_repo_without_site_config_still_builds`                                                 |
| 4   | Runtime-asset sync treated misses no origin can serve as fatal (`/cdn-cgi/rum`, httrack-renamed Google Fonts CSS, `admin-ajax`) | 3    | 47599542276 browncanyonranch, 47599543979 / 47600771197 coronado                                               | Mirror runtime-loaded assets | #1896 (`isNonFatalMiss`)                                                           | `test_runtime_sync_misses_no_origin_can_serve_are_not_fatal`; `test_702_runtime_assets_lib.py` |
| 5   | Next's RSC prefetch (`<route>/__next._tree.txt?_rsc=`) for in-view links counted as missing assets                              | 3    | 47600769544 / 47612054028 browncanyonranch, 47613500831 nj4israel                                              | Gate - self-contained        | #1896 (`isStaticRouteRscPrefetch`, narrow: route must have a local page)           | `test_rsc_prefetch_of_a_static_clone_route_is_not_a_missing_asset`                             |
| 6   | Own-origin assets named only in CSS httrack did not parse (Divi `modules.woff/.ttf`, images) still loaded from the live host    | 2    | 47602878634 coronado, 47600767996 armstrongacesbaseball                                                        | Gate - self-contained        | #1896 (`ownOriginAssetPaths`, incl. `//domain/...`)                                | `test_divi_font_named_only_in_css_is_found_for_localizing`                                     |
| 7   | Cloudflare email obfuscation: `/cdn-cgi/.../email-decode.min.js` is edge-only                                                   | 2    | 47606945937 makeacalendarinvite, 47602876501 browncanyonranch                                                  | Gate - self-contained        | #1896 (`decodeCfEmails`). Relative `.html` link form still broken: open, see below | `test_cloudflare_email_obfuscation_is_decoded`                                                 |
| 8   | A redesign's own Header/Footer kept in the layout, linking routes the integration removed                                       | 1    | 47613524760 soulcap (`/news-events/`, `/community/` ...); also browncanyonranch 47612054028 (`/visitor-info/`) | Gate - self-contained        | #1896 (`stripRedesignChrome`)                                                      | `test_a_redesign_header_and_footer_are_removed_from_the_layout`                                |
| 9   | Legacy URLs written with escaped slashes (`/`, `&#x2F;`) not localized                                                          | 2    | 47613523123 / 47616704667 cortesdesignworks                                                                    | Gate - self-contained        | #1916 (merged 2026-12-06 08:06Z)                                                   | #1916's own `test_702_runtime_assets_lib.py` cases                                             |
| 10  | Chromium's aborted first range request for a video that IS in the export counted as missing                                     | 1    | 47617061470 lifelessonslearned (`lllt1.mp4`)                                                                   | Gate - self-contained        | #1916 (merged)                                                                     | `test_an_aborted_request_for_a_present_video_is_not_missing`                                   |
| 11  | `gh pr create` (GraphQL) hit the rate limit after the branch was already pushed                                                 | 1    | 47616159698 harmonycenterfoundation                                                                            | Commit and open PR           | #1936 (merged): REST `POST /pulls` fallback                                        | `test_702_workflow_hardening.py`                                                               |
| 12  | Job hit `timeout-minutes: 30` inside the runtime-asset sync on a big site; no input to raise it                                 | 2    | 47613534836 letsdanceactivities, 47613521531 canadatokeywestcoastalrun (both cancelled at exactly 30 min)      | Mirror runtime-loaded assets | #1936 (merged): `job_timeout_minutes` / `clone_timeout_minutes` inputs             | `test_702_workflow_hardening.py`                                                               |
| 13  | The Key Vault PAT was at `x-ratelimit-remaining=0` when the gated job started                                                   | 7+   | 47619220957 nj4israel, 47619724055 cortes, 47619524880 teamwrangell (06:56-07:00Z)                             | Load the GitHub PAT          | #1936 (merged): rate check before the gate, wait-and-retry after it                | `test_702_workflow_hardening.py`                                                               |

A 14th cause surfaced after the count: the **copy PRs land with red E2E shards** (emc-professional
#16, harmonycenterfoundation #18, exceptionalridersprogram #18), because the template's Playwright
specs open `/` and expect the React home page. #1916 parks every spec that does `goto('/')`,
including `goto('/', { waitUntil })`; copies built before it merged need a re-run. Anchor:
`test_template_e2e_specs_that_open_the_home_page_are_parked`.

Three more surfaced from the Krystal and DA hosts after the count, all fixed in
`clone-site-static.mjs`:

- **A hacked site's spam pages are copied too.** tribute-aviation.com has 8 real pages among 631
  spam posts at root-level slugs; sitemap seeding pulled all 639 and run 47626161540 timed out.
  `--only "/,/about/,..."` copies the listed pages plus WordPress assets and unlinks links to pages
  it did not copy. Anchor: `test_a_hacked_site_can_be_copied_by_listed_pages_only`. 702 needs an
  `only_paths` input to pass it (workflow PR, Clarke's lane).
- **A stalled asset ate httrack's whole budget.** soulcap.org hit the 600 s limit twice (about 12 s
  a page) with no record of what stalled. httrack now gives up on a link after 30 s with one retry
  (`-T30 -R1`, so at most about a minute per stuck link), and a timeout prints the failing links by
  host from `hts-log.txt`. Anchor:
  `test_a_stalled_asset_gives_up_after_30_seconds_and_the_log_says_where`.
- **Images served from another host stay remote (silent).** Krystal copies (teamwrangell #8,
  lighthouseycs #9, muckfichigan #9) load uploads from `*.oidev.org` / `*.oitemplates.org`, which
  die with the reseller. Another host's `/wp-content/` and pasted-image hosts
  (`lh*.googleusercontent.com`, `images.rawpixel.com`) are now downloaded into the copy. Anchor:
  `test_off_host_uploads_are_carried_with_the_copy`.

Causes 12 and 13 are counted outside the 29 (timeouts end as `cancelled`; the rate-limit failures
happened after the measurement).

## Silent bad copies (run succeeded, copy was wrong)

These are worse than failures: nothing stopped them, and a person found them in the parity check.

| Cause                                                                                                                                                                                   | Site(s)                                                                   | Fixed                                                                                                                                              | Test                                                                                                                                                                                                     |
| --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Host bot challenge ("One moment, please...", Imunify360) saved as the whole site                                                                                                        | cvrs-us.org (run 47616153940, "success")                                  | #1916 (`isChallengePage`, fails the clone)                                                                                                         | `test_a_host_bot_challenge_page_is_not_accepted_as_the_site`                                                                                                                                             |
| Divi `.et_animated` content stays at opacity 0 without Divi's JS                                                                                                                        | nj4israel.org                                                             | #1916 (`revealDiviAnimations`)                                                                                                                     | `test_divi_entrance_animations_are_revealed`                                                                                                                                                             |
| Old host's WPMU DEV analytics left in                                                                                                                                                   | nj4israel.org                                                             | #1916 (`stripHostAnalytics`)                                                                                                                       | `test_wpmu_dev_analytics_are_stripped_from_copies`                                                                                                                                                       |
| FFC footer / cookie notice added only late on 2026-12-06, so earlier copies lack it                                                                                                     | every copy before #1916                                                   | #1916 (`ffc-footer-lib.mjs`); earlier copies need a re-run                                                                                         | `test_every_cloned_page_gets_the_ffc_footer_and_cookie_notice`                                                                                                                                           |
| Menus linking only `#anchors`, so httrack never reached most pages                                                                                                                      | several HostPapa sites                                                    | #1896 (sitemap seeding); #1916 fails a timed-out partial clone                                                                                     | `test_anchor_only_menus_are_seeded_from_the_sitemap`                                                                                                                                                     |
| Email links: httrack rewrote Cloudflare-protected links to a relative `cdn-cgi/l/email-protection.html#hex`, which `decodeCfEmails` does not match, then `cdn-cgi/` is deleted          | emc (4), exceptionalriders (18), harmony (25)                             | PR 1930 (open, copy-QA thread)                                                                                                                     | none yet                                                                                                                                                                                                 |
| 720-made repos keep the template's `site.config.ts` (FFC's name, EIN, phone, addresses), so policy pages name FFC as the charity and the drift check fails on CNAME vs `siteConfig.url` | emc #16, exceptionalriders #18, harmony #18, five Krystal copies, cvrs-us | `retireTemplateIdentity` and `retireTemplateTeam` in `integrate-clone-into-nextjs.mjs` (PR 1942); the FFC board is emptied from `src/data/team.ts` | `test_a_template_site_config_is_renamed_for_the_cloned_site`                                                                                                                                             |
| Hummingbird CDN: all CSS/JS from `hb.wpmucdn.com/<domain>/...`, which the gate does not treat as legacy                                                                                 | emc-professional.com (216 refs)                                           | **Open**                                                                                                                                           | none yet                                                                                                                                                                                                 |
| `injectFfcFooter` inserts before the FIRST `</body>`, which can sit inside an HTML comment                                                                                              | cvrs-us.org                                                               | #1916 as merged uses the LAST `</body>`                                                                                                            | none yet                                                                                                                                                                                                 |
| Google Fonts CSS that answered 403 stays referenced as a missing local file, so fonts fall back                                                                                         | exceptionalriders, harmony, southampton                                   | Fixed in this PR                                                                                                                                   | API read from the query syntax (httrack names `css?` as `css`+4-hex, so `css2df1` is v1); the other API is tried on a 400                                                                                |
| The CNAME 702 wrote before cutover made the build drop the github.io base path, while url and security.txt named it: drift and security.txt tests failed                                | nu4children PR 48; other Krystal copies                                   | Fixed in this PR                                                                                                                                   | no CNAME until 120 writes one; with no CNAME, security.txt uses the project path the repo's drift check reads; a kept CNAME aligns url                                                                   |
| A retired site.config failed the copy metadata test: a page title as the name ("Who We Are"), a description under 50 characters, or the name repeated in every field                    | educationandempowerment, lifelessons, my-missions, emc                    | #1955 (description); this PR (name, tagline, link-check skip)                                                                                      | the name skips generic page names and prefers the title part the domain spells; the description falls back to the first real paragraph, then completes a short phrase; the tagline is its own short lead |
| CodeQL alerts on mirrored WordPress JS under public/wp-content                                                                                                                          | most copies                                                               | **Open**, Clarke lane                                                                                                                              | needs a paths-ignore in each copy repo's CodeQL config under .github/, which 702's publish job refuses to change; a template plus fleet change                                                           |
| Gutenverse generates per-page CSS lazily, so httrack saves 404 stubs                                                                                                                    | reported on the night                                                     | **Open**, no code anywhere handles it                                                                                                              | none yet                                                                                                                                                                                                 |

`next/font/google` build failures were reported the same night but appear in no 702 run in this
window; they hit the FFC-EX repos' own Pages builds and were fixed fleet-wide by the local-fonts
rollout.

## Wasted dispatches

36 runs were cancelled. None was a fault of the clone itself:

- **Re-dispatch on another ref.** At 03:42Z nine runs went out on `main`, which could not yet build
  2026-05 repos, and were cancelled four minutes later and re-sent on the fix branch. `main` was the
  wrong ref until #1896 merged at 06:37Z.
- **Duplicate dispatches of one domain.** 702 serialises per domain, and GitHub keeps one pending
  run per concurrency group, so a second dispatch cancels the first's pending run. soulcap.org was
  dispatched three times in eight minutes (06:39, 06:41, 06:47) and nj4israel.org twice (06:38,
  06:42). Threads then quoted each other's run ids. Run
  `python3 scripts/clone-702-preflight.py active-runs --domain <domain>` before dispatching; it
  exits 3 when a run is already queued, waiting or running.
- **Batches cancelled to change inputs** (dry_run=true batch at 03:44Z, then dry_run=false).

## Gaps this catalogue found in the safety net

- `clone-site-static.mjs --self-test` was not in 722's "Script self-tests" list, so it ran nowhere
  in CI. `test_clone_site_static_self_test_passes` now runs it.
- `clone-site-static.mjs` and `integrate-clone-into-nextjs.mjs` run their CLI at import, so their
  exported functions cannot be unit-tested from outside; only their own `--self-test` reaches them.
  A `main` guard would let fixture tests call them directly.
- Nothing before the gate looked at the target repo's shape, its people, or the PAT's remaining
  budget. `scripts/clone-702-preflight.py` covers the first two; the workflow PR wires it in and
  adds the third.
