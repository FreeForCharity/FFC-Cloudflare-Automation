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
5. "All the footers need to get the free for charity link and the how to edit this site link."

What they mean for you: no DNS, www or cutover question goes to Clarke until the comparison is done.
**"Ready" is a word for a finished table (step 3), never for green CI, a merged pull request or a
121 READY.** He picks the sites one at a time.

## Step 1. Get the copy where it can be seen

- [ ] Say what a merge would publish. In several repos `main` holds a redesign and the faithful copy
      sits in a draft pull request. The copy has to be on `main` before anything points at the repo.
- [ ] `public/CNAME` is **absent** and Settings → Pages has **no custom domain**. With either one
      set, `freeforcharity.github.io/FFC-EX-<domain>/` redirects away, usually to the live WordPress
      site, and you compare WordPress with itself.
- [ ] Before clearing a custom domain: does anything live, `www` included, already resolve to Pages
      through it? If so, stop and plan that name first.
- [ ] Clearing it leaves any `staging.` or `www` CNAME to `freeforcharity.github.io` **open to
      takeover**: anyone on GitHub can claim a name that no repo holds. So write down the record,
      **delete the staging record first (105, gated), then clear the custom domain.** The undo is to
      type the domain back in. A record in the charity's own DNS account is theirs to delete.
- [ ] Open the default URL in a fresh browser. A browser that saw the old redirect keeps it; give
      people the address with `/index.html` on the end.
- [ ] The build works under the repo's path: the site's own fonts, pictures and policy links load at
      the default URL, not only at a domain root. GitHub's cache is about 10 minutes, so re-check
      after a deploy before you call a fix missing.

Then run the script check (read-only, no gate). It finds the faults a script can find; it cannot say
two pages look alike:

```bash
gh workflow run 121-fleet-cutover-preflight.yml -f domains=<domain>   # job "Copy check"
node scripts/check-site-copy.mjs --domain=<domain>                    # same check, from a PC
```

## Step 2. Read every script before you compare

List every `<script>` on the copy, inline and `src`. For each: what did it do on the live site, and
is it **kept** (works alone), **replaced** (its result written into the page, or a static version)
or **removed**? Put the table in the pull request. The WordPress server, its AJAX addresses and the
plugin settings behind these scripts are gone, so these break quietly:

- Lazy loaders (Smush, a3, lazysizes): the page holds 1x1 placeholders until the script runs. Write
  the real picture into `src`.
- Forms, newsletter sign-ups, comments, search, sort menus, share buttons, sliders, pop-ups.
- Menus: old scroll plugins stop a menu click and then do nothing. Click every menu item.
- Donation plugins (GiveWP and similar), even when the live one is only in test mode.
- Trackers: remove WordPress ones and any Free For Charity analytics ID the template left behind.

## Step 3. The comparison table

One row per page. Open the live naked domain and the copy's default URL side by side, in a real
browser, at desktop **and** phone width. Every cell says `matches`, `fixed`,
`differs on purpose (why)` or `not checked (why)`. **Never `matches` for something you didn't
open.**

| Column            | What you do                                                                                                                                      |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ |
| Look              | Scroll top to bottom. Layout, sections, headings, fonts, colors. At phone width also check that no **section** is missing, not only that it fits |
| Images            | Every one shows, none blank, blurry or a placeholder                                                                                             |
| Videos and embeds | **Press play** on every video, both sides. Work every map, slideshow, gallery and calendar: each view, category and month arrow                  |
| Menu and links    | Click every menu item and button. **Open every outside link and look at the page it lands on**                                                   |
| Forms             | What happens on submit on the copy. Never send a test message to a charity                                                                       |
| Products, booking | Open each choice on the live page. The copy shows every option and price                                                                         |
| Donate            | The button lands on the same payment page. Go no further                                                                                         |
| Footer            | "Free For Charity" to https://freeforcharity.org/ and "How to edit this site" to the repo's README; both open and are readable at phone width    |

Rows people forget, each of which was missed at least once:

- [ ] Pages that no menu or sitemap lists: past events, search-only pages, old `/?page_id=N`
      addresses, archive pages, product categories. Get the list from WordPress itself (705).
- [ ] The six policy pages, in the **site's own design**, and with wording that fits the owner. A
      business is not a charity: no tax-deductible lines, no donation policy link.
- [ ] A **made-up address**, one folder deep and three folders deep. It shows the site's own "not
      found" page with its menu, and it answers 404.
- [ ] The cookie notice: both buttons readable, not covered by a floating call button, and still
      gone after a reload. The privacy page says the same as the notice does.
- [ ] The browser-tab icon, share picture, site name, EIN, email, phone and address belong to the
      charity, not to Free For Charity or "Awaiting information". Check tax status against the IRS
      lists, including revocations, before a page says gifts are deductible.
- [ ] Every "email us" replacement goes to a mailbox that exists. A domain with no MX record can't
      receive mail. Ask who reads it.

How to look without causing trouble: open live pages **one at a time**, seconds apart. Fast checking
locked Clarke out of a host and copies "you are locked out" pages. If the live site itself is broken
or over its bandwidth, compare with the verified backup and say so in the table.

### Then do it again, fresh

One pass is not a match. The first pass on one site called it a match, and five more rounds found
seven faults. After the last fix, start a **new round from the top with an empty table**, ideally by
a session that did not build the copy. Finish when a whole round finds nothing. Record how many
rounds you did and what each one found.

Then report to Clarke with both addresses, the table's exceptions in plain words, and the number of
rounds. Ask for his yes on that site only.

## Step 4. The switch (each part gated on Clarke's yes)

- [ ] One pull request on `main` adds `public/CNAME` with the naked domain, the site address in the
      site config, canonical links, the sitemap and **both** `security.txt` files. Hold it until the
      yes: once it merges, the default URL loses its styles.
- [ ] Verify the domain in the GitHub organization (Settings → Pages) if it isn't yet, and leave its
      TXT record in place. It stops the takeover in step 1.
- [ ] Save a fresh copy of the zone (109). Write three lists in the site's notes: records that will
      be removed, records that will be added, and records that must be identical afterwards (mail,
      SPF, DKIM, DMARC, verification records). A zone in the charity's own account is a dashboard
      edit, not a workflow.
- [ ] Domain renewal is more than 60 days away, or renewed first. The registry's date counts, not
      WHMCS's.
- [ ] Write the way back before you need it: DNS record, repo CNAME and Pages binding, all three. It
      only works while the old host still runs.
- [ ] Run 121. Before the switch pull request merges, "Artifact apex-ready" is an expected blocker
      (the build still sits in the repo's folder); any other blocker is real.
- [ ] Run 120 with this one domain named (blank means the whole fleet list), and merge the switch
      pull request **right after it binds**, back to back. When that pull request carries the
      `CNAME`, set `skip_cname=true`. **120 changes DNS even when it skipped a repo that has no
      `public/CNAME`**, so look for the file first.
- [ ] Clarke approves a gate in the run: Review deployments, tick the environment, Approve and
      deploy. Give him the full link. Read the Pages step by name; a red run may only be the smoke
      test, and a green one is not the end.

## Step 5. After the switch

- [ ] Wait for the deploy of the CNAME commit, then open the **live naked domain** in real browser
      tabs, page by page, with step 3's table again. Clarke: "make sure to check the actual live
      site on apex after and fix any issues."
- [ ] Follow [`pages-custom-domain-https`](../pages-custom-domain-https/SKILL.md) until all four
      addresses pass.
- [ ] Old deep links, short addresses printed on the site (`/give`) and `/?page_id=N` links still
      land.
- [ ] Compare the zone with the "must be identical" list. Mail still arrives.
- [ ] Smoke test red? Read which check. Known false alarms: Zeffy answers 403 to robots; the test
      reads the first `<footer>`, which can be the old theme's; it can test the build from before
      the switch, and re-running it tests the same old build, so dispatch a new one on `main`.
- [ ] Leave the old site running until Clarke has looked at the new one.

## Faults earlier moves shipped

`script` means `scripts/check-site-copy.mjs` reports it. `eyes` means only step 3 catches it.

| Fault                                                                                     | Seen on                                        | Caught by     |
| ----------------------------------------------------------------------------------------- | ---------------------------------------------- | ------------- |
| Default URL redirects to WordPress or staging, so nobody could see the copy               | 7 HostPapa repos                               | script        |
| Inner pages broken while CI is green: `serve -s` answers every address with the home page | coronado and the template                      | script        |
| `static_site_generator: next` in `deploy.yml` drops `trailingSlash`; policy links 404     | browncanyon, fallout, armstrong, canada        | script        |
| Fonts, pictures or links start at the domain root or climb above it, and fail on the path | every Hostinger copy, fallout, institute       | script        |
| "Not found" page is the template's, or has no menu                                        | browncanyon, coronado, nochaos, my-missions    | script + eyes |
| Footer links missing, or the old label "Manage this site"                                 | most copies                                    | script        |
| Forms, comments or sign-ups still post to WordPress                                       | letsdance, education, nochaos                  | script        |
| Pictures are lazy-load placeholders; blank band at the top of the home page               | letsdance                                      | script + eyes |
| Free For Charity's analytics ID, share card or icons on a charity's site                  | letsdance, facinggiants, my-missions           | script + eyes |
| A lockout or "one moment" page saved as content                                           | cvrs, nochaos                                  | script        |
| Pages on the live site missing from the copy                                              | education, institute, fallout                  | script + eyes |
| Home page stylesheet never linked, layout collapsed                                       | armstrong                                      | eyes          |
| Calendar was a frozen picture; past events gone                                           | institute                                      | eyes          |
| Prices lost because the live page builds them from a drop-down                            | institute                                      | eyes          |
| Menu items that do nothing when clicked                                                   | canada                                         | eyes          |
| Outside link now goes to a casino, a parked page or a 404                                 | browncanyon, coronado                          | eyes          |
| Cookie "Accept" button white on white, or "Decline" hidden behind a call button           | browncanyon, fallout, letsdance, anbministries | eyes          |
| Call button dials a different number than the footer shows                                | letsdance                                      | eyes          |
| Policy page says gifts are deductible; the IRS had revoked the status                     | one copy                                       | eyes          |
| Contact address on a domain that receives no mail                                         | two copies                                     | script + eyes |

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
