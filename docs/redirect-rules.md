# Cloudflare Redirect Rules (workflow 111)

This document describes the **`111. DNS - Create Redirect Rule (Admin) [CF]`** workflow and the
`scripts/Set-CloudflareRedirectRule.ps1` script that backs it. Use this workflow to point a source
domain (apex + optional `www`) at a target domain via a Cloudflare Single Redirect rule.

## When to use it

- Collapsing legacy/duplicate FFC domains onto a canonical one (e.g. `ffcsites.org` →
  `ffcadmin.org`).
- Sunsetting a charity's previous URL after they choose a new name.
- Pointing a marketing alias at a primary site without standing up a separate origin.

The source zone must already exist in the Free For Charity Cloudflare account with proxied A/AAAA
records (run `101. Domain - Status` first if unsure).

## What the workflow does

The workflow has two jobs:

1. **`preview`** (always runs, environment `cloudflare-prod-read`) — fetches the current state of
   the source zone's `http_request_dynamic_redirect` phase ruleset and prints the planned rule. When
   `dry_run=true` this is the only job that runs, and no Cloudflare writes happen.

2. **`apply`** (runs only when `dry_run=false`, environment `cloudflare-prod-write`) — creates or
   updates the redirect rule, then smoke-tests the source domain.

### Rule structure

For a request to `source_domain=ffcsites.org`, `target_domain=ffcadmin.org`, `include_www=true`, the
script generates:

| Field                     | Value                                                                |
| ------------------------- | -------------------------------------------------------------------- |
| **Match expression**      | `(http.host eq "ffcsites.org") or (http.host eq "www.ffcsites.org")` |
| **Action**                | `redirect`                                                           |
| **Target URL expression** | `concat("https://ffcadmin.org", http.request.uri.path)`              |
| **Status code**           | `301` (configurable: 301, 302, 307, 308)                             |
| **Preserve query string** | `true` (configurable)                                                |
| **Description**           | `Repoint ffcsites.org to ffcadmin.org` (used as the idempotency key) |

## Dispatching the workflow

### From the CLI

```bash
gh workflow run "111. DNS - Create Redirect Rule (Admin) [CF]" \
  --repo FreeForCharity/FFC-Cloudflare-Automation \
  -f source_domain=ffcsites.org \
  -f target_domain=ffcadmin.org \
  -f dry_run=true
```

Inputs:

| Input                      | Required | Default | Notes                                                                                                    |
| -------------------------- | -------- | ------- | -------------------------------------------------------------------------------------------------------- |
| `source_domain`            | yes      | —       | Host that will redirect: a zone apex, or a host inside a zone. The zone must exist in FFC Cloudflare.    |
| `target_domain`            | yes      | —       | Destination host, optionally with a path prefix (always HTTPS).                                          |
| `status_code`              | no       | `301`   | One of 301 / 302 / 307 / 308.                                                                            |
| `include_www`              | no       | `true`  | Match `www.<source>` in addition to apex.                                                                |
| `preserve_query_string`    | no       | `true`  | Forward query string through to target.                                                                  |
| `proxy_source_records`     | no       | `false` | Also switch the source host's (and `www.`'s) A/AAAA/CNAME records to proxied, after the rule is written. |
| `static_target`            | no       | `false` | Send every request to the target URL itself (path dropped; a path target gets a trailing slash).         |
| `match_all_hosts`          | no       | `false` | Match every host in the zone (`true`) instead of source + `www`. Source must be the zone apex.           |
| `replace_rule_description` | no       | `''`    | Exact description of an existing rule to replace (e.g. one made in the dashboard). Fails if none has it. |
| `dry_run`                  | no       | `true`  | When true, only the preview job runs.                                                                    |

### Retiring a whole domain onto one page

To send every URL on a retired domain to a single page, and take the place of a rule someone made in
the dashboard, combine the three options. Run a dry run first: the preview prints the existing
rules, including their descriptions.

```bash
gh workflow run "111. DNS - Create Redirect Rule (Admin) [CF]" \
  --repo FreeForCharity/FFC-Cloudflare-Automation \
  -f source_domain=ffchosting.org \
  -f target_domain=freeforcharity.org/free-charity-web-hosting \
  -f static_target=true -f match_all_hosts=true -f preserve_query_string=false \
  -f 'replace_rule_description=Redirect to a Different Domain [Template]' \
  -f dry_run=true
```

This writes one rule matching `true` with the static target
`https://freeforcharity.org/free-charity-web-hosting/`, in place of the old catch-all.

### From the GitHub UI

Actions → **111. DNS - Create Redirect Rule (Admin) [CF]** → **Run workflow** → fill in
`source_domain` and `target_domain`. Leave `dry_run=true` for the first pass, review the preview
job's logs, then re-run with `dry_run=false`.

## Verification

After a successful apply the workflow's smoke step probes the source domain with `curl` and checks
for a `Location:` header pointing at the target. You can also verify manually:

```bash
curl -sI https://<source_domain>/foo?a=1
# expect:
#   HTTP/1.1 301 Moved Permanently
#   Location: https://<target_domain>/foo?a=1
```

## Idempotency

Re-running the workflow with the same `source_domain` + `target_domain` updates the rule in place
rather than appending duplicates. The script matches on the rule's `description` field. If you
change the description (or pass `-Description "..."` to the script directly), a new rule is added
alongside the old one.

## Token scope requirements

The `WR_ALL_FFC` token (loaded from Azure Key Vault by the
`.github/actions/cloudflare-tokens-from-kv` composite action) must include:

- **Account Rulesets: Write**
- **Zone WAF: Write**
- **Dynamic URL Redirects: Write**

scoped to **All zones in Free For Charity**. The standard DNS-write scope is **not** sufficient —
Cloudflare's Rulesets API is gated behind the WAF/Rulesets permissions even for plain redirect
rules.

If the token is missing these you'll see error code `10000 "Authentication error"` on the apply
step. The dry-run / preview step still works because GET on the entrypoint URL doesn't require write
permissions.

## Gotchas

### POST vs PUT for the first rule on a zone

Cloudflare doesn't allow `PUT` against a phase entrypoint that doesn't exist yet. The script handles
this by branching:

- **No existing entrypoint** (GET returns 404) → `POST /zones/{id}/rulesets` with
  `kind: "zone", phase: "http_request_dynamic_redirect", rules: [...]`.
- **Entrypoint exists** → `PUT /zones/{id}/rulesets/phases/http_request_dynamic_redirect/entrypoint`
  with the updated `rules` array.

You may see the misleading error `request is not authorized` if a PUT hits a non-existent entrypoint
— it actually means the resource doesn't exist for that verb.

### Source zone must be proxied

If the source zone's A/AAAA records aren't proxied (orange cloud), Cloudflare never sees the request
and can't apply the rule. Run 111 with `proxy_source_records=true` and it proxies them. **Don't run
106 or 103 for this:** they write GitHub's addresses unproxied, and the domain ends on GitHub's 404
page with no redirect.

### A domain that only redirects, on a host that is ending

1. Its A record still names the old server. Replace it with a placeholder (`192.0.2.1`), on the
   naked domain and `www`, with 105. Until step 2 the domain doesn't answer, so do both together.
2. Run 111 with `proxy_source_records=true` and `dry_run=false`.
3. Open the naked domain, `www` and one old deep link yourself. 111 ends green even when the answer
   is wrong.
4. Check that mail records didn't change.

### Subdomain sources (legacy subdomains after an apex cutover)

After a charity's apex moves to GitHub Pages, its old WordPress subdomains (for example
`school.newheightseducation.org`) can still point at the legacy host while their content now lives
under the apex (`newheightseducation.org/school/`). To send each one to its new home:

```bash
gh workflow run "111. DNS - Create Redirect Rule (Admin) [CF]" \
  --repo FreeForCharity/FFC-Cloudflare-Automation \
  -f source_domain=school.newheightseducation.org \
  -f target_domain=newheightseducation.org/school \
  -f include_www=false \
  -f proxy_source_records=true \
  -f dry_run=true
```

- The zone is found by walking up the labels (`school.newheightseducation.org`, then
  `newheightseducation.org`), and the rule is added to that zone's ruleset beside any existing ones.
- The request path is appended to the target, so `school.<domain>/students/` goes to
  `<domain>/school/students/`. Check the old URLs exist under the new prefix before applying.
- A subdomain's record is usually DNS-only, pointing at the legacy host, so the rule would never
  run. `proxy_source_records=true` proxies it (and `www.<source>` if present) **after** the rule is
  written, so the edge answers with the redirect and the legacy host is no longer contacted.
- Certificates: Universal SSL covers only `<zone>` and `*.<zone>`. A subdomain source like
  `school.<zone>` is covered, but `www.school.<zone>` is not, and a proxied host with no covering
  certificate fails HTTPS before the redirect runs. The script checks coverage (Universal SSL plus
  any certificate packs on the zone) and refuses to proxy an uncovered host. For a subdomain source,
  dispatch with `include_www=false` unless `www.<source>` has its own certificate coverage.
- Rollback: set the source records back to DNS-only in Cloudflare, then remove the rule.

### Running the script locally

Useful for testing or one-off redirects outside the workflow:

```powershell
# Dry-run from a developer machine
$env:CLOUDFLARE_API_TOKEN = "<your write token>"
pwsh scripts/Set-CloudflareRedirectRule.ps1 `
  -SourceDomain ffcsites.org `
  -TargetDomain ffcadmin.org `
  -DryRun

# Optional switches
#   -ApexOnly              skip the www.<source> match
#   -NoPreserveQueryString drop query string at the target
#   -StatusCode 302        use a temporary redirect
#   -Description "..."     override the idempotency-key description
```

The script reuses the same dual-token resolver as `Update-CloudflareDns.ps1`, so it'll also
auto-detect tokens in `CLOUDFLARE_API_TOKEN_FFC` / `CLOUDFLARE_API_TOKEN_CM` env vars.

## Related workflows

- **101. Domain - Status (All Sources)** — check the source zone is in Cloudflare and proxied.
- **105. DNS - Manage Record** — if you need to create/update the DNS records first.
- **106. DNS - Enforce Standard** — not for a redirect domain: it points the domain at GitHub Pages.
