# FFC Admin API (WHMCS addon module)

Signed, audited edits of WHMCS email templates, product text, custom field definitions and product
group headings for FFC's automation, plus setting a support department's Microsoft mail sign-in
client ID and secret (with its own signing key, and never echoed, logged or audited in full).
Deployed to `public_html/hub/modules/addons/ffc_admin_api/` by workflow **242**; called by workflow
**241**. Full runbook: [`docs/whmcs-admin-api.md`](../../../docs/whmcs-admin-api.md).

| File                   | Role                                                                  |
| ---------------------- | --------------------------------------------------------------------- |
| `ffc_admin_api.php`    | WHMCS addon entry: config, activate (creates tables), admin page      |
| `endpoint.php`         | HTTP entry point; boots WHMCS and hands off to `src/Endpoint.php`     |
| `src/Endpoint.php`     | Method, activation, caller IP, signature and nonce checks             |
| `src/Api.php`          | The fixed menu of actions, validation, policy rules, audit and revert |
| `src/Signature.php`    | HMAC-SHA256 request signing                                           |
| `src/ClientIp.php`     | Cloudflare-aware caller IP and the APIM allowlist                     |
| `src/CapsuleStore.php` | Database access through WHMCS's Capsule layer                         |

Tests: `php tests/whmcs-addon/run.php` (no WHMCS needed). PHP 8.1 through 8.4.
