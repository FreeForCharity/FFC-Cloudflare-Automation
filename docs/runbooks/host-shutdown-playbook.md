# Host shutdown playbook (one page)

The checklist for retiring a hosting account FFC pays for. The reasoning behind each step is in the
[`host-shutdown` skill](../../.claude/skills/host-shutdown/SKILL.md) and in the ledger section "Host
shutdowns and site migrations" (`docs/lessons-ledger.md`, L380 onward). Every cancel, delete, live
DNS change and billing change needs Clarke's own yes.

**A live domain means the site is in use.** If its DNS answers, treat the site as in use until its
new home is proven. If Cloudflare hides the host and you can't tell, it is in use: don't delete it.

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
- [ ] For each domain: is it live, and where is it served from? The host's own address or traffic in
      its panel proves it is here. A Cloudflare address, no traffic or an error page does not prove
      it isn't.
- [ ] Domain behind Cloudflare: 109 shows the real address when the zone is ours. When it is the
      charity's, open a made-up address on the live domain and look for it in the old host's access
      log, or ask the owner for a DNS export (`host-shutdown` skill, section 1). Can't tell? It is
      in use.
- [ ] A site is on GitHub only if the apex resolves to Pages **and** the response carries
      `x-github-request-id`. Staging records and repo settings prove nothing. From the cloud, read
      DNS with workflows 121 and 109.
- [ ] Record who holds DNS: FFC Cloudflare (do these first), the CM account, a charity's own account
      (cutover is a dashboard edit in Clarke's browser), or a registrar.
- [ ] Record mail: MX on the host, **or no MX at all** (mail then lands in a host mailbox). Plan
      Email Routing (workflow 127) and get the destination's verification click early.
- [ ] Run redirect forensics (workflow 126): a redirect living on the old origin dies with it.
- [ ] Look inside each account for other live sites (addon domains, Softaculous list, extra
      `wp-config.php` folders), and mark sites that need PHP or a database: those don't go to Pages.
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

## 4. Compare, switch and check each site

- [ ] One session per site, working through the
      [`ffc-cutover` skill](../../.claude/skills/ffc-cutover/SKILL.md) from top to bottom. That is
      the only per-site checklist; this page doesn't repeat it.
- [ ] Shared faults (footer, template, 702) have one owner. A fault found on one site is checked on
      every other copy the same day.
- [ ] Clarke picks sites **one by one** after seeing the finished comparison.
- [ ] After **each** switch, before the next: tracker stage and sites list row updated, and the
      site's lessons written into `ffc-cutover` and the ledger the same day. A fault that was
      already listed there gets an issue for a workflow check.
- [ ] For broad or destructive steps, ask Clarke for one written line naming the action and every
      target; a card tap or a relayed yes is not accepted by the safety check.

## 5. Before the account goes

- [ ] Every site **inside** each account has moved, addon domains and hidden installs included.
- [ ] Media, drafts and unlisted pages that no copy shows are saved and listed, and someone has
      decided which of them to keep.
- [ ] Nobody's email or anything else is billed through the old account; ask the charity.
- [ ] No DNS record anywhere still names the host's IP, and no domain still uses its nameservers.

## 6. Cancel and record

- [ ] Every site is live with parity or retired with Clarke's yes, and every backup is verified.
- [ ] One proof pack per site before its old copy is deleted: live DNS, who serves it now and how
      that was proven, what visitors see today and where it loads from afterward, pages and media,
      mail host, backup date against last change, recent mail and tickets.
- [ ] The delete request names every domain, and no tracker disagrees with the live check.
- [ ] Right after any delete, plan change or server move, and again two days later: every domain
      that was ever on the host opens at its bare and `www` address over https.
- [ ] The host listed again on the last day; anything new since the inventory has a backup.
- [ ] Last day for each yes worked back from the renewal date; portal sign-in arranged before it.
- [ ] Present service id, IP, price and renewal date; cancel only on Clarke's explicit yes.
- [ ] Revert temporary changes (quotas, test workflows). Delete server-side backups only on his
      word.
- [ ] Update the host entry and site stages in `sites-list/host_shutdown.json` (no prices or email
      addresses: the file is public) and the private tracker. New lessons were already added the day
      they were found (`ffc-cutover`, "A new lesson goes in the same day"); check none is missing.
