# WHMCS support mail import (support@ → tickets)

Inbound email to the support mailbox becomes WHMCS tickets (new mail opens a ticket, a reply with
the ticket number in its subject is added to that ticket). This page records how it is set up, how
to check it, and the monitoring we still need, because it was **silently broken** until 2026-12-16:
the Support department's mail settings had been saved with an empty client id, secret and token, and
no `pop.php` cron existed, so nothing was ever imported and nobody was told.

Tracking issue: #2051.

## How it is wired

| Piece                    | Setting                                                                                                                                                                                                                     |
| ------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| WHMCS department         | Support (`deptid 1`), Mail Import = Microsoft (OAuth2 / IMAP)                                                                                                                                                               |
| Entra app                | "Free For Charity WHMCS Email", appId `51436bf7-252b-467b-8944-c9fc70c9a3d4`, single tenant                                                                                                                                 |
| Redirect URIs            | WHMCS admin `…/setup/support/oauth2/callback` and `…/setup/mail/oauth2/callback`                                                                                                                                            |
| Delegated permissions    | Graph `offline_access User.Read Mail.Send Mail.ReadWrite openid profile email`; Exchange Online `IMAP.AccessAsUser.All`. Admin consent granted org-wide.                                                                    |
| Client secret            | "WHMCS Email support import", expires **2028-12-15**. Stored only in Key Vault `kv-ffc-admin-prod-cbm` as `wr-all-ffc-whmcs-mail-client-secret` (client id in `wr-all-ffc-whmcs-mail-client-id`). Rotate before it expires. |
| Mailbox                  | The support mailbox is a licensed user (Microsoft 365 Business Basic). An unlicensed account cannot complete the OAuth sign-in or serve IMAP.                                                                               |
| Cron (cPanel)            | `*/5 * * * *` running `crons/pop.php` under the WHMCS data dir. Use the same PHP binary as the main `cron.php` job (`/opt/alt/php84/usr/bin/php`).                                                                          |
| What WHMCS does per mail | Opens/updates the ticket, sends the client auto-reply and staff notifications, then **deletes the message from the mailbox**.                                                                                               |

Because WHMCS deletes each imported message, **a healthy support inbox is near-empty**. Mail piling
up in that inbox means the import has stopped.

## Lessons from the first import (2026-12-16 04:28 UTC)

- The first run imported the whole backlog (121 messages) at once, and each one triggered the client
  auto-reply and staff notifications. Expect a burst of mail to customers and staff whenever a long
  backlog is first connected; consider turning auto-replies off for the first run.
- Some auto-replies went to FFC's own addresses. Add FFC's own sending addresses (and `noreply`-type
  senders) to the department's ignore/ban list so auto-replies cannot loop back in as new tickets.
- Messages from senders who are not registered clients are rejected ("sender not authorized") when
  the department only accepts registered clients. Decide per department whether that is wanted.
- **Outbound** ticket mail should be sent _from_ the support address so customer replies come back
  into the same ticket. Until that is set, replies may land in a personal inbox instead.

## How to check it by hand

1. WHMCS admin → Utilities → Logs → **Ticket Mail Import Log**: every poll lists each message and
   whether it was imported, blocked or rejected.
2. The support mailbox inbox should hold nothing older than a few minutes.
3. Entra sign-in logs for the app above show a non-interactive sign-in at every poll.

## Proposed monitoring (not enabled)

Workflow 243 already watches **outbound** mail. Nothing watches **inbound**. Proposed, in order of
value; each needs a maintainer's yes before it is built or scheduled:

1. **Inbox backlog check (recommended).** A scheduled read-only job counts messages in the support
   inbox older than 15 minutes via Microsoft Graph and upserts one rolling issue when the count is
   above zero (closing it on recovery), the same pattern as 243. Needs one tenant change: an
   application permission `Mail.ReadBasic` on a dedicated monitor app, **limited to the support
   mailbox** with Exchange RBAC for Applications (or an application access policy). Counts and ages
   only; no subjects or addresses reach the public log.
2. **Ticket freshness check (no new permissions).** Runs on `whmcs-prod-read`, reads `GetTickets`
   and alerts when no ticket has been opened or customer-replied for longer than a threshold
   (default 72 h). Weak on quiet days, but catches a total outage with zero setup.
3. **End-to-end canary (optional).** A daily mail with a fixed `[FFC canary]` subject is sent to the
   support address; after 15 minutes the job confirms a ticket with that subject exists, then the
   ticket is closed in the next batch run (246). Needs a send-capable app and creates a ticket per
   run, so it is noisier than (1).
4. **Secret expiry reminder.** Alert 30 days before the mail app secret's expiry (2028-12-15).

## Related

- [whmcs-support-tickets.md](whmcs-support-tickets.md) — ticket workflows (read, respond,
  adjudicate)
- Workflow 243 — outbound email health monitor
