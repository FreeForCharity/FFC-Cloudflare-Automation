# WHMCS Admin API add-on (`ffc_admin_api`)

FFC's own WHMCS add-on lets workflows edit the WHMCS admin settings that the stock API cannot reach:
email templates, product names and descriptions (order form text and its links), product welcome
emails, custom field definitions (the application questions), and product group headings. Before it
existed, each of those edits needed Clarke's signed-in browser and often his password.

- Code: [`whmcs/addons/ffc_admin_api/`](../whmcs/addons/ffc_admin_api/)
- Client: [`scripts/whmcs-admin-api.py`](../scripts/whmcs-admin-api.py)
- Workflows: **241** (self-test / plan / apply) and **242** (deploy the add-on and its keys)
- Tests: `php tests/whmcs-addon/run.php` and `tests/workflow-logic/test_239_whmcs_admin_api.py`
- Scope and decision record: the "WHMCS admin API add-on: scope" doc (2026-12-05), approved by
  Clarke the same day.

## Why an add-on, not custom API files

The stock API has no action that edits a template, edits an existing product, or creates or edits a
custom field (checked against the API index on 2026-12-05; 9.0/9.1 add none). Custom files in
`includes/api/` are undocumented, and they do not appear under API Roles, so they would need a
full-access credential; WHMCS declined the feature request to support them. Addon modules are the
supported extension point, the same way FFC's hooks are.

## How a request travels

```
workflow 241 (GitHub runner)
  -> APIM apim-ffc-gateway-prod  POST /whmcs/ffc-admin   (whmcs-ops subscription key, egress 20.231.116.111)
  -> Cloudflare
  -> https://freeforcharity.org/hub/modules/addons/ffc_admin_api/endpoint.php
  -> WHMCS database (Capsule)
```

`src/Endpoint.php` refuses a request unless all of these hold, in this order:

1. `POST`, body at most 2 MB.
2. The add-on is activated in WHMCS. **Deactivating it is the off switch.**
3. The caller is APIM's IP. `CF-Connecting-IP` is trusted only when the connection itself comes from
   a Cloudflare range, so hitting the origin directly cannot fake it.
4. A valid HMAC-SHA256 signature (`X-FFC-Key-Id`, `X-FFC-Timestamp`, `X-FFC-Nonce`,
   `X-FFC-Signature`) inside a 5-minute window, under the **read** or **write** key.
5. A nonce never used before.

Then `src/Api.php` runs one action from a fixed menu. The read key can read and preview; only the
write key can apply. There is no delete, no generic query, no pricing column, Smarty tags that
execute code (`{php}`, `{include}`, `{fetch}` and similar) are refused in templates, and "Show on
invoice" cannot be turned off on a custom field (standing rule, 2026-11-13).

## Every write is previewed, conditional, audited and reversible

- **Dry run by default.** Nothing is written unless the request says `"dry_run": false`.
- **Hash precondition.** A write names the record's current `sha256` (from a read). If anyone edited
  the record since, the write is refused with `conflict`.
- **Audit.** The full before and after values go into `mod_ffc_admin_api_audit` with the GitHub run
  URL, in the same transaction as the write, and a line goes to the WHMCS Activity Log.
- **Revert.** `{"action": "revert", "params": {"audit_id": N}}` restores that row's before-image
  (with the same hash check). An added custom field cannot be reverted, because the API never
  deletes.
- **Backups.** The daily Softaculous WHMCS backup (files and the `freeforc_whmcs` database, synced
  to OneDrive by `cpanel-softaculous-backup-sync.yml` in FFC-IN-freeforcharity.org) includes the
  add-on's folder and its audit table automatically.

## Actions

| Action                                                           | Key   | What it does                                                      |
| ---------------------------------------------------------------- | ----- | ----------------------------------------------------------------- |
| `selftest`                                                       | read  | Add-on, WHMCS and PHP versions; lists any missing table or column |
| `template.get` / `template.list`                                 | read  | One template with body, or all without bodies                     |
| `product.get` / `product.list`                                   | read  | Name, description, group, hidden, welcome email                   |
| `productgroup.get` / `productgroup.list`                         | read  | Headline and tagline                                              |
| `customfield.get` / `customfield.list` (`type`, `relid`)         | read  | Field definitions with options and validation                     |
| `audit.get` / `audit.list`                                       | read  | The add-on's change history                                       |
| `template.set` (`subject`, `message`)                            | write | Edit a template                                                   |
| `product.set` (`name`, `description`, `welcomeemail`)            | write | Edit product text; `welcomeemail` must be a product template or 0 |
| `productgroup.set` (`headline`, `tagline`)                       | write | Edit order form headings                                          |
| `customfield.set` (label, help text, options, regex, flags)      | write | Edit an application question                                      |
| `customfield.add` (`type`, `relid`, `fieldtype`, `fieldname`, …) | write | Add an application question (Show on invoice on)                  |
| `revert` (`audit_id`)                                            | write | Restore a recorded before-image                                   |

The schema guard runs before every action except `selftest`: if an upgrade renamed a column this
add-on edits, every action refuses with `schema` instead of writing to the wrong place.

## Making a change

1. Add a changes file under [`whmcs/admin-api/changes/`](../whmcs/admin-api/changes/) in a PR
   (format in that folder's README). Long text such as a template body goes in a file under `whmcs/`
   and is referenced as `<column>_file`.
2. After merge, run **241** with `mode=plan` and the file path. It is ungated and read-only, and its
   log and summary show the exact diff for every record.
3. Run **241** with `mode=apply` and `dry_run=false`. The plan job runs again, then the `apply` job
   waits at the `whmcs-prod` gate; after the Review deployments tap it re-reads each record, writes,
   and stops at the first error. Re-running an applied file reports `already applied`.
4. To undo, add a changes file with `{"action": "revert", "params": {"audit_id": N}}` (the id is in
   the apply output and on the add-on's admin page).

Policy: applicant-facing wording still needs Clarke's approval before apply, as it did in the
browser.

## One-time setup (in order)

None of this has been done yet. Steps 1 and 3 change gated or Azure configuration, so they need
Clarke's yes on the PR that adds this add-on.

1. **APIM route.** Add the `ffc-admin` operation to the existing `whmcs` API (resource group
   `rg-ffc-admin-apim`), pointing at the add-on's endpoint. It reuses the `whmcs-ops` subscription
   key:

   ```bash
   az apim api operation create -g rg-ffc-admin-apim -n apim-ffc-gateway-prod --api-id whmcs \
     --operation-id ffc-admin --display-name "FFC Admin API" --method POST --url-template /ffc-admin
   ```

   with this operation policy:

   ```xml
   <policies>
     <inbound>
       <base />
       <set-backend-service base-url="https://freeforcharity.org/hub/modules/addons/ffc_admin_api" />
       <rewrite-uri template="/endpoint.php" copy-unmatched-params="false" />
     </inbound>
     <backend><base /></backend>
     <outbound><base /></outbound>
     <on-error><base /></on-error>
   </policies>
   ```

2. **Deploy the add-on:** run **242** with `mode=deploy`, then `mode=verify`.
3. **Keys:** run **242** with `mode=keys` and `rotate_keys=true`. It generates a random read key and
   write key on the runner, stores them in Key Vault (`read-all-ffc-whmcs-adminapi-read-key`,
   `wr-all-ffc-whmcs-adminapi-write-key`) and writes `<cPanel home>/.ffc_admin_api/keys.json` (chmod
   600, outside `public_html`, so it is never web-served and is not in the Softaculous archive). No
   person sees or types a key. The reader identity (`ffc-admin-kv-reader`) must be able to read the
   `read-all-` secret, as it does for the other `read-all-*` secrets.
4. **Activate** the add-on: WHMCS admin, System Settings, Addon Modules, "FFC Admin API", Activate,
   and give the Full Administrator role access to its page. This creates the audit and nonce tables.
5. **Self-test:** run **241** with `mode=selftest`. Expect `schema_problems: []` and the installed
   WHMCS version.
6. Optional hardening: a Cloudflare WAF rule allowing `/hub/modules/addons/ffc_admin_api/*` only
   from `20.231.116.111`.

## After a WHMCS upgrade or a Softaculous restore

1. Run **242** `mode=verify`. A restore rolls the add-on back to the archive's day; `mode=deploy`
   brings it back to the repo version.
2. Run **241** `mode=selftest` and check `whmcs_version` and `schema_problems`.

## Rotating the keys

Run **242** with `mode=keys` and `rotate_keys=true`. The new pair goes to Key Vault and the server
in one run; the old keys stop working at once.

## Compatibility

Written for WHMCS 8.13 and 9.1, and for PHP 8.1 through 8.4. The live server was upgraded from
8.13.1 to 9.1.2 on 2026-12-05 and runs PHP 8.4.28 with database sessions (the add-on uses no
sessions); the first 241 selftest that day reported exactly those versions. It renders no Smarty
templates and does not go through `includes/api.php`, so the 9.1 changes to both do not affect it.
Product names and descriptions edited here are the default-language values in `tblproducts`; if
dynamic translations are ever enabled, translated copies are not touched.
