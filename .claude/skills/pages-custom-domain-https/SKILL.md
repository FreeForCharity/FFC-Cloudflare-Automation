---
name: pages-custom-domain-https
description: >-
  Track a GitHub Pages custom domain from bind to "HTTPS enforced" after a cutover, and unstick it
  when it stalls. Use after workflow 120 (or any custom-domain bind) on an FFC-EX-<domain> repo,
  when a site answers 404 after the bind, when www shows a certificate error or a Cloudflare 526,
  when Enforce HTTPS is greyed out, or when the Pages certificate sits in "dns_changed", "none" or
  "authorization_pending". Names the states, the checks in order, the remedies that worked, and what
  the automation must not report as success.
---

# Pages custom domain: from bind to HTTPS enforced

> **Pre-deployment volunteer access interlock:** Before a production Pages custom-domain bind, CNAME switch, apex/www DNS or nameserver activation, confirm the dedicated pre-deployment volunteer team's repository association has been revoked and absence verified. This includes manual Settings/API and other workflows, not just 120. If verification fails, stop; do not activate. See the [activation-path register and lifecycle](../../../docs/predeployment-volunteer-access.md). Preview-only deployment is not cutover. The volunteer grant rollout remains disabled until every applicable route is reviewed, guarded and tested; this instruction does not authorize access or DNS changes.


A cutover is **not done** when DNS flips or when the bare domain answers 200. It is done when all
four of these hold, measured live:

| URL                     | Must return                                   |
| ----------------------- | --------------------------------------------- |
| `https://<domain>/`     | 200, valid certificate                        |
| `https://www.<domain>/` | 301 to `https://<domain>/`, valid certificate |
| `http://<domain>/`      | 301 to `https://<domain>/`                    |
| `http://www.<domain>/`  | 301 to `https://<domain>/` (one or two hops)  |

and `gh api repos/FreeForCharity/FFC-EX-<domain>/pages` shows `https_enforced: true`, with
`https_certificate.state: "approved"` and `https_certificate.domains` listing **both** `<domain>`
and `www.<domain>`.

Anything less is a partial cutover. Report it as partial, with the failing row, and keep tracking.

## Why this needs its own skill (bucktownbullsbaseball.org, 2026-12-06 → 12-13)

Every step below was missed once on one site, and each miss read as success somewhere:

1. 120 bound the domain at 07:40Z, but the apex served a GitHub **404 for 20 minutes** until the
   repo's "Deploy to GitHub Pages" run was re-run. An Actions-built site needs a fresh deploy after
   its custom domain changes (120 now starts one; if you must, start a **new** run, because
   re-running an old one fails).
2. 120's DNS step found a **pre-existing proxied `www` CNAME → apex** (WordPress era), logged "www
   has 1 unexpected record(s) — left untouched" as a warning, and the job still succeeded. www then
   returned a **Cloudflare 526** and GitHub could not issue a certificate for it.
3. After www was fixed (105, DNS-only CNAME → `freeforcharity.github.io`), the certificate sat in
   **`dns_changed`** ("Requesting a new certificate") for **seven days**, covering only the apex.
   120's stall handling only re-binds on `none` or `errored`, so nothing noticed.
4. Repeated `GET /pages` reads did not move it. **Clarke opening Settings → Pages in the browser
   did**: on that page load GitHub re-ran the DNS check and provisioned the certificate within
   minutes. (The page runs the Pages health check; the API equivalent is
   `GET /repos/{owner}/{repo}/pages/health`, which may answer `202` first and needs a second read.
   Treat the API route as the first thing to try, and the page load as the confirmed fallback.)
5. The post-cutover smoke failed on the **shared PAT's hourly rate limit**, not the site. Thread API
   calls draw on the same pool, so polling from threads during a cutover starves the workflow.

## Ways a bound site still fails (2026-12-13 to 12-20)

- **The wait before the bind.** 120 binds in its last job, behind its own approval that appears only
  after the DNS job ends. The site is a GitHub 404 for that whole wait: under a minute to 27 minutes
  across the December cutovers. Give Clarke that gate as soon as it shows (L466).
- **A build made before the bind keeps the `/FFC-EX-<domain>/` prefix.** The page answers 200 while
  its links and scripts point at paths that do not exist. After the bind, get a fresh deploy and
  then load one script and one inner link from the live HTML (L471).
- **120 cannot always start that deploy.** A repo whose `deploy.yml` runs only on `workflow_run` has
  no manual trigger, and 120 only warns. Add `workflow_dispatch` before the cutover; re-running an
  old run afterwards fails.
- **The repo's name does not match the domain.** 120 looks for `FFC-EX-<domain>` exactly, warns when
  it is missing and carries on. The domain is a 404 until the repo is renamed and bound (L483).
- **A `skip_dns` re-run is green and binds nothing.** Read `/pages` `.cname` after it (L484).
- **The page is bare, with no styling.** Usually the certificate is not issued yet and the page asks
  for its files over https. Check binding, certificate and build in that order, and tell Clarke to
  expect it before he opens the site. Do not blame his cache, and do not use a caching fetch tool as
  proof (L495).
- **The charity's own old Cloudflare zone still answers.** Public resolvers are right, yet Settings
  → Pages says "improperly configured (NotServedByPagesError)", because GitHub's check still reads
  the old name servers (their NS records live 24 hours). Ask the old name servers directly to
  confirm. Before a re-bind, press **Check again** on that page and test https: on ftnfcog.org
  (2026-12-27) it answered "Certificate already exists", and https worked two minutes later while
  the DNS warning still showed. A re-bind the evening before had not helped.

A site served from a subdomain has no `www`, so set the repo variable `SMOKE_REQUIRE_WWW` to `false`
or its smoke test stays red.

## The checks, in order

Run each from a place that can reach the site: an Actions runner, or Clarke's PC through Remote
Control (`curl.exe -sI`). Whether a cloud session can reach charity domains depends on its
environment, so try once before saying it cannot (L467). In the restricted one they are refused, and
so is the Pages API (`403 path not permitted`). Use the PC's `gh` for `/pages` reads and writes.

1. **DNS** (DoH or `nslookup` against 1.1.1.1):
   - Apex: exactly the four GitHub A records `185.199.108-111.153`, **DNS-only**. Optional AAAA
     `2606:50c0:8000-8003::153`.
   - `www`: exactly one CNAME → `freeforcharity.github.io`, **DNS-only (grey cloud)**. A proxied
     www, or a www CNAME to the apex, blocks the www certificate. Fix it with **105**
     (`record_type=CNAME`, `record_name=www`, `record_content=freeforcharity.github.io`,
     `record_action=set`, `dry_run=false`; gated `cloudflare-prod-write`). If `www` holds an A
     record, remove that with 105 first; an AAAA goes in the dashboard.
   - No CAA record that excludes `letsencrypt.org`.
2. **Binding**: `/pages` `.cname` equals the apex. Settings → Pages shows "DNS check successful".
3. **Content on the domain**: `https://<domain>/` is 200 with the site's own title. If it is a
   GitHub 404 right after a bind, start a **new** "Deploy to GitHub Pages" run on `main` (120 does
   this itself now; re-running an old run fails on a duplicate `github-pages` artifact).
4. **Certificate**: read `.https_certificate.state` and `.https_certificate.domains`.

   | state                                                    | meaning                              | do                                                                                                   |
   | -------------------------------------------------------- | ------------------------------------ | ---------------------------------------------------------------------------------------------------- |
   | `approved` / `issued`, domains has apex **and** www      | ready                                | step 5                                                                                               |
   | `approved`, domains has **apex only**                    | www was not valid when it was issued | fix www DNS (step 1), then run the health check                                                      |
   | `new`, `authorization_pending`, `authorized`             | in progress                          | wait; re-read every 10-15 min, up to 1 h                                                             |
   | `dns_changed` for more than 1 h                          | request stalled                      | health check (`GET .../pages/health`, read twice); if unchanged, ask Clarke to open Settings → Pages |
   | `none` / `errored`, or `dns_changed` after the page load | issuance failed                      | re-bind: PUT `cname=null`, then PUT `cname=<domain>` (brief blip; needs Clarke's yes outside 120)    |

5. **Enforce HTTPS**: only when step 4 is ready.
   `gh api -X PUT repos/FreeForCharity/FFC-EX-<domain>/pages -F https_enforced=true`, then
   **re-read** `/pages` to confirm `https_enforced: true`. Never trust the PUT's status alone.
6. **Live table**: re-run the four URL checks at the top. Only now is the cutover done.

## Rules

- Never call a cutover done from a 120 run's green status, a 121 READY, or an apex 200 alone.
- Never force Enforce HTTPS before the certificate lists both names. GitHub refuses it, and a
  refused PUT can look like a transient error.
- **Never leave a name pointing at GitHub that no repo holds.** Clearing a custom domain while
  `staging.` or `www` still has a CNAME to `freeforcharity.github.io` lets any GitHub user claim
  that name. Delete the DNS record first, then clear the domain. The lasting protection is a
  verified domain, with its TXT record left in place: follow "Claiming a domain" in the
  `ffc-cutover` skill.
- Keep polling cheap: one `/pages` read per check, spaced 10+ minutes, and stop after a few checks
  with no change. Then escalate with the exact state and how long it has held, not "still waiting".
- A warning in a workflow log ("www … left untouched", "HTTPS NOT enforced yet") is an open item.
  Carry it to the checklist and the host-shutdown tracker until it is closed.
- The smoke variable `SMOKE_EXPECTED_TITLE` must match the real `<title>` text. Set it from the live
  title after cutover, or the deploy smoke stays red on a healthy site.

## What workflow 120 now does (gaps found on Bucktown, issue 1990)

Since the 120 fix for issue 1990, a cutover run handles these itself. Use the checks above when a
run goes red or a site was bound some other way.

- An unexpected `www` CNAME/A/AAAA record is **replaced** with the standard DNS-only CNAME in the
  same gated run. Any other record type at `www` is left alone and flagged (`WwwStatus`), but it
  does not fail the DNS job: that would skip the Pages bind for every apex in the run. The Enforce
  step then goes red for that domain, because `www` never reaches the certificate.
- After the bind it dispatches a fresh **Deploy to GitHub Pages** run (Actions-built sites), so the
  apex does not sit on a 404.
- It calls `GET /pages/health` for every domain after the bind. It does not re-bind on
  `dns_changed`; a re-bind is only for `none` or `errored`.
- "Done" means `https_enforced: true` **and** `https_certificate.domains` lists `www.<domain>`. It
  keeps polling for `www` until the 10-minute deadline rather than failing on the first read, and it
  is skipped when the PAT step failed, so a token or quota problem is not reported as "not
  enforced".
- A domain that is not done after the 10-minute wait gets a follow-up issue on its FFC-EX repo
  (reused on re-runs) and the step fails, so the run is red.
- Below 300 calls left on the shared PAT it waits for the hourly reset (up to 20 minutes) before the
  smoke, or fails with a message naming the rate limit.
