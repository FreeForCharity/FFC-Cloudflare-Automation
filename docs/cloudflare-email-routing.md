# Cloudflare Email Routing for charities (workflow 127)

Workflow **127. Cloudflare - Email Routing Setup** gives a charity working addresses on its own
domain (`info@example.org`, or every address via a catch-all) that forward to an inbox it already
has, usually Gmail. There is no hosted mailbox to pay for or maintain. It replaces doing the same
steps by hand in the Cloudflare dashboard.

Use it when a charity's site moves to GitHub Pages and it does not need (or no longer has) a hosted
mailbox. If the charity needs to **send** as its domain or wants a real mailbox, it sets that up in
its **own** Microsoft or Google tenant (`charity-onboarding` skill, Phase 2). The 301 to 305
workflows act on FFC's tenant and are never for a charity.

## What it does

Each step is skipped when it is already in place, so a re-run of a finished setup changes nothing.

| Step | Cloudflare API                                         | Token permission                        |
| ---- | ------------------------------------------------------ | --------------------------------------- |
| 1    | `POST /zones/{zone}/email/routing/dns` (enable)        | Zone > Zone Settings: Edit              |
| 2    | `POST /accounts/{account}/email/routing/addresses`     | Account > Email Routing Addresses: Edit |
| 3    | `POST`/`PUT /zones/{zone}/email/routing/rules` (alias) | Zone > Email Routing Rules: Edit        |
| 4    | `PUT /zones/{zone}/email/routing/rules/catch_all`      | Zone > Email Routing Rules: Edit        |

Step 1 makes Cloudflare add its own MX, SPF and DKIM records to the zone. Step 2 makes Cloudflare
email the destination a **verification link**; forwarding stays inactive until the recipient clicks
it. The run finishes green either way and says so in a warning; no re-run is needed after they
click.

The preview job reads the same endpoints with the **read** token, so that token needs the **Read**
level of the same three permissions. A missing permission fails the preview with the exact
permission named, before anything is written.

## What it refuses to do

- **Touch a zone that is not `active` yet** (nameservers not on Cloudflare). Its records are not the
  ones the internet sees, and enabling would move mail silently on the day the nameservers switch.
- **Enable routing, or add rules, while the domain's MX points at another mail provider** (Microsoft
  365, a cPanel host, Google Workspace). Enabling would take mail away from that mailbox; adding
  rules beside it would end green while no mail reaches Cloudflare. Remove those MX records first
  with workflow 105, once the old mailbox is no longer needed, then run 127.
- **Re-point an alias or the catch-all that is set to send mail somewhere else**, enabled or not,
  unless `replace_existing=true`. Only Cloudflare's default catch-all (drop) is replaced freely.
- **Change an alias that has more than one rule**, since only one of them takes effect.
- **Forward to an address on the same domain** (a mail loop).

It also warns, without blocking, when the domain already has an SPF record that does not include
Cloudflare (two SPF records break SPF, so remove or merge the old one), and when Cloudflare reports
routing status other than `ready`.

## Running it

1. Dispatch with `dry_run=true` (the default): `domain`, `destination_email`, optional `aliases`
   (e.g. `info,contact`), `catch_all` (default on). Read the plan in the run summary.
2. Dispatch again with `dry_run=false`. The `apply` job waits for the `cloudflare-prod-write`
   approval.
3. Tell the charity to look for Cloudflare's "Verify email address" message (check spam) and click
   it.

The destination address is a charity's personal inbox and this repository's logs are public, so the
workflow masks it in the log and the script prints it redacted (`j***@gmail.com`).
