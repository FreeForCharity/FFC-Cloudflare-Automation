---
name: host-shutdown
description: >-
  Runbook for retiring a legacy hosting account or server that FFC pays for (HostPapa, Hostinger,
  InterServer, Krystal, WPMU DEV, Bluehost and similar) — getting every site off it safely, then
  cancelling. Use when asked to "shut down <host>", "close the <host> server", "get all the sites
  off <host>", "cancel <host>", or to plan a hosting retirement under the subscription-removal epic.
  Names the order of work, the workflow to use for each kind of site, and the mistakes that have
  already cost a night.
---

# Host shutdown (getting every site off a legacy host)

A host is only safe to cancel when every site on it is either **live elsewhere with parity** or
**deliberately retired with Clarke's yes**, and a **final backup is in OneDrive**. Work in this
order. Every cancel, delete, live DNS cutover or billing change needs Clarke's own yes.

## 1. Inventory what actually lives on the host

- List accounts from the host panel (WHM `json-api/listaccts`; cPanel; vendor dashboard).
- For every domain, check **live DNS** (DoH), not the curated sheet: `sites-list/sites_list.csv`
  lags. A domain whose apex no longer points at the host does not depend on it.
- Classify each domain: charity site · FFC/Moyer site · redirect-only · email-only · dead.
- Record who controls DNS (FFC Cloudflare, the CM account, a charity's own account, registrar).
- Record mail: if MX points at the host, mail moves too (M365, Google, or Cloudflare Email Routing
  via workflow 127).
- "Make sure the site is really hosted on the server not just that a copy of the site is on the
  server" (Clarke, 2026-12-05): a domain counts only if live DNS points there **and** the panel
  shows recent traffic (WHM `showbw`). Copies with zero traffic are backed up, not migrated.
- Do the sites whose DNS FFC controls first ("What on this server do we have domain control of and
  those should be the priority"); sites where the charity holds DNS come after.
- Fix every wrong `sites-list/sites_list.csv` row you find, in a data PR, as you go.
- From a cloud sandbox, DoH and many charity hosts are blocked: use workflow **121** (ungated) for
  live DNS and **109** for zone records rather than concluding a site is down.

## 2. Final backups first (Clarke's rule)

"Get a final backup … and store it in OneDrive first before final deletion." For cPanel/WHM: create
a full backup per account on the server, download each one (WHM `create_user_session`, then
`goto_uri=/download?skipencode=1&file=/home/<user>/<file>`, **one browser tab per download**,
because several downloads started in one tab can cancel each other), then copy them to
`C:\Users\clark\OneDrive - Free For Charity\1-Backups\<Host>\` on CBM_Surface. **Verify every file's
size against the server listing, and `cmp` each OneDrive copy against the download**, before you
call it done. Keep the backups even after the copies go live.

Copying multi-GB files on the PC: a plain `cp` through the device shell silently corrupted two files
on 2026-12-06, and background (`nohup`) jobs die when the call that started them ends. Copy in
chunks (`dd` with `iflag=skip_bytes,fullblock oflag=seek_bytes`, a few hundred MB to 1 GiB per call)
and `cmp` the result. Several cPanel logins open at once in one browser collide (one cookie per
host), and Chrome blocks a second programmatic download in the same tab: one tab per file.

## 3. Move each site with the right pipeline

Use the decision table in the
[`wordpress-to-pages-migration` skill, section 0](../wordpress-to-pages-migration/SKILL.md). In
short: **702 faithful clone** for a live WordPress/Divi site, 705 for its page inventory, 706 only
when a clone can't render, 111 for redirect-only domains.

**Do not assume an existing `FFC-EX-<domain>` repo is a copy.** Most repos from the 2026-05 wave are
template scaffolds (`docs/ffc-ex-clone-fidelity-audit.md`). Regenerate them with 702 (`force=true`),
which opens a draft PR; it never touches the default branch. Dispatch 702 from `main`: the fixes it
needed for 2026-05 repos and Divi sites landed in #1896, so the feature-branch ref some notes still
name is obsolete.

No repo yet? Create it with workflow **720** yourself; never ask Clarke to make a repo by hand. On
2026-12-06 two 720 runs created their repos but failed at the Pages custom-domain step ("Invalid
cname"), so check Pages settings after a 720 run.

Stub sites (workflow 732) need `public/CNAME` (plus `security.txt` and `siteConfig.url`) committed
**before** a 120 cutover: 120 skips the CNAME on a stub that lacks it but still flips DNS
(FFC-WHM-01 retirement, 2026-12-06).

## 4. Parity review, then cutover

Show Clarke each site side by side with the old one: every page, images, embeds (YouTube!), links,
no call back to WordPress (`scripts/verify-no-legacy.mjs`). FFC adds only the footer, the six policy
pages and cookie consent. Only after his yes: 121 preflight → 120 cutover (gated). **A READY from
121 means the plumbing works, not that the site is right.** Keep the old site reachable until parity
is confirmed live.

## 5. Cancel

After every site is live or retired and the backups are verified: present the plan's cost and
renewal date, and get Clarke's explicit yes before cancelling. Then revert any temporary changes
(raised disk quotas) and delete server-side backup files only with his word.

## Lessons from 2026-12-06 (HostPapa)

- Four sites were cut over on a 121 READY and reverted the same night: the repos were redesigns that
  lost design, pages and a YouTube embed. The fidelity audit had already said so in June.
- The faithful pipeline (702) existed the whole time; the agent found 120/121/706 first because they
  are what the cutover docs name. Start at this skill, not at a workflow search.
- Cloudflare dashboard API **writes** from page JS get a WAF 403; do writes in the dashboard UI (or
  a workflow). Reads with `X-Cross-Site-Security: dash` work.
- Cloudflare Email Routing to a Gmail needs the destination to click a verification email before the
  catch-all can forward. Ask early.
- Track the work on the host's issue under epic #1852 (subscription removal).
