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

Tick through
[`docs/runbooks/host-shutdown-playbook.md`](../../../docs/runbooks/host-shutdown-playbook.md) as you
go; the reasons behind each step are ledger rows L380 onward in `docs/lessons-ledger.md`. Before
acting on a site, check its owning thread in `sites-list/host_shutdown.json` and identify the vendor
service by **id and IP**, never by name (InterServer "RS ONE" is not the sheet's "RS1").

## 1. Inventory what actually lives on the host

**Before any copy is built, make one table for the whole host:** domain, registrar and expiry, live
nameservers, whose account holds the zone, where the mail lands, and how the live site behaves today
(which pages fail, since when). On Krystal eight copies were finished before anyone saw that none of
the domains was in FFC's Cloudflare and two had DNS and mail on the server itself (L472). Ask the
charity in the same pass whether it has another site or a DNS plan of its own, and invite the owner
to the zone (122) early (L479).

- List accounts from the host panel (WHM `json-api/listaccts`; cPanel; vendor dashboard).
- For every domain, check **live DNS** (DoH), not the curated sheet: `sites-list/sites_list.csv`
  lags. A domain whose apex no longer points at the host does not depend on it.
- Classify each domain: charity site · FFC/Moyer site · redirect-only · email-only · dead.
- Record who controls DNS (FFC Cloudflare, the CM account, a charity's own account, registrar).
- Record mail: if MX points at the host, mail moves too (M365, Google, or Cloudflare Email Routing
  via workflow 127). **A domain with no MX at all also gets its mail on the host**, in a real
  mailbox (armstrongaces' did). Email Routing to a Gmail only forwards after someone clicks
  Cloudflare's verification email, so ask early.
- Count a site as hosted here only if its apex resolves here **and** the panel shows traffic this
  month (WHM `showbw`, DirectAdmin `CMD_API_SHOW_USER_DOMAINS`). A file copy with no traffic needs a
  backup, not a migration.
- "Already on GitHub?" means the apex resolves to Pages and the response carries
  `x-github-request-id`. A `staging.` record or the repo's custom-domain setting proves nothing. The
  cloud sandbox cannot do DNS-over-HTTPS; read DNS with workflows 121 and 109.
- Zones in a charity's own Cloudflare account are invisible to every workflow (109 says "token not
  found for zone"); their cutover is a dashboard edit in Clarke's browser. Do FFC-controlled DNS
  first (Clarke's priority).
- Run workflow 126 on each domain: a redirect that lives on the old origin dies with it.
- Fix every wrong `sites-list/sites_list.csv` row you find, in a data PR, as you go.

## 2. Final backups first (Clarke's rule)

"Get a final backup … and store it in OneDrive first before final deletion." For cPanel/WHM: create
a full backup per account on the server, download each one (WHM `create_user_session`, then
`goto_uri=/download?skipencode=1&file=/home/<user>/<file>`, **one browser tab per download**,
because several downloads started in one tab can cancel each other), then copy them to
`1-Backups\<Host>\` in the Free For Charity OneDrive on Clarke's PC. **Verify every file's size
against the server listing** before you call it done. Keep the backups even after the copies go
live.

- **Size is not integrity.** A 9.8 GB copy into OneDrive matched in size and was corrupt. Copy in
  chunks of 1 GiB or less (`dd` ranges) and `cmp` every file against the download, or keep a sha256
  manifest. Device-shell `nohup` jobs die when the call returns, so keep each call to one chunk.
- Chrome blocks a second programmatic download from the same site until Clarke chooses "Always
  allow" for it; ask at the start and check the first file arrived. One panel session at a time.
- If a full backup stalls (quota, placeholder file), stream the home directory and each database
  dump instead of waiting. Ask Clarke to keep the PC awake for overnight downloads; a sleeping PC
  takes the device session offline with no error.

## 3. Move each site with the right pipeline

Use the decision table in the
[`wordpress-to-pages-migration` skill, section 0](../wordpress-to-pages-migration/SKILL.md). In
short: **702 faithful clone** for a live WordPress/Divi site, 705 for its page inventory, 706 only
when a clone can't render, 111 for redirect-only domains.

Classify the repo before dispatching: a Next app, a **plain static mirror** (July 2026 repos with
`index.html` at the root and no `package.json`; seed them from FFC-IN-Footer_Only_Template through a
PR first, or 702 fails at `npm ci` after the gate tap), or a scaffold. After seeding, fill the site
config and both `security.txt` files from the WHMCS application, unknowns marked pending.

When 702 was just fixed, prove **one site end to end** before fanning out (an ungated, secret-less
test workflow on your branch can run clone, build and the gate without spending taps). Before asking
for a tap, check the run's `head_sha` holds the fix, and relay every run link with its domain, read
from the API. If a run fails only at `gh pr create` (GraphQL limit) after pushing its branch, open
the draft PR by REST rather than rerun. Dispatch in small waves: 49 queued runs saturated the
runners on 2026-12-06.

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
pages and cookie consent. Before you ask for that yes, finish the pre-cutover list in
[section 0 of the migration skill](../wordpress-to-pages-migration/SKILL.md): every script
interpreted, forms and donations settled, the published preview scrolled in a real browser. Only
after his yes: 121 preflight → 120 cutover (gated). **A READY from 121 means the plumbing works, not
that the site is right.** Keep the old site reachable until parity is confirmed live.

**Order for each cutover** (each step was missed at least once in December, L465-L468, L481):

1. List 120's queued and waiting runs. It runs one at a time and a third dispatch cancels the
   second.
2. Merge the repo's cutover PR (`public/CNAME`, site URL, both `security.txt` files) and wait for
   its deploy to go green. **120 does not create a missing `public/CNAME`; it skips it and still
   moves DNS** (#2029).
3. Dispatch 120, and tell Clarke before the first tap that there are three gates. Stay on the run
   and hand him the last `github-prod` gate the moment it appears: the site shows a GitHub 404 from
   the DNS change until that job binds the domain, so never leave between the two.
4. Follow the `pages-custom-domain-https` skill until all four URLs pass, and open one inner page
   and its scripts, not only the home page.
5. Do the capture step below before starting the next site.

Read each 120 run's Pages binding step by name: the run ends red whenever an advisory smoke test
fails, so a red run does not tell you the binding failed, and a red binding hides among the others.
Before switching nameservers, export the old authoritative zone and diff it against the new one (MX,
www, SPF); then verify with the nameservers the registry delegates to, not the zone export. A revert
undoes three things: the DNS record, the repo's `CNAME` file and the Pages binding. After a server
is deleted, sweep every zone for its IP in A and SPF records (L454-L458).

## 5. Cancel

After every site is live or retired and the backups are verified: present the plan's cost and
renewal date, and get Clarke's explicit yes before cancelling. Then revert any temporary changes
(raised disk quotas) and delete server-side backup files only with his word.

## 6. Capture after every cutover, before the next one

Do this per site, in the same session, even when nothing went wrong:

1. Set the site's stage in `sites-list/host_shutdown.json` and fix its `sites-list/sites_list.csv`
   row. On 2026-12-22 two sites that had been live for days still read "todo", and 13 moved sites
   were still listed under Hostinger (#2081).
2. Write down what had to be fixed by hand. For each item, search the ledger first. **New:** add a
   row and the step to the skill that would have prevented it. **Already there:** it was missed
   again, so file an issue for a check in the workflow rather than adding words (L465).
3. If the fix belongs in the template or 702, search the fleet for the old version and list the
   repos still carrying it (L467).
4. Tell the owner, on a draft Clarke approves: the live link, <https://ffcadmin.org/site-owner/> and
   the repo's "Manage this site" link. Changes go through the repo, not by email. Check each thing
   the message names is really on the live site.

## Lessons from 2026-12-13 to 12-22 (Hostinger, InterServer, Krystal, single sites)

- A new zone can come up empty and still report success (110, twice). Compare it with the old
  nameservers name by name before they change; load the old zone file with 128 (L474).
- MX and SPF records do not prove an address works. Resolve the mail server's name, and prefer the
  address the old form really delivered to (L473).
- 102 with its defaults moves live nameservers and applies Microsoft 365 mail records. It is not a
  record-keeping step (L475).
- Email or other services may be billed through the old host. Ask before the charity closes the
  account.
- List the media library before deleting the old copy; files no page links to are not in the copy
  (L480).

## Lessons from 2026-12-06 (HostPapa, Krystal, Hostinger, InterServer)

- Four sites were cut over on a 121 READY and reverted the same night: the repos were redesigns that
  lost design, pages and a YouTube embed. The fidelity audit had already said so in June.
- The faithful pipeline (702) existed the whole time; the agent found 120/121/706 first because they
  are what the cutover docs name. Start at this skill, not at a workflow search.
- Cloudflare dashboard API **writes** from page JS get a WAF 403; do writes in the dashboard UI (or
  a workflow). Reads with `X-Cross-Site-Security: dash` work.
- Cloudflare Email Routing to a Gmail needs the destination to click a verification email before the
  catch-all can forward. Ask early.
- Track the work on the host's issue under epic #1852 (subscription removal).
- A self-contained gate passed a one-page copy that was the host's bot challenge (cvrs, Imunify360
  "One moment, please..."). Compare the copy's page count and titles with the live inventory.
- When `verify-no-legacy` blocks a copy, fix capture (fonts, images, Cloudflare email protection);
  never loosen the gate.
- Ask Clarke per site, with a line of context each, not for a batch. For broad or destructive steps
  the safety check wants his own written line naming the action and targets; a card tap or a relayed
  yes is refused.
- Match a site to WHMCS by domain, organization name, contact email, phone and the client's other
  services; an exact-domain match listed wonderseedstudios.org as "no client" when it was a client
  under the charity's name.
- Re-read live state right before you report it, and timestamp it; a gate list 20 minutes old was
  wrong twice that night.
- Anything this public repo's workflows print or upload is public: no names, emails, phone numbers,
  visitor IPs or prices. Raw dumps go to project files.
- InterServer auto-login lands on an empty DirectAdmin form until Clarke resets the panel password
  on the package page.
