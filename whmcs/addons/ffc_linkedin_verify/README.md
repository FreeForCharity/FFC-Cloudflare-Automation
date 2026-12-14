# FFC Verify with LinkedIn (WHMCS add-on)

A small WHMCS add-on that lets a charity officer prove who they are by signing in with LinkedIn. FFC
staff create a one-time link for an order; the officer opens it, signs in with LinkedIn, and the
add-on writes the LinkedIn name and email onto the order's notes.

It uses only LinkedIn's free **Sign In with LinkedIn using OpenID Connect** product on the "FFC
Verify" app (scopes `openid profile email`). It reads nothing from LinkedIn except what the officer
agrees to share on LinkedIn's own consent screen.

Runbook, security model and rollout steps:
[docs/whmcs-linkedin-verify.md](../../../docs/whmcs-linkedin-verify.md). Deploy: workflow
`247-whmcs-linkedin-verify-deploy.yml`.

## Files

| File                      | What it does                                                                   |
| ------------------------- | ------------------------------------------------------------------------------ |
| `ffc_linkedin_verify.php` | Add-on entry: activate (creates the table), admin page (create / revoke links) |
| `start.php`               | Public page the officer opens (`?t=<token>`); sends them to LinkedIn on POST   |
| `callback.php`            | LinkedIn redirect target; exchanges the code, records the result on the order  |
| `src/Flow.php`            | Pure logic (tokens, hashing, URLs, config, parsing); unit-tested               |
| `src/Page.php`            | Escaped HTML pages with strict security headers                                |
| `src/.htaccess`           | Denies all web access to `src/`                                                |

Tests: `php tests/whmcs-linkedin-verify/run.php`.

A verified LinkedIn sign-in is one signal among several. Never decline an application on it alone.
