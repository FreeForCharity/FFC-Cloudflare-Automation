# avengedfastpitch.org: moving off the InterServer DirectAdmin server

Part of the InterServer DirectAdmin shutdown (issue #1846, epic #1852). The site is a live WordPress
site (Divi plus the team's own "Avenged Fastpitch Team Suite" plugin) on the reseller server that
FFC is retiring. DNS is in the team's own Cloudflare account, the domain is registered through FFC,
and mail is Google Workspace (not on the server).

This file holds no personal data. The player and coach names, member records and the schedule feed
token live only in the site's private backup and must never be committed here or to an
`FFC-EX-avengedfastpitch.org` repo. The plugin's own code has a hard-coded starter list of player
names, so do not commit the plugin source as is.

## Options offered to the team

1. **Keep WordPress on a new host.** FFC helps them move to one of InterServer's free nonprofit
   hosting plans, restored from a fresh, byte-verified backup taken right before the move. Then the
   team repoints the apex record in their own Cloudflare account. FFC keeps supporting them while
   they replace the custom plugin with well-supported parts (below).
2. **Static FFC site.** Everything visitors see today can be static. The split is below.

## What the custom plugin does, and where each part can go

The plugin has no database tables of its own. It uses one private post type for profiles, and
WordPress options for settings, membership records, the schedule cache and payment details.

| Feature                                                                       | Public today?                                        | Static site                                                   | Needs a service                |
| ----------------------------------------------------------------------------- | ---------------------------------------------------- | ------------------------------------------------------------- | ------------------------------ |
| Pages, Divi design, contact and Facebook links, season notices                | yes                                                  | as is                                                         | no                             |
| Roster and coach cards                                                        | only profiles a coach makes public (none are, today) | export the approved ones                                      | no                             |
| Game schedule (GameChanger feed, games-only filter)                           | games only; feed token hidden                        | hourly GitHub Action, token in Secrets                        | no                             |
| Fundraiser announcements                                                      | approved ones only (none today)                      | edit as files                                                 | no                             |
| Sponsor list and tiers                                                        | paid and approved only (none today)                  | edit as a list                                                | no                             |
| Sponsor sign-up, payments, donations                                          | form plus Stripe (checkout switched off)             | link or embed Zeffy                                           | **Zeffy**                      |
| Newsletter to supporters                                                      | none                                                 | link a Zeffy sign-up form                                     | **Zeffy**                      |
| Member and coach portal (logins, self-edited profiles, photo review, invites) | login only; unused today                             | drop it, or "coach sends changes, volunteer updates the site" | only if they want self-service |

## Payments, sponsorships and newsletter: we recommend Zeffy

For donations, sponsor levels, fundraiser tickets, raffles, memberships, a simple store and the
email newsletter, FFC recommends [Zeffy](https://www.zeffy.com) instead of a custom Stripe setup.

- **Lower cost.** Zeffy is free for the organization. It charges no platform or card-processing
  fees, and supporters may add an optional tip at checkout. Stripe takes a fee on every payment.
- **More secure.** Card data, receipts and donor records stay on Zeffy's hosted pages, so the team
  website never handles payment information. That means no webhook endpoint, no private upload
  folder and no custom payment code to keep patched.
- **One account for many features.** Donation forms, sponsorship tiers, event ticketing, raffles,
  memberships, a store and newsletter emails to supporters.
- **Works with a static site.** The site links to or embeds the Zeffy forms. A volunteer adds each
  paid sponsor's logo to the sponsor list.

Zeffy is built for nonprofits, so the team should confirm it qualifies when it signs up. FFC's own
Zeffy notes are in [zeffy-api.md](zeffy-api.md).

## Before the server is cancelled

- Take a fresh DirectAdmin user backup of the account right before the move. The schedule synced
  after the 2026-12-06 backup, so that backup is no longer current. Byte-verify the copy into FFC's
  OneDrive backups.
- Move the `avenged-config` key folder with the site. The site uses it to sign profile locks.
- The security plugin's bot-check table has about 180k rows and can be emptied before the move.
- The team must repoint DNS in their own Cloudflare account before the server goes, or the site goes
  offline. Their email is not affected.
