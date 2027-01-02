# Hostinger API (read lane)

Workflow **602. Hostinger - Websites Export** lists every website the Hostinger API token can see,
with the hosting account (u-number) and order each one lives in. It exists for the Hostinger
shutdown (#1848): the backups are filed per hosting account, and hPanel's own website list sits
behind a Cloudflare bot check that automated browsers cannot pass, so the domain-to-account map has
to come from the API.

- **Endpoint:** `GET https://developers.hostinger.com/api/hosting/v1/websites` (paginated with
  `page` / `per_page`; 90 requests a minute per user). Reference:
  <https://docs.hostinger.com/api-reference/overview>.
- **Shared access:** Hostinger documents that this list includes websites from other clients'
  hosting accounts that have shared access with the token's user. A token made with the FFC login
  should therefore see the Online Impacts sites shared with it. Compare the run summary's **Hosting
  accounts** count with the 26 backup folders; if it is lower, the missing accounts are not shared
  with that login, and a token made with the owning login is needed for them.
- **Output:** a CSV artifact `hostinger_websites` (domain, username, order_id, website_type,
  vhost_type, is_enabled, parent_domain, created_at), kept **1 day**. `client_id` and
  `root_directory` are not exported. The job log and summary carry counts only.

## The token is unscoped

A Hostinger API token has **no scopes**. It carries every permission of the hPanel user who created
it, including deploys that overwrite a site, deletes and orders. Read-only is therefore enforced by
the caller, not the credential: `scripts/hostinger-websites-export.py` sends only `GET`, to one
pinned host and path, and refuses redirects so the Bearer token cannot be replayed elsewhere. Treat
the vault secret as an administrator credential for the Hostinger account.

## One-time setup

1. **Create the token in hPanel** (the account owner, signed in to the login whose sites should be
   listed): sidebar **API** → **API tokens** → **New token**. Name it `ffc-automation-602`, pick an
   expiry date, **Generate**, and copy it. Hostinger shows it once.
2. **Store it in Key Vault** `kv-ffc-admin-prod-cbm` as **`read-all-ffc-hostinger-api-token`**, with
   the same expiry date. In the Azure portal: Key vault → **Objects** → **Secrets** → **Generate/
   Import**. Or in a shell, without putting the value on the command line history (set `--expires`
   to the date you chose in hPanel):

   ```bash
   read -rs HT && az keyvault secret set --vault-name kv-ffc-admin-prod-cbm \
     --name read-all-ffc-hostinger-api-token --value "$HT" --expires 2027-12-31T00:00:00Z \
     --query id -o tsv; unset HT
   ```

   There is deliberately no `wr-all-*` copy: the token is unscoped, so a second copy would be one
   more place to rotate without adding any separation.

3. **Federated credential on the reader identity** (Azure AD admin; the agent harness blocks IAM
   writes, see `docs/azure-oidc-federated-credentials.md`):

   ```bash
   az ad app federated-credential create \
     --id 79a123d8-2f45-4925-a550-bbd849399daf \
     --parameters '{"name":"github-oidc-hostinger-prod-read","issuer":"https://token.actions.githubusercontent.com","subject":"repo:FreeForCharity/FFC-Cloudflare-Automation:environment:hostinger-prod-read","audiences":["api://AzureADTokenExchange"]}'
   ```

4. **Create the GitHub environment** `hostinger-prod-read` with **no** required reviewers (Settings
   → Environments). It holds no secrets: the OIDC identifiers are the repository Variables
   `READ_ALL_FFC_AZURE_KV_CLIENT_ID` / `READ_ALL_FFC_AZURE_TENANT_ID`.
5. **No role change is needed today.** The reader holds `Key Vault Secrets User` at vault scope
   (`docs/workflow-safety-and-approvals.md`, "Adding a Key Vault secret"), so the new secret is
   readable the moment it exists. When per-secret RBAC lands (#848 part A), add an assignment for
   this secret.

Then dispatch **602** and download the `hostinger_websites` artifact within a day.

## Failure messages

| Message                            | Meaning                                                               |
| ---------------------------------- | --------------------------------------------------------------------- |
| `AADSTS700213`                     | Step 3 is missing or its subject is mistyped.                         |
| `az keyvault secret show … failed` | Step 2 is missing, or the reader lost its role on the vault.          |
| `Hostinger answered 401`           | The token is expired or revoked: store a new version of the secret.   |
| `Hostinger answered 403`           | The token's user may not list websites: check which login created it. |
| `Stopped after 40 pages`           | Pagination did not end; nothing was written.                          |

## Rotation and removal

Rotate by creating a new token in hPanel and storing it as a new version of the same secret; no
GitHub change is needed. When the Hostinger account is closed, delete the token in hPanel (it shows
as **Revoked** for 90 days) and disable the secret in the vault.
