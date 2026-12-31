---
name: ffc-cutover
description: >-
  The checklist for ONE charity or business site from "a copy exists in an FFC-EX-<domain> repo" to
  "the domain is live on GitHub Pages and checked". Use before you compare a copy with its live
  site, call a copy matched or "cutover ready", clear or set a repo's Pages custom domain, open a
  CNAME or switch pull request, run workflow 120 or 121, or check a site after its switch. Also use
  for "copy and parity", "side by side", "cut over <domain>", "DNS cutover", "switch <domain>" and
  "move <domain> off HostPapa, Hostinger, InterServer or any other host". Holds Clarke's rules in
  his words, the comparison table, every fault earlier moves shipped with the check that catches it,
  the order of the switch, and how a new lesson gets back in here the same day.
---

# One site: from copy to live domain

> **Pre-deployment volunteer access interlock:** Before a production Pages custom-domain bind, CNAME switch, apex/www DNS or nameserver activation, confirm the dedicated pre-deployment volunteer team's repository association has been revoked and absence verified. This includes manual Settings/API and other workflows, not just 120. If verification fails, stop; do not activate. See the [activation-path register and lifecycle](../../../docs/predeployment-volunteer-access.md). Preview-only deployment is not cutover. The volunteer grant rollout remains disabled until every applicable route is reviewed, guarded and tested; this instruction does not authorize access or DNS changes.


This is the one home for per-site cutover lessons. Other files point here:

- Emptying and cancelling a whole host: [`host-shutdown`](../host-shutdown/SKILL.md).
- Making the copy in the first place:
  [`wordpress-to-pages-migration`](../wordpress-to-pages-migration/SKILL.md).
- The certificate and "Enforce HTTPS" after a switch:
  [`pages-custom-domain-https`](../pages-custom-domain-https/SKILL.md).

## Clarke's rules (his words)

1. "We don't do only code review we need to 'see' the site on the domain it uses."
2. "It should be side by side tested on the GitHub pages default URL before cutover." Not on a
   staging address, a local build or CI pictures.
3. "It does not matter about www we want the naked domain to be the primary and so work the
   comparison of the naked to the naked apex and then we can cut it over if you have actually fixed
   the site. Before you said that you were DNS cutover ready but all the videos and everything was
   broken. Focus on getting them parity between the live site and GitHub static then we can worry
   about DNS changes."
4. "For cutovers, any script must be fully looked at and interpreted to identify what we have to do
   on the static site."
5. Every footer gets the Free For Charity link and the edit link, and on the edit link's label:
   "Manage this site is better use that and make it the" canonical wording (Dec 22, 2026, 1:24 PM).
6. "Do the full DNS cutover and post deployment live chrome tab checks."

What they mean for you: no DNS, www or cutover question goes to Clarke until the comparison is done.
**"Ready" is a word for a finished table (step 3), never for green CI, a merged pull request or a
121 READY.** He picks the sites one at a time.

## Where to work

The cloud sandbox's shell can't open github.io, charity domains or a repo's Pages settings. Look at
sites with the session's own browser tool or in Clarke's Chrome. Run scripts that need the web
through a workflow; a runner can take pictures too. A blank area in a sandbox screenshot may be the
sandbox.

## Step 1. Get the copy where it can be seen

- [ ] Say what a merge would publish. In several repos `main` holds a redesign and the faithful copy
      sits in a draft pull request. The copy has to be on `main` before anything points at the repo.
- [ ] Settings → Pages has **no custom domain**. With one set, `freeforcharity.github.io/<repo>/`
      redirects away, usually to the live WordPress site, and you compare WordPress with itself. It
      gets set by default: 720 with `EnablePages=true` binds the naked domain unless you add
      `PagesDomainType=github-default` (without `EnablePages`, Pages is off), and 701 binds it when
      FFC holds the zone. **701 also moves the live DNS to GitHub there and then**, so never use 701
      or issue template 07 for a domain that has a live website.
- [ ] `public/CNAME` is absent too, unless the repo's `deploy.yml` takes its folder from the Pages
      setting. With the file there, most repos build for a domain root and the default URL loses its
      styles.
- [ ] Clearing a custom domain needs Clarke's yes; he removes it on his phone in the repo's Settings
      → Pages. First check that nothing live, `www` included, reaches Pages through it.
- [ ] Clearing it can open the name to **takeover**: see "Removing a staging name" below, and do
      that first.
- [ ] `deploy.yml` has no `static_site_generator: next` line. It breaks policy links now, and at the
      switch it leaves every style link pointing at the repo's folder: one site stood unstyled for
      three days after its switch.
- [ ] Open the default URL in a fresh browser. One that saw the old redirect keeps it; give people
      the address with `/index.html` on the end. GitHub's cache is about 10 minutes.

**Removing a staging name.** Any GitHub user may claim a name that still points at GitHub and that
no repo holds. So, in this order: save the `staging.` record with 109, **delete the staging record
first**, look at 109 again to see that it is gone, then clear the custom domain. 105 waits for
Clarke's approval, and it reports success even when it found nothing to delete, so give it every
field:

```bash
gh workflow run 105-manage-record.yml -f domain=<domain> -f record_type=CNAME -f record_name=staging \
  -f record_content=freeforcharity.github.io -f record_action=remove -f dry_run=false
```

**Claiming a domain** (GitHub calls it a verified domain) is the lasting protection. Workflow 129
does all of it but the two steps on GitHub's own page, which only an organization owner can do.
Neither of GitHub's APIs gives out the code for a claim (checked 2026-12-30).

1. List what is not claimed yet. No approval, no secret:

   ```bash
   gh workflow run 129-pages-domain-challenge.yml
   ```

2. Clarke enters each name from the run's "to claim" list at
   <https://github.com/organizations/FreeForCharity/settings/pages> and copies its code.
3. Run 129 with `domains` (one `<domain> <code>` per line) and `dry_run=false`. One approval covers
   the whole list.
4. Clarke presses Verify there for each name. **Only names from that list.** One under "Do not
   claim" may run from another GitHub account, and Verify takes that site down.
5. Confirm it. Green means GitHub counts every name as ours:

   ```bash
   gh workflow run 129-pages-domain-challenge.yml -f confirm="<domain> <domain>"
   ```

Leave the TXT record in DNS. A record in a charity's own DNS account is theirs to change.

Then run the script check (read-only, no gate, no approval). It finds the faults a script can find.
It can't say that two pages look alike:

```bash
gh workflow run 121-fleet-cutover-preflight.yml -f domains=<domain>   # read the job "Copy check"
node scripts/check-site-copy.mjs --domain=<domain>                    # the same, from a PC
```

A clean result never means "matches": it can't see a frozen calendar, a lost price or a dead search.

## Step 2. Read every script before you compare

List every `<script>` on the copy, inline and `src`. For each: what did it do on the live site, and
is it **kept** (works alone), **replaced** (its result written into the page, or a static version)
or **removed**? Put the table in the pull request. The WordPress server, its AJAX addresses and the
plugin settings behind these scripts are gone, so these break quietly:

- Lazy loaders (Smush, a3, lazysizes): the page holds placeholders until the script runs. Write the
  real picture into `src` (worked example: `scripts/unlazy-smush.py` in
  FFC-EX-letsdanceactivities.org, PR 39).
- Forms, newsletter sign-ups, logins and password walls. **Clarke chooses what replaces each one**,
  on a card, with your proposal. A form that opens an email app needs a fallback for people without
  one: the address, a copy button and what to do next.
- **A payment step hidden in a form.** On a form with a total, read the words around it ("if you
  prefer to pay by check") and look for a payment add-on. The copy must still say how to pay.
- Comments, sort menus, share buttons, sliders, pop-ups.
- **Raw shortcodes.** Search every page's visible text for `[name ...]`: one site went live with a
  bracketed code where its donate button should be.
- The old site's own cookie banner comes back on every page and covers ours. Take it out.
- **Search.** A rebuilt search is a new feature: try about 15 searches on both sides, an empty one,
  a quoted phrase and the title of every page among them, and compare the lists and their order. No
  page may turn up for every word.
- Menus: old scroll plugins stop a menu click and then do nothing. Click every menu item.
- **Click targets that exist only in a script** (Divi footer entries, picture tiles). On one live
  site they opened demo pictures and dialed a wrong number.
- Donation plugins (GiveWP and similar), even when the live one is only in test mode. Find out which
  it is, and whether anyone gives monthly through it: ending the old site ends those gifts, so the
  charity decides first (L468).
- **Where the old form's answers go today.** One had stored nothing for two years. Save what is
  there, and learn who really reads them, before you replace the form (L470).
- **A shop, a booking page or a member sign-in.** A copy looks right and can't take an order. Walk
  the live checkout without ordering, tell Clarke plainly what stops, and hold the switch until it
  is replaced or the owner agrees to close it. Orders and customer records live only in the
  WordPress database, so save them before the host closes, in private storage and never in a repo
  (L534).
- Trackers: remove WordPress ones and any Free For Charity analytics ID the template left behind.

## Step 3. The comparison table

One row per page. Open the live naked domain and the copy's default URL side by side, in a real
browser, at desktop **and** phone width, and look once at 820 and 1024 wide. Every cell says
`matches`, `fixed`, `differs on purpose (why)` or `not checked (why)`. **Never `matches` for
something you didn't open.** Record the commit the table was made on; changes made on purpose come
after it.

| Column            | What you do                                                                                                                                                                                                                                                                                                            |
| ----------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Look              | Scroll both sides top to bottom, slowly. Layout, sections, headings, fonts, colors. At phone width check that no **section** is missing, not only that it fits                                                                                                                                                         |
| Images            | Every one shows, none blank, blurry or a placeholder                                                                                                                                                                                                                                                                   |
| Videos and embeds | **Press play** on every video, both sides, in a tab you can see (a background tab won't play). Work every map, slideshow, gallery and calendar: each view, category and month arrow                                                                                                                                    |
| Menu and links    | Click every menu item and button. At phone width reach **every page** from the menu. **Open every outside link and read the page it lands on**: it may be a casino, or a campaign that has ended. A call button dials the number printed beside it                                                                     |
| Forms             | Click into and out of each field, press the button with the boxes untouched (one took "+1" for a phone number), then fix the error and press it once. Compare the messages. Never send a test to a charity                                                                                                             |
| Products, booking | Open each choice on the live page. The copy shows every option and price                                                                                                                                                                                                                                               |
| Donate, contact   | Each way to give or make contact ends somewhere that works. The donate button lands on the same payment page; go no further                                                                                                                                                                                            |
| Footer            | "Free For Charity" to https://freeforcharity.org/ and "Manage this site" to the repo's own instructions, in plain words for someone who isn't a programmer. Look at the **published** page, not the code. Readable on their real background; at phone width no link splits over two lines and nothing floats over them |

Rows people forget, each missed at least once:

- [ ] Pages that no menu or sitemap lists: past events, search-only pages, archives, product
      categories, unlinked pages. 705 with `mode=capture` and `include_posts=true` (and
      `delay_ms=2000`) gives pages and posts; look for the other kinds by hand
      (`/wp-json/wp/v2/types` names them).
- [ ] Old addresses. WordPress forwards near misses and Pages doesn't: try `/?page_id=N`, a
      shortened address, one in capitals, `/home/` and `/index.php` on both sides.
- [ ] A **made-up address**, one folder deep and three folders deep, on both sides. The copy shows
      the site's own "not found" page with its menu and readable text, and answers 404.
- [ ] The added policy pages, in the **site's own design**, with wording that fits the owner. A
      business is not a charity: no tax-deductible lines, no donation policy link, on the "not
      found" page either. Read them: the template's terms follow **North Carolina** law and some
      name Free For Charity as the organization, and its privacy page describes comments, sign-ins
      and services the site doesn't have. Clarke wants the owner's own state; if you can't settle
      it, name none. Look at one list, the first line under the banner and the menu: these pages
      borrow the home page's frame, so bullets go missing and Home is marked as the current page.
- [ ] `/.well-known/security.txt` answers 200 on the published copy, and `/404/` and `/_not-found/`
      are not pages of their own (L516).
- [ ] The cookie notice: both buttons readable, not covered by a floating call button, gone after a
      reload. The privacy page says the same as the notice does.
- [ ] Share picture and page address start with `https://` in the page's code, and the picture
      opens.
- [ ] The browser-tab icon, share picture, site name, EIN, email, phone and address belong to the
      charity, not to Free For Charity or "Awaiting information". Look a missing fact up (IRS,
      Candid, the application) before you ask Clarke. Check tax status against the IRS lists,
      revocations included, before a page says gifts are deductible. A public record can hold an
      officer's home address: ask before you publish one.
- [ ] Every "email us" replacement goes to a mailbox that exists. Ask who reads it.
- [ ] A site in two languages: both, everywhere.
- [ ] **Search engines.** Sitemap, canonical address, description and index setting match the live
      page. If the live site hides itself from search (`noindex`), ask the owner before carrying
      that over.
- [ ] Old addresses that still get visitors, from the old site's traffic report and search results:
      each lands somewhere.
- [ ] Pictures browsers can't show (HEIC, QuickTime), social-media pictures whose links expire,
      blocked pinch-zoom, white text on white. The live site may have the same fault.
- [ ] **Dead on both sides is still worth a try**: the picture may be in the media library. Correct
      what time has overtaken, like a finished event called upcoming.
- [ ] A site that was hacked: search the whole repo and the build, settings and policy pages too,
      for the spam. No lists of children's names in a public repo.

How to look without causing trouble: open live pages **one at a time**, seconds apart, and slower
still when two sites share one hosting account. Fast checking locked Clarke's own address out of a
host for minutes, and saves "you are locked out" pages into copies. If the live site itself is
broken or over its bandwidth, compare with the verified backup and say so in the table. A live-site
fault that visitors would thank you for fixing goes on Clarke's list, not into the copy in silence.

### Then do it again, fresh

**One pass is never a match.** On Dec 22, 2026 every second pass that finished found at least one
fault on a copy already called a match. After the last fix, start a **new round from the top with an
empty table**, ideally by a session that did not build the copy. Finish when a whole round finds
nothing. Record how many rounds you did and what each one found.

Then report to Clarke with both addresses, the table's exceptions in plain words, and the number of
rounds. Ask for his yes on that site only.

## Step 4. The switch (each part gated on Clarke's yes)

Get ready, with nothing changed yet:

- [ ] One pull request adds `public/CNAME` with the naked domain and sets the site address in the
      site config, canonical links, sitemap, `public/site-profile.json` and **both** `security.txt`
      files. If the repo has picture tests, bump `refresh` in `.github/visual-baselines.json`, or
      the changed address fails them and the deploy is skipped. Green, and held until the yes.
- [ ] **Is our zone the one visitors use?** 126 prints the zone's status and nameserver pair. The
      status must be active, and the registry must name that pair **or**
      `ns1`/`ns2.freeforcharity.org`. 120 edits any zone it can see, a pending one too, and reports
      DNS as done while visitors stay on the old host. If the old host still serves the DNS, move
      that first: get every record from the old host → 110 makes our zone (it can come up empty and
      still say success) → load them with 105's `records` list, one short line each
      (`TXT name value`), because 105 cuts a DKIM value in a pasted zone file at the first semicolon
      and still says success → compare every name with the old nameserver's answer → ask where each
      address forwards, because rules kept at the old DNS provider stop with it → switch DNSSEC off
      at the registrar and wait a day → replace **all** the nameservers, on the registrar's own
      page, or for a domain FFC registered with 102 and `enforce_dry_run=true` → wait for active.
      **Without `enforce_dry_run=true`, 102 writes GitHub's addresses into the zone you just
      filled.** Leave the website on the old host that day and switch it on another.
- [ ] Save a fresh copy of the zone (109) and write three lists in the site's notes: records that
      will be removed, records that will be added, and records that must be identical afterwards
      (mail, SPF, DKIM, DMARC, verification).
- [ ] Read the naked domain's records there. 120 removes the one A record equal to `legacy_apex_ip`,
      which defaults to HostPapa's 216.222.200.253, so give any other host's IP. It leaves a second
      A record or an **AAAA** record in place, and visitors split between two hosts; a CNAME there
      makes the new records fail. Those go in the Cloudflare dashboard (105 can't delete an AAAA),
      with Clarke's yes, **right before** 120 and not earlier: they may be what keeps the site up.
      At `www` 120 replaces **every** A, AAAA and CNAME record; put those on the "removed" list.
- [ ] Save full desktop and phone pictures of every live page. After the switch WordPress is out of
      reach.
- [ ] Domain renewal is more than 60 days away, or renewed first. The registry's date counts, not
      WHMCS's.
- [ ] Write the way back: the old records' exact values, to put back **in the Cloudflare dashboard**
      (105 can't restore a proxied record or tell four A records apart), the repo's `CNAME`, and the
      Pages binding. It only works while the old host still runs.
- [ ] **Does another repository already hold the domain?** GitHub lets only one use it, in any
      account, and then refuses ours: on Dec 22 a forgotten page in a personal account took a site
      down in the middle of its switch while 121 said READY. "Copy check" asks GitHub. Also search
      all of GitHub, not only this organization, for a `CNAME` file with the domain
      (`gh api -X GET search/code -f q='<domain> filename:CNAME'`). A personal account still holds
      pages for some domains. Its owner frees the name first.
- [ ] **Where does mail land today?** If the MX is the domain itself or a name that follows it, or
      there is no MX, mail follows the naked domain's A record and stops at the switch. Move it
      first: a real mailbox, or free forwarding with 127 (afterwards the domain has exactly **one**
      `v=spf1` record; merge the old one into Cloudflare's if anything still sends as the domain).
      For 127 the zone must be active, no other MX may exist, and until the owner clicks
      Cloudflare's confirmation email **mail is lost**. So add and confirm that address in
      Cloudflare first, and save the old mailbox.
- [ ] In 126's list, find every other name that is a CNAME to the naked domain or `www` (`mail`,
      `webmail`, `cpanel`, `ftp`, `shop`). Each moves to GitHub with the site. Ask which server name
      people typed into their mail program, and give a used name its own record at the old address
      first.
- [ ] Does the live site send `strict-transport-security`? Then browsers that have seen it can't
      click past a certificate warning, so visitors are locked out until the certificate arrives.
      Tell Clarke, and turn it off at the old host well ahead if you can.
- [ ] Read 126's list of redirects. The old host's end with it, and Cloudflare's own rules on the
      naked domain and `www` stop too, because the new records are DNS-only. Rebuild the ones people
      use as pages in the repo, not with 111.
- [ ] The repo is called exactly `FFC-EX-<domain>`. 120 finds it by that name only, warns after DNS
      has moved, and carries on.
- [ ] Its `deploy.yml` has `workflow_dispatch`, or 120 can't start the deploy it needs after the
      bind.
- [ ] The repo has the current `post-deploy-smoke.yml` and `scripts/classify-donation-response.cjs`,
      byte for byte from `FFC-IN-FFC_Single_Page_Template`. Then the preview's own run lists what
      would fail after the switch ("Before the switch: ..."), and 121 and job 1 of 120 repeat it. An
      older copy says nothing until the domain has moved. Settle each line first (L537).
- [ ] The smoke test knows how this site takes donations: `donationScope` in
      `.github/smoke.config.json`. `manual` is for gifts the test can't follow, like a bank app code
      or a phone call; `none` only for a site that takes no gifts. Open the donate page and reach
      the payment step; a security tag can block it.
- [ ] Run 121. Its "Switch check" lists what 120 will refuse and names the old address to give it; a
      missing `public/CNAME` is expected there until the pull request merges. Before that merge
      "Artifact apex-ready" may show as a blocker, and that one is expected. Any other blocker is
      real.
- [ ] Run the command below once **without** `dry_run=false`, everything else the same: it changes
      nothing, costs one approval, and prints what it would remove and add at `www` and which A
      record goes. It doesn't mention an AAAA or CNAME on the naked domain. Compare that with your
      three lists. The run's title names the domain and says PREVIEW or LIVE, and its page lists the
      steps and approvals: read both before you send Clarke the link.

Tell Clarke before you start: there are **two approvals a few minutes apart**, and he should be free
for both. Between them the domain shows a GitHub 404, and until the certificate arrives (minutes,
sometimes 20 or more) browsers can show a security warning. Pick a quiet hour for a busy site.

1. Merge the pull request and wait for its deploy. The default URL now looks unstyled, and that
   deploy's own smoke check may go red because the domain isn't there yet; both are expected. What
   counts is that the site itself was published, so visitors get a page built for the domain root.
   Then test the name: set the domain in the repo's Settings → Pages. If GitHub refuses, stop: the
   old site is still up. If it accepts, remove it again at once and start 120, which sets it after
   DNS has moved. Left on over the old records, it can stall the certificate (#774).
2. Start 120. Leave out `dry_run=false` and it only pretends, in green:

   ```bash
   gh workflow run 120-bulk-cutover-to-github-pages.yml -f domains=<domain> \
     -f purpose="first go-live" -f skip_cname=true -f legacy_apex_ip=<old IP> -f dry_run=false
   ```

   Always name the domain: blank means the whole fleet list. For a site that is already switched,
   give `purpose="repair after go-live"`. Its first job, "Plan and safety check", writes what the
   run will do on the run's page and refuses before anyone is asked to approve: no `public/CNAME`,
   no repo by that name, a name another repo holds, a second address left beside GitHub's, a zone
   nobody uses, or mail that follows the website. Fix what it names. Add `-f no_mail=true` only when
   the owner has said nobody gets mail at the domain. Start one 120 at a time: a third one cancels
   the second without a word. Never use `skip_dns`; it skips the Pages step too. Without
   `skip_cname`, 120 can change DNS for a repo whose `CNAME` it never wrote.

3. Send him the run's full link. He taps Review deployments, ticks **cloudflare-prod-write**,
   Approve and deploy; then the same for **github-prod**.
4. **Read the log** of the DNS job's result line (`CF zone not found` is green and moved nothing),
   and of the step that binds the domain. A failed bind prints only the warning "Could not set Pages
   binding", and the step stays green. A red run may be nothing but the smoke test. A repo that
   takes its folder from the Pages setting rebuilds only now, so wait for that deploy too.
5. **DNS job red:** the Pages step never ran, and `www` may have moved without the naked domain.
   Remove the record the log names, then run 120 again. **Bind failed:** the site is down, usually
   because another repository holds the domain. Free it there, then run 120 again; or Clarke sets
   the domain in the repo's Settings → Pages, which also shows GitHub's reason, and you start a
   **new** "Deploy to GitHub Pages" run on `main` (a re-run of the old one fails). Not fixed within
   minutes? Offer him the way back.

A domain in the **charity's own** Cloudflare account: 109, 105 and the preview can't see it, so skip
them and save the records from their dashboard. After the merge has deployed, someone with access to
that account replaces the naked domain's A, AAAA and CNAME records with A records to
185.199.108.153, 185.199.109.153, 185.199.110.153 and 185.199.111.153, and `www` with a CNAME to
`freeforcharity.github.io`, all **DNS only**. Mail records stay. Then run 120 at once: it finds no
zone and does the Pages step, still with both approvals.

## Step 5. After the switch

- [ ] Open the **live naked domain** in real Chrome tabs, page by page, with step 3's table again.
      Clarke: "make sure to check the actual live site on apex after and fix any issues." If it
      isn't styled, publish it again. Run 121 again too: "Copy check" now reads the live domain.
- [ ] Follow [`pages-custom-domain-https`](../pages-custom-domain-https/SKILL.md) until all four
      addresses pass.
- [ ] Old deep links, short addresses printed on the site (`/give`) and `/?page_id=N` links still
      land.
- [ ] The naked domain has exactly GitHub's four A records and no foreign AAAA. One old address
      beside them keeps sending some visitors to the old host.
- [ ] Compare the zone with the "must be identical" list. Mail still arrives.
- [ ] Smoke test red? Read which check. Known false alarms: Zeffy answers 403 to robots; an older
      copy reads only the first `<footer>`, which can be the old theme's, and asks a PayPal button's
      form for its bare address, which is always a 404 (bring the current copy over, as in the list
      before the switch); it can test the build from before the switch, and re-running it tests the
      same old build, so dispatch a new one on `main`.
- [ ] Close the "Production deployment failed" issues the switch opened, once you know why.
- [ ] Each question only the charity can answer has its own issue on the site repo (L469).
- [ ] Tell the owner, on a draft Clarke approves: the live link, <https://ffcadmin.org/site-owner/>
      and the repo's "Manage this site" link. Check that each thing the message names is really on
      the live site.
- [ ] Leave the old site running until Clarke has looked at the new one.

## Faults earlier moves shipped

`script` means `scripts/check-site-copy.mjs` reports it. `eyes` means only step 3 catches it.

| Fault                                                                                     | Seen on                                  | Caught by     |
| ----------------------------------------------------------------------------------------- | ---------------------------------------- | ------------- |
| Default URL redirects to WordPress or staging, so nobody could see the copy               | 7 HostPapa repos                         | script        |
| Inner pages broken while CI is green: `serve -s` answers every address with the home page | coronado and the template                | script        |
| `static_site_generator: next` in `deploy.yml` drops `trailingSlash`; policy links 404     | browncanyon, fallout, armstrong, canada  | script        |
| Fonts, pictures or links start at the domain root or climb above it                       | every Hostinger copy, fallout, institute | script        |
| Pictures still asked from the live site, over `http://`, or from a host that is ending    | institute, focus-on-free                 | script        |
| "Not found" page is the template's, has no menu, or is unreadable                         | browncanyon, coronado, nochaos, fallout  | script + eyes |
| Footer links missing                                                                      | most copies                              | script        |
| Something floats over the footer links or cookie buttons on a phone                       | fallout, letsdance, anbministries        | eyes          |
| Forms, comments or sign-ups still post to WordPress                                       | letsdance, education, nochaos            | script        |
| Form lost its messages, or its button moves as you press it                               | coronado, april                          | eyes          |
| Rebuilt search misses pages or orders them differently                                    | fallout, focus-on-free                   | eyes          |
| Pictures are lazy-load placeholders; blank band at the top of the home page               | letsdance                                | script + eyes |
| Live pages go blank while scrolling, and the copy keeps the fault                         | institute                                | eyes          |
| Free For Charity's analytics ID, share card or icons on a charity's site                  | letsdance, facinggiants, my-missions     | script + eyes |
| A lockout, "one moment" or host 404 page saved as content                                 | cvrs, nochaos, focus-on-free             | script        |
| Pages on the live site missing from the copy                                              | education, institute, focus-on-free      | script + eyes |
| Near-miss addresses that WordPress forwarded now fail                                     | fallout                                  | eyes          |
| A stylesheet never linked, or its first rules broken by the capture                       | armstrong, makeacalendarinvite           | eyes          |
| Calendar was a frozen picture; past events gone                                           | institute                                | eyes          |
| Prices lost because the live page builds them from a drop-down                            | institute                                | eyes          |
| Menu items that do nothing, or a page a phone can't reach                                 | canada, fallout                          | eyes          |
| Outside link now goes to a casino, a parked page, a 404 or an ended campaign              | three copies                             | eyes          |
| Cookie "Accept" button white on white                                                     | browncanyon, fallout                     | eyes          |
| Call button dials a different number than the page shows                                  | letsdance, coronado                      | eyes          |
| Policy page says gifts are deductible; the IRS had revoked the status                     | one copy                                 | eyes          |
| Contact address on a domain with no mail record of its own                                | several copies                           | script        |
| After the switch, the site still names github.io as its address                           | one site                                 | script        |
| Another repository, in another account, held the domain; the site went down mid-switch    | april                                    | script        |
| After the switch the site had no styling: built for the repo's folder                     | friendsof362                             | script + eyes |
| A form's hidden payment step was lost                                                     | browncanyon                              | eyes          |
| Footer link in the code but not on the published page                                     | many copies                              | script        |
| Shared links show no picture: the copy tool made the picture's address relative           | armstrong                                | script        |
| Policy pages name the wrong state, or things the site doesn't have                        | most copies                              | script + eyes |
| A bracketed shortcode where the donate button should be                                   | one live site                            | script        |
| Added pages lost their list bullets and mark Home as the current page                     | focus-on-free                            | eyes          |
| Text collides at tablet width                                                             | armstrong                                | eyes          |

## A new lesson goes in the same day

You found a fault this file doesn't list, or a rule Clarke gave you that isn't here:

1. **At once**, before you fix the next thing: add one line to the shared notes your project keeps
   for its site sessions: date, site, what was wrong, the check that catches it.
2. **The same day**, before you report your site as matched or stop for the day: open one pull
   request here that adds it to the table above, turns it into a checklist line or a check in
   `scripts/check-site-copy.mjs`, and adds a row to `docs/lessons-ledger.md`. If another session is
   already doing that for the day, give it your line instead. One pull request a day is enough.
3. Write it here and nowhere else. `AGENTS.md`, other skills and project memory point here; a second
   copy is how the last ones went stale.
4. No charity's private facts: this repository is public.

A site isn't finished while a lesson from it is missing here.
