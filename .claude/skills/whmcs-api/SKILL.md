---
name: whmcs-api
description: >-
  How this repo reaches WHMCS (freeforcharity.org/hub), where its credentials live, and where a
  charity's application answers are stored. Use when a WHMCS workflow or script fails or needs a
  change, when you need to read WHMCS data, find an application or build an admin link, and when
  rotating a WHMCS or APIM key. To onboard a charity, use the charity-onboarding skill.
---

# WHMCS API

## The path a call takes

```
GitHub runner ──OIDC──► Azure (ffc-admin-kv-writer) ──► Key Vault (credential and APIM key)
runner ──POST + Ocp-Apim-Subscription-Key──► APIM apim-ffc-gateway-prod (egress 20.231.116.111)
        ──► Cloudflare ──► WHMCS (freeforcharity.org/hub/includes/api.php)
```

- **Key Vault is the only source** for the WHMCS credential and the APIM key. Never add a GitHub
  secret copy; that drift once broke the Cloudflare token for four months (L14). To rotate, add a
  new version of the Key Vault secret. GitHub needs no change.
- **`.github/actions/whmcs-secrets-from-kv`** signs in with OIDC, reads the secrets, masks them and
  exports `WHMCS_API_IDENTIFIER`, `WHMCS_API_SECRET` and `WHMCS_APIM_SUBSCRIPTION_KEY`. Its `scope`
  defaults to `write`. Scripts pick the values up through `Resolve-WhmcsCredentials` in
  `scripts/whmcs-api-common.ps1`.
- **Secret names:** `{wr-all,read-all}-ffc-whmcs-api-identifier`, `…-ffc-whmcs-api-secret`,
  `…-ffc-whmcs-api-url` and `…-ffc-apim-whmcs-subscription-key`. Both scopes hold the same values.
- **The OIDC identifiers are repository Variables, not secrets:**
  `vars.WR_ALL_FFC_AZURE_KV_CLIENT_ID` and `vars.WR_ALL_FFC_AZURE_TENANT_ID` (L15). Each job sets
  `permissions: id-token: write`, and the federated credential for its environment authorises it.
- **`WHMCS_API_URL` is the APIM gateway**,
  `https://apim-ffc-gateway-prod.azure-api.net/whmcs/api.php`. Without the subscription key it
  answers 401.
- **One-time settings in WHMCS:** `20.231.116.111` under API IP Access Restriction, and Proxy IP
  Header set to `CF-Connecting-IP`. Why: `docs/whmcs-apim-routing.md`.

## Finding an application

- **Search by domain with workflow 221**, never by the name in the masked triage tables (209, 210).
  They show the applicant's first name, and the organisation's name is only inside the mission text.
- **The answers are product custom fields** on the onboarding service, not client fields. The
  client's company name stays empty. Read them through `GetClientsProducts`; workflow 219 exports
  one application with its field names.

## Admin links

The admin folder is renamed: `https://freeforcharity.org/hub/globaladmin/`, then
`clientssummary.php?userid=<id>`, `clientsprofile.php?userid=<id>`,
`clientsservices.php?userid=<id>` or `orders.php?action=view&id=<orderid>`.

## Reading directly from a cloud session

Prefer the read workflows (201 to 221, `whmcs-prod-read`, no gate), because they leave a record. For
a direct read, `az` can be installed in a venv and signed in with a device code that **Clarke**
enters himself; ask him first. Then read the `read-all-ffc-whmcs-*` secrets and POST to the gateway
with the `Ocp-Apim-Subscription-Key` header. The commands are in
`docs/azure-oidc-federated-credentials.md`.

Creating or repairing a federated credential is refused from a cloud session. Give Clarke the exact
`az` command from that same document.

## Scripts

`whmcs-client-add.ps1`, `whmcs-contact-add.ps1` and `whmcs-order-add.ps1` write;
`whmcs-products-export.ps1` prints the product and custom field catalog to the job log. The shared
code is `whmcs-api-common.ps1`.
