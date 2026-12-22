# Host shutdown playbook (one page)

The checklist for retiring a hosting account FFC pays for. The reasoning behind each step is in the
[`host-shutdown` skill](../../.claude/skills/host-shutdown/SKILL.md) and in the ledger section "Host
shutdowns and site migrations" (`docs/lessons-ledger.md`, L380 onward). Every cancel, delete, live
DNS change and billing change needs Clarke's own yes.

## Before you start

- [ ] Read the `host-shutdown` skill and section 0 of the `wordpress-to-pages-migration` skill. Do
      not start from a workflow search.
- [ ] Find the host's issue under epic #1852 and its entry in `sites-list/host_shutdown.json`. Check
      which thread owns each site, so two threads never work the same one.
- [ ] Identify the service by **vendor service id and IP**, never by name ("RS ONE" is not "RS1").
      Read price and renewal date from the vendor's billing page.

## 1. Inventory (from the host and live DNS, not the sheet)

- [ ] List accounts and domains from the panel (WHM `listaccts`, DirectAdmin, hPanel).
- [ ] **Before any copy is built**, one table for the whole host: domain, registrar and expiry, live
      nameservers, zone owner, where mail lands, and how the live site behaves today.
- [ ] In the same table: is FFC the registrar, does the registrar allow a nameserver change, is each
      mailbox really used and where does it forward, what platform serves the pages, and is the site
      hosted here or only monitored.
- [ ] Read the charity's WHMCS record, open tickets and recent mail before describing or writing.
- [ ] Ask each charity whether it has another site or a DNS plan of its own.
- [ ] When the old nameserver hides its zone, build the list of names from certificate logs, common
      names and the panel. Include the old host's DKIM and SPF if any subdomain stays there.
- [ ] For each domain: does the apex resolve to this host now, and does the panel show traffic this
      month? A file copy with no traffic is not a hosted site.
- [ ] A site is on GitHub only if the apex resolves to Pages **and** the response carries
      `x-github-request-id`. Staging records and repo settings prove nothing. From the cloud, read
      DNS with workflows 121 and 109.
- [ ] Record who holds DNS: FFC Cloudflare (do these first), the CM account, a charity's own account
      (cutover is a dashboard edit in Clarke's browser), or a registrar.
- [ ] Record mail: MX on the host, **or no MX at all** (mail then lands in a host mailbox). Plan
      Email Routing (workflow 127) and get the destination's verification click early.
- [ ] Run redirect forensics (workflow 126): a redirect living on the old origin dies with it.
- [ ] Fix wrong `sites-list/sites_list.csv` rows in a small data PR.

## 2. Final backups (before anything is deleted)

- [ ] Full backup per account on the server. If it does not start within minutes (quota, stalled
      placeholder), stream the home directory plus each database dump instead.
- [ ] Ask Clarke up front to allow multiple downloads for the panel's site in Chrome, and to keep
      the PC awake and plugged in if the work runs overnight.
- [ ] One browser tab per download and one panel session at a time. Check the first file arrived
      before queueing the rest.
- [ ] Copy into `1-Backups\<Host>\` in the Free For Charity OneDrive, in chunks of 1 GiB or less,
      and verify **every byte** with `cmp` (or a sha256 manifest). A matching size is not proof.
- [ ] Keep a manifest of verified files, so a resumed session skips them.
- [ ] The right cloud account is signed in and uploading, and every site on the list has a verified
      file or a named reason. Write down the date of each backup's contents.
- [ ] Site builders: also contacts, orders, form answers, traffic history and deleted pages' text.
- [ ] No archive left in an old web folder, and a plan for removing scratch copies.

## 3. Faithful copy per site

- [ ] Pick the pipeline from the decision table: **702** for a live WordPress/Divi site; 705 for the
      page inventory; 706 only when a clone cannot render; 111 for redirect-only domains.
- [ ] Classify the target repo first: Next app, plain static mirror (seed it from
      FFC-IN-Footer_Only_Template through a PR before 702), or template scaffold. An existing repo
      is never assumed to be a copy.
- [ ] If the pipeline was just fixed: prove **one site end to end** (an ungated, secret-less test
      workflow on your branch is fine), then dispatch in small waves.
- [ ] Before asking for a gate tap, check the run's `head_sha` is the commit with the fix. Cancel
      and redispatch stale runs yourself.
- [ ] Relay run links with the domain beside them, read from the API by `display_title`.
- [ ] If a run fails only at a GraphQL step after its push, open the draft PR through REST instead
      of rerunning.
- [ ] Walled, WAF-blocked or bot-challenged sites: build from the verified backup rendered locally.

## 4. Parity review with Clarke

- [ ] The [site copy review checklist](site-copy-review-checklist.md) has been worked through on the
      published preview until one whole round found nothing.
- [ ] Every page in the live inventory is in the copy, with the same text (a one-page copy of a
      multi-page site is a failed capture, often a bot challenge).
- [ ] Same design, images, embeds (YouTube, maps), links; compare each page visually (Divi
      animations, lazy page-builder CSS and fonts hide content from a link check).
- [ ] `scripts/verify-no-legacy.mjs` passes. When it fails, fix capture, never the guard.
- [ ] Only FFC additions: footer ("Supported by Free For Charity"), six policy pages, cookie notice.
      Site config and `security.txt` filled from the WHMCS application; unknowns marked pending.
- [ ] Every script on the copy listed and interpreted: keep, replace or remove (Clarke, 2026-12-20).
- [ ] Forms, logins and password walls listed with a proposed replacement, each on a decision card.
      Donation forms checked for test mode or live donors; `donationScope` set if there are none.
- [ ] The published preview scrolled top to bottom in a real browser, desktop and phone width, with
      every menu, form, map and embed clicked.
- [ ] Tax status looked up today (exempt list and revocation list) before the copy states it.
- [ ] No FFC analytics, icons, share card, 404 page or placeholder text left; no spam in the config.
- [ ] Clarke picks sites **one by one** after seeing the side by side.

## 5. Cutover (gated)

- [ ] Each target repo has `public/CNAME`, `security.txt` and the site URL committed on main, and
      that deploy is green. **120 skips a missing `public/CNAME` and still moves DNS** (#2029).
- [ ] The repo's smoke test matches the template and has passed once on the preview.
- [ ] The repo is named exactly `FFC-EX-<domain>`; 120 finds it by that name.
- [ ] The copy was published and reviewed first; this yes is for DNS only, and shows both addresses.
- [ ] No other 120 run is queued or waiting; a third dispatch cancels the second.
- [ ] 121 preflight, then 120 cutover. A READY is plumbing only.
- [ ] For broad or destructive steps, ask Clarke for one written line naming the action and every
      target; a card tap or a relayed yes is not accepted by the safety check.
- [ ] Stay on the run through all three gates. The site is a 404 from the DNS change until the last
      gate is approved.
- [ ] Follow the `pages-custom-domain-https` skill until all four URLs pass; load one inner page.
- [ ] Keep the old site reachable until the new one is confirmed live.
- [ ] **Capture, before the next site:** tracker stage and sites list row updated; every hand fix
      either added to the ledger and a skill, or, if it was already there, filed as an issue for a
      workflow check; the owner told, on a draft Clarke approves.

## 6. Cancel and record

- [ ] Every site is live with parity or retired with Clarke's yes, and every backup is verified.
- [ ] One proof pack per site before its old copy is deleted: live DNS, who serves it now, pages and
      media, mail host, backup date against last change, recent mail and tickets.
- [ ] The host listed again on the last day; anything new since the inventory has a backup.
- [ ] Last day for each yes worked back from the renewal date; portal sign-in arranged before it.
- [ ] Present service id, IP, price and renewal date; cancel only on Clarke's explicit yes.
- [ ] List each site's media library and have someone decide on files no page links to, before the
      old copy is deleted.
- [ ] Ask whether the charity's email or anything else is billed through the old account.
- [ ] Revert temporary changes (quotas, test workflows). Delete server-side backups only on his
      word.
- [ ] Update the host entry and site stages in `sites-list/host_shutdown.json` (no prices or email
      addresses: the file is public) and the private tracker; write any new lesson into the skill
      and the ledger before you finish.
