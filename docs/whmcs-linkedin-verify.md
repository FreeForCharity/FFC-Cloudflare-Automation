# Verify with LinkedIn (WHMCS add-on `ffc_linkedin_verify`)

Every charity application lists three officers with LinkedIn links. FFC cannot read other members'
profiles through any official LinkedIn API, and scraping breaks LinkedIn's User Agreement. This
add-on takes the compliant route: the officer signs in with LinkedIn themselves, and LinkedIn tells
FFC their name and email with their consent.

- Code: [`whmcs/addons/ffc_linkedin_verify/`](../whmcs/addons/ffc_linkedin_verify/)
- Workflow: **247** (verify / deploy / config)
- Tests: `php tests/whmcs-linkedin-verify/run.php`
- LinkedIn app: "FFC Verify" (Sign In with LinkedIn using OpenID Connect; Share on LinkedIn and
  Events Management are also on that app but this add-on does not use them)
- Tracking: epic https://github.com/FreeForCharity/FFC-Cloudflare-Automation/issues/1999 and
  https://github.com/FreeForCharity/FFC-Cloudflare-Automation/issues/2001

## Why it runs inside WHMCS

The sign-in ends with a server-side exchange of a one-time code for a token, and that exchange needs
the app's client secret. A static page cannot hold a secret, so some server has to. WHMCS on the
cPanel host already runs PHP, already has the orders the result belongs on, and already has a deploy
path (FTPS from Key Vault), so a WHMCS add-on adds no new host, bill or credential store.

## How it works

1. Staff open **Addons > FFC Verify with LinkedIn**, enter an order number and a label (for example
   "Officer 2"), and press **Create link**. The page shows the link **once**:
   `https://freeforcharity.org/hub/modules/addons/ffc_linkedin_verify/start.php?t=<token>`.
2. Staff send that link to the officer (a normal ticket reply or email; that send is a human step).
3. The officer opens it, reads what will be shared (name and email only), and presses the button.
4. LinkedIn shows its own consent screen. The officer signs in and allows.
5. LinkedIn sends them back to `callback.php`, which exchanges the code, reads `/v2/userinfo`,
   writes `LinkedIn verified (<label>): <name>, <email> (email verified|not verified)` onto the
   order's admin notes, logs it to the WHMCS activity log, and marks the link used.

A verified sign-in proves that a real LinkedIn account with that name and email agreed to it. It
does not prove the person holds the officer role. Treat it as one signal; never decline an
application on it alone.

## Security model

The questions this design answers: what is secret, where does it live, who can reach it, and what
happens if any one piece leaks.

### What is secret, and where it lives

| Secret                   | Lives in                                                                                                    | Who can read it                                                                                      |
| ------------------------ | ----------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------- |
| FFC Verify client secret | Key Vault `wr-all-ffc-linkedin-verify-client-secret` (master); copy in `~/.ffc_linkedin_verify/config.json` | Key Vault: the kv-writer identity via the gated `whmcs-prod` environment. Server: the cPanel account |
| cPanel FTP credentials   | Key Vault `wr-all-cbm-cpanel-ffc-interserver-ftp-*`                                                         | Workflows in `whmcs-prod` (gated, main only)                                                         |
| Officer link tokens      | Nowhere. Only a SHA-256 hash is stored; the token is shown once to staff                                    | Nobody after creation                                                                                |
| OAuth `state` values     | Only a SHA-256 hash, single use, 15-minute life                                                             | Nobody                                                                                               |
| LinkedIn access token    | Never stored. Used once for `/v2/userinfo`, then discarded                                                  | Nobody                                                                                               |

- **Key Vault is the master.** Nobody types or sees the secret: Clarke stored it with the
  hidden-prompt script, and workflow 247 `mode=config` copies it to the server.
- **The server copy is outside the web root.** `config.json` sits in the cPanel home directory, two
  levels above `public_html/hub`, so no URL can reach it. The folder is `chmod 700` and the file
  `chmod 600`. The same pattern already holds the admin API keys (`~/.ffc_admin_api/keys.json`).
- **The secret never appears on a command line or in a log.** 247 masks it, passes it to the JSON
  writer through environment variables (argv is visible in the process list), writes with
  `umask 077`, and deletes the runner copy straight after upload. The add-on logs only exception
  class names, never response bodies.
- **The deploy path is gated.** 247 `deploy` and `config` refuse any ref but `main`, run in the
  `whmcs-prod` environment (Clarke approves), and share 227's concurrency group so two FTPS sessions
  never overlap.

### Blast radius if something leaks

- **The client secret** lets someone run "Sign in with LinkedIn" as the FFC Verify app. It cannot
  post, read the FFC Page, read connections, or touch ads: the Page products live on a separate app
  (FFC Page Connector), which is why FFC keeps two apps. Worst case is a phishing page that shows
  "FFC Verify" on LinkedIn's consent screen; LinkedIn only redirects to registered URLs, so the code
  would still land on FFC's callback.
- **A link token** lets one person complete one verification for one order label, within 21 days,
  once. Staff can revoke it from the admin page.
- **The database** holds hashes, names and emails of officers who chose to verify. It holds no token
  that can be replayed.

### Web-facing hardening

- `src/` is denied by `.htaccess`; only `start.php` and `callback.php` are reachable.
- Every page sends `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`,
  `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer` (so the token never leaks in a Referer)
  and a strict Content-Security-Policy (no scripts; forms post only to itself and LinkedIn).
- All output is HTML-escaped. Tokens must match `^[0-9a-f]{48}$` before any database lookup.
- The callback burns the `state` before calling LinkedIn, so a replayed callback fails.
- Calls to LinkedIn use HTTPS only with certificate verification on.
- Admin actions use WHMCS's own admin session and CSRF token (`check_token`).
- Pages answer 503 while the add-on is deactivated or the config file is missing.

### Wider cPanel host hygiene (recommended, not done by this PR)

These protect every secret on the host, not just this one:

1. **Narrow the FTP account.** The deploy workflows use the main cPanel FTP login, which can reach
   the whole home directory. A dedicated FTP account limited to `public_html/hub/modules` plus the
   two dot-folders would shrink what a leaked Key Vault read could change.
2. **Turn on cPanel two-factor authentication** for the cPanel login, and keep the WHMCS admin
   directory renamed with admin 2FA on.
3. **Check backups.** Home-directory backups include `~/.ffc_*` folders. Keep backup destinations
   private (they hold every server-side secret, including WHMCS's own `configuration.php`).
4. **Watch file changes.** Workflow 247 `mode=verify` (and 242/244 the same way) can run on a
   schedule to flag any add-on file that changed on the server without a deploy.
5. **Rotate on any doubt** (below). Rotation takes about five minutes and breaks only links that are
   mid-sign-in.

## One-time setup (in order)

1. **LinkedIn app** (Clarke, at developer.linkedin.com > FFC Verify > Auth): add the redirect URL
   `https://freeforcharity.org/hub/modules/addons/ffc_linkedin_verify/callback.php`.
2. Merge the PR.
3. Run **247 `mode=deploy`** from `main` (approve the `whmcs-prod` gate).
4. Run **247 `mode=config`** from `main` (approve the gate).
5. WHMCS admin > System Settings > Addon Modules > **FFC Verify with LinkedIn** > Activate, and give
   access to the admin roles that handle applications.
6. Test: create a link for a test order, open it in a private window, sign in, and check the order's
   notes.

## Rotating the client secret

1. LinkedIn developer portal > FFC Verify > Auth > generate a new client secret.
2. Store it in Key Vault as a new version of `wr-all-ffc-linkedin-verify-client-secret` (the
   hidden-prompt script in `C:\ClaudeProjects`).
3. Run 247 `mode=config` from `main`.
4. Revoke the old secret in the LinkedIn portal.

## Off switch

Deactivate the add-on in WHMCS. Every page then answers 503, and the table is kept.
