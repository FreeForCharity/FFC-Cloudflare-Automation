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

**A live domain means the site is in use.** If the domain's DNS answers, treat its site on the old
host as in use until its new home is proven. An error page, no traffic, a tracker note or an address
that isn't the host's does not prove a site unused. If Cloudflare or another proxy hides the host
and you can't tell where the site runs, it is in use: don't delete it. (Clarke, 2026-12-26: "There
is not such thing as an unused site with a live domain." L535)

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

Put these in the same table; each was found late at least once:

- **Registrar control.** If FFC is the registrar, FFC can stage a zone and move the nameservers; do
  not call it the charity's job. Wix does not allow a nameserver change, so that domain transfers
  first (`docs/wix-domain-migration.md`). A recent registrar change blocks a transfer for about 60
  days, not a nameserver change (L492).
- **Mail in use?** Ask the owner whether each mailbox is used and where it forwards. Forwarding
  addresses are not in public DNS, and an MX pointing at the website dies with the move (L493).
- **Platform and features.** Name what really serves the pages, and list each feature as static,
  static with a scheduled job, or needs an outside service (L508).
- **Hosted or only monitored?** A management hub lists sites it does not host. Name what replaces
  its updates, uptime checks and backups for each site (L505).
- **The charity itself.** WHMCS record, open tickets, recent mail and tax status, before you say
  what the site should be or write to the owner. A site that is down gets a message to its contact
  in the same pass (L510).
- **Hacked account?** Then every site on it is exposed, and the live home page may be the attacker's
  (L506).

- List accounts from the host panel (WHM `json-api/listaccts`; cPanel; vendor dashboard).
- For every domain, check **live DNS** (DoH), not the curated sheet: `sites-list/sites_list.csv`
  lags. The host's own address in DNS proves the site is there. Another address does not prove it
  left: a Cloudflare address belongs to the proxy and says nothing about the host. Use "Find the
  real host behind Cloudflare" below.
- Classify each domain: charity site · FFC/Moyer site · redirect-only · email-only · dead.
- Record who controls DNS (FFC Cloudflare, the CM account, a charity's own account, registrar).
- Record mail: if MX points at the host, mail moves too (M365, Google, or Cloudflare Email Routing
  via workflow 127). **A domain with no MX at all also gets its mail on the host**, in a real
  mailbox (armstrongaces' did). Email Routing to a Gmail only forwards after someone clicks
  Cloudflare's verification email, so ask early.
- Traffic in the panel (WHM `showbw`, DirectAdmin `CMD_API_SHOW_USER_DOMAINS`) proves a site is used
  here. No traffic proves nothing while the domain is live. Only a copy whose domain is proven to be
  served from somewhere else needs a backup and not a migration.
- "Already on GitHub?" means the apex resolves to Pages and the response carries
  `x-github-request-id`. A `staging.` record or the repo's custom-domain setting proves nothing. The
  cloud sandbox cannot do DNS-over-HTTPS; read DNS with workflows 121 and 109.
- Zones in a charity's own Cloudflare account are invisible to every workflow (109 says "token not
  found for zone"); their cutover is a dashboard edit in Clarke's browser. Do FFC-controlled DNS
  first (Clarke's priority).
- Run workflow 126 on each domain: a redirect that lives on the old origin dies with it.
- Fix every wrong `sites-list/sites_list.csv` row you find, in a data PR, as you go.
- **Look for sites hiding inside another account**: addon domains, WHM's plus sign beside an
  account, the Softaculous installs list, and folders with their own `wp-config.php`. On HostPapa
  one account held three live sites and another held a second charity's.
- **A site that needs PHP or a database does not go to Pages** (logins, bookings, custom apps). It
  moves to hosting its owner controls; decide that before anyone copies it.
- **If the host's nameservers serve the domain, the DNS ends with the plan.** Move the zone first.
- Check every domain's registry expiry date against the shutdown date.

### Find the real host behind Cloudflare

On 2026-12-13 a church's live site was deleted from Hostinger as unused. Its domain sat in the
church's own Cloudflare, so public DNS showed only Cloudflare's addresses, and nobody stopped when
the tracker still said Hostinger. The domain showed an error until 2026-12-26 (L535). Work down this
list and write what you found in the host table.

1. **Whose Cloudflare is it?** Run 109 for the domain. If it exports the zone, the zone is one we
   can read. If it says "token not found for zone", it is in someone else's account.
2. **Our zone:** the apex and `www` records in that export hold the real address, also when
   `proxied` is true. Run 126 too, because a redirect or a rule can send visitors elsewhere.
3. **The charity's own zone:** public DNS can't show the host, so use the old host's own log. Open a
   made-up address on the live domain, such as `/ffc-check-` and today's date and a few random
   letters, then look for it in the site's access log in the host's panel. If it is there, the
   domain is served from this host. If it is not, that proves nothing by itself: a cache, a firewall
   or a slow log can hide it.
4. **Ask the owner** for a DNS export or a picture of the records (Cloudflare: DNS, Records). It
   settles it. Ask who set the account up if they don't know.
5. **Look for the new home, not for the absence of the old one.** GitHub Pages answers with
   `x-github-request-id` through Cloudflare too. Another host has to be named by its headers, its
   panel or the owner. A copy on the old host that looks the same as the live site is no proof
   either way.

**If you still can't tell, the site is in use.** Keep it, say which question is open and who can
answer it, and leave it out of every delete request.

## 2. Final backups first (Clarke's rule)

"Get a final backup … and store it in OneDrive first before final deletion." For cPanel/WHM: create
a full backup per account on the server, download each one (WHM `create_user_session`, then
`goto_uri=/download?skipencode=1&file=/home/<user>/<file>`, **one browser tab per download**,
because several downloads started in one tab can cancel each other), then copy them to
`1-Backups\<Host>\` in the Free For Charity OneDrive on Clarke's PC. **Verify every file's size
against the server listing** before you call it done. Keep the backups even after the copies go
live.

Before anything is deleted, save what a copy of the public pages misses: media nobody links to,
unlisted pages, and drafts. List what was saved, and what could not be seen, in the site's repo or
the archive.

- **A broken staging install can print its PHP source, database password included.** Test an old
  staging address with a harmless file such as `wp-includes/version.php`. If the code shows as text,
  remove its DNS record once its content is saved, and tell Clarke that the password was exposed.

- **Size is not integrity.** A 9.8 GB copy into OneDrive matched in size and was corrupt. Copy in
  chunks of 1 GiB or less (`dd` ranges) and `cmp` every file against the download, or keep a sha256
  manifest. Device-shell `nohup` jobs die when the call returns, so keep each call to one chunk.
- Chrome blocks a second programmatic download from the same site until Clarke chooses "Always
  allow" for it; ask at the start and check the first file arrived. One panel session at a time.
- **A synced folder is not a backup until it has uploaded.** Check that the right account is signed
  in and syncing, and that the disk has room, before the first download (L500). Count the backups
  that arrived against the full site list (L501).
- **Name a backup by the date of its contents.** Take it again before any move or delete when the
  site has changed since (L499). A site builder account also holds contacts, orders, form answers
  and traffic history (L502). Never leave an archive in the old site's web folder.
- If a full backup stalls (quota, placeholder file), stream the home directory and each database
  dump instead of waiting. Ask Clarke to keep the PC awake for overnight downloads; a sleeping PC
  takes the device session offline with no error.

## 3. Move each site with the right pipeline

Before you dispatch 702 over an existing repo, compare its main with the live site: it may already
hold the better copy, and a re-run drops fixes made by hand (L512).

Use the decision table in the
[`wordpress-to-pages-migration` skill, section 0](../wordpress-to-pages-migration/SKILL.md). In
short: **702 faithful clone** for a live WordPress/Divi site, 705 for its page inventory, 706 only
when a clone can't render, and for redirect-only domains the four steps in
[`docs/redirect-rules.md`](../../../docs/redirect-rules.md).

Classify the repo before dispatching: a Next app, a **plain static mirror** (July 2026 repos with
`index.html` at the root and no `package.json`; 702 finds these before its gate and seeds them from
FFC-IN-Footer_Only_Template itself), or a scaffold. After seeding, fill the site config and both
`security.txt` files from the WHMCS application, unknowns marked pending.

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

For a **copy** of a live site, pass 720 `EnablePages=true` and `PagesDomainType=github-default`.
With `EnablePages=true` alone it binds the naked domain, and then the default URL redirects to the
old host and nobody can see the copy.

Stub sites (workflow 732), which have no `skip_cname` step, need `public/CNAME` (plus `security.txt`
and `siteConfig.url`) committed **before** a 120 cutover: 120 skips the CNAME on a stub that lacks
it but still flips DNS (FFC-WHM-01 retirement, 2026-12-06).

## 4. Each site: compare, switch, check

**Every site goes through the [`ffc-cutover` skill](../ffc-cutover/SKILL.md), start to finish.** It
holds Clarke's rules, the comparison table, the faults earlier moves shipped, the order of the
switch and the checks afterwards. Give each site's session that skill by name. In short: the copy is
published on its GitHub Pages default URL (no staging address), every page is opened beside the live
naked domain in a real browser, a second fresh round finds nothing, Clarke says yes to that site,
then 121 → 120. **A READY from 121 means the plumbing works, not that the site is right.** Keep the
old site reachable until parity is confirmed live.

For the host as a whole:

- Never end an account until every site in it has moved, not only the one it is named after.
- Site sessions run side by side, so give one session the shared parts (footer standard, template,
  702 fixes). A fault seen on one site is checked on all of them the same day.
- A fix made in 702 or the template doesn't reach copies made before it. List those copies and
  re-check them.

Read the log of each 120 run's Pages binding step: a failed bind prints only a warning and the step
stays green, while the run ends red whenever an advisory smoke test fails. Before switching
nameservers, export the old authoritative zone, make ours with 110, load it with 105's `records`
list, one short line each (105 cuts some DKIM and SPF values in a pasted zone file) and compare
every name, and switch DNSSEC off at the registrar a day before; then verify with the nameservers
the registry delegates to, not the zone export. A revert undoes three things: the DNS record, the
repo's `CNAME` file and the Pages binding. After a server is deleted, sweep every zone for its IP in
A and SPF records (L454-L458).

When the DNS also changes provider, move the nameservers first with every record still pointing at
the old host, and the website on another day. When the old nameserver hides its list, collect the
names from certificate logs. Keep the old provider's records complete as the way back, and set short
TTLs a day before (L486, L488-L490).

## 5. Cancel

**Before any site is deleted from the old host**, show Clarke a proof pack for that one site: live
DNS, who serves the domain now and how that was proven, what visitors see at the domain today and
where it will load from afterward, page and media comparison, mail host, backup date against the
site's last change, and recent mail and tickets. The request names every domain. "Old sites" or
"off-host sites" is not a request anyone can check (L535). Where the trackers and the live check
disagree, stop and settle it first. Agree how long the old copy stays as the fallback; not the same
day by default (L498).

**After any delete, plan change or server move**, open every domain that was ever on that host, at
its bare and `www` address, over https, right away and again two days later. A plan change can move
sites to a new address, and domains whose DNS is outside our control keep the old one (L536).

On the last day list the host again, because sites made after the first inventory have no backup
(L503). Plan the yeses backwards from the renewal date (L504).

After every site is live or retired and the backups are verified: present the plan's cost and
renewal date, and get Clarke's explicit yes before cancelling. Then revert any temporary changes
(raised disk quotas) and delete server-side backup files only with his word.

## 6. After every site's cutover, before the next one

The site's own lessons go into [`ffc-cutover`](../ffc-cutover/SKILL.md) the same day; its last
section says how. For the host, in the same session and even when nothing went wrong:

1. Set the site's stage in `sites-list/host_shutdown.json` and fix its `sites-list/sites_list.csv`
   row. On 2026-12-22 two sites that had been live for days still read "todo", and 13 moved sites
   were still listed under Hostinger (#2081).
2. Search the ledger for each thing that had to be fixed by hand. If it is already there, it was
   missed again, so file an issue for a check in the workflow rather than adding words (L465).
3. Ask whether the lesson would help another organization that moves sites. If yes, add it to the
   public skills too, as section 7 says.

## 7. Keep the public skills in step

FFC publishes a general version of these skills for other organizations in
[FFC-IN-Claude-Plugins](https://github.com/FreeForCharity/FFC-IN-Claude-Plugins) (plugin
`site-cutover`). That repo is public and holds no FFC workflow numbers, hosts, accounts, or names of
charities or people. **This repo is where a lesson is first written; the plugin is the general
form.**

- A lesson that would hold for anyone (a rule about DNS, backups, review or approval) goes in both.
  Write the plugin line first as a rule with no FFC detail; if that is impossible, it stays here.
- A lesson about our workflows, templates, vendors or approvals stays here only.
- Name the ledger rows in the plugin pull request's description, never in the skill text, and link
  that pull request from this one. Bump the plugin's version, or nobody gets the change.
- A correction that arrives in the public repo from someone else is checked here first, then added
  to the ledger with its link.

## Lessons from 2026-12-13 to 12-22 (Hostinger, InterServer, Krystal)

- A new zone can come up empty and still report success (110, twice). Compare it with the old
  nameservers name by name before they change; load them with 105's records list, or with 128, which
  now refuses a line it can't read whole (L474, L486).
- MX and SPF records do not prove an address works. Resolve the mail server's name, and prefer the
  address the old form really delivered to (L473).
- 102 with its defaults writes GitHub's addresses into a zone that holds none of the old records,
  and then moves the live nameservers to it: site and mail both stop. It is not a record-keeping
  step (L475).
- Email or other services may be billed through the old host. Ask before the charity closes the
  account.
- List the media library before deleting the old copy; files no page links to are not in the copy
  (L480).

## Host lessons from 2026-12-06 (HostPapa, Krystal, Hostinger, InterServer)

Lessons about one site's copy or switch belong in [`ffc-cutover`](../ffc-cutover/SKILL.md), which
also says how a new one gets there the same day. This list is for the host account itself.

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
