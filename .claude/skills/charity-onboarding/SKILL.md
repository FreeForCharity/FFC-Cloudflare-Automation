---
name: charity-onboarding
description: >-
  End-to-end runbook for onboarding a new charity in the FFC-Cloudflare-Automation repo — from a
  domain name to a live, analytics-wired 501(c)(3) website. Use this when asked to "onboard",
  "provision", "set up", "establish the repo for", or "run the full chain" for a charity/domain, or
  when asked which workflow to run for any charity-onboarding step (WHMCS application lookup, domain
  purchase/DNS, M365 email, website repo, GA4/GTM analytics, WHMCS account/order). Names the exact
  workflows in order, the gates, and the gotchas that have burned prior sessions.
---

# Charity onboarding (full chain)

> **Pre-deployment volunteer access interlock:** Before a production Pages custom-domain bind, CNAME switch, apex/www DNS or nameserver activation, confirm the dedicated pre-deployment volunteer team's repository association has been revoked and absence verified. This includes manual Settings/API and other workflows, not just 120. If verification fails, stop; do not activate. See the [activation-path register and lifecycle](../../../docs/predeployment-volunteer-access.md). Preview-only deployment is not cutover. The volunteer grant rollout remains disabled until every applicable route is reviewed, guarded and tested; this instruction does not authorize access or DNS changes.


This skill is the map. It tells you **which workflow to run, in what order, and what will bite
you**. For the narrative and per-phase "done when" checks, read
[`docs/charity-onboarding-lifecycle.md`](../../../docs/charity-onboarding-lifecycle.md) — this skill
is the fast index into it.

**Workflow numbers here are the display numbers** (the `NNN.` prefix in the Actions UI), _not_ the
file names — the two differ. Map display→file via
[`docs/workflow-catalog.json`](../../../docs/workflow-catalog.json).

## Read these first (don't rediscover the hard way)

- [`docs/charity-onboarding-lifecycle.md`](../../../docs/charity-onboarding-lifecycle.md) — the full
  runbook, per-phase, with unhappy paths and a worked example.
- [`docs/restored-radiance-first-fullchain-retro.md`](../../../docs/restored-radiance-first-fullchain-retro.md)
  — the first real run. **Read the "identify by domain, not masked name" lesson before Phase 0.**
- [`docs/workflow-safety-and-approvals.md`](../../../docs/workflow-safety-and-approvals.md) — which
  runs are read-only vs which pause for an approval gate.
- [`docs/charity-lane-pipeline.md`](../../../docs/charity-lane-pipeline.md) — the unattended version
  of this chain (epic #1618, testing period): which steps the Onboarding Conductor runs on its own,
  and where it stops for a human. If a charity is already in that pipeline, check its
  `[CHARITY-LANE]` hub item before running anything by hand.
- [`docs/azure-oidc-federated-credentials.md`](../../../docs/azure-oidc-federated-credentials.md) —
  identity/OIDC map; the `m365-prod` credential-typo repair; `az`-from-sandbox recipe.
- Service deep-dives when you touch that service:
  [`docs/whmcs-apim-routing.md`](../../../docs/whmcs-apim-routing.md),
  [`docs/whmcs-charity-onboarding.md`](../../../docs/whmcs-charity-onboarding.md),
  [`docs/google-api.md`](../../../docs/google-api.md),
  [`docs/m365-domain-and-dkim.md`](../../../docs/m365-domain-and-dkim.md),
  [`docs/cloudflare-domain-registration.md`](../../../docs/cloudflare-domain-registration.md).
- `CLAUDE.md` / `AGENTS.md` — environment, dispatch mechanics, and safety model.

## The chain at a glance

```
(0) Find the application   → 221 (search by domain) → confirm client id → 219 (read full app)
(1) Domain under CF        → 113 (buy) OR, no live site, 102 (add)    ⏸ cloudflare-prod-write
(2) DNS + email records    → 103 (M365 off)        · 105 · 122          ⏸ cloudflare-prod-write
(3) Website repo + Pages   → 701 (assign the issue)                   ⏸ github-prod, cloudflare-prod-write
(4) Rebrand the site       → edit FFC-EX-<domain>/src/lib/site.config.ts from the application (PR)
(5) Analytics              → 505 (GA4 property) → 503 (GTM container) → wire analytics.config.ts ⏸ google-prod-write
(6) WHMCS account + order  → 204 (charity onboard) + status markers via 212/211 ⏸ whmcs-prod
(7) Ongoing support        → 206 (issue→ticket) · 209/210 triage · 207 respond
```

## Phase 0 — Find the application (ALWAYS start here)

1. **`221. WHMCS - Application Search`** with the **domain** (or org name) as the query. Returns the
   **client id** + readable application (org name, mission, desired domain, legal status). Both 221
   and the detail view **`219. WHMCS - Application Detail`** run on the ungated `whmcs-prod-read`
   env, so neither pauses for approval; use 219 once you have the id.
2. Confirm the client id before doing anything else.

> **The #1 trap:** do **not** identify the application from the masked triage tables (`209`/`210`).
> Those show the **applicant's personal first name**, not the org. The org name lives **only in the
> mission text** (a product custom field) — there is no client-level "Organization Name" field, and
> `companyname` is always empty. Matching on a name-initial guessed from the org name finds the
> **wrong charity** (this exact mistake happened on the first full-chain run). If the charity texted
> an **order number**, that maps straight to the client id — fastest confirm of all.

## Phase 1 — Domain under FFC Cloudflare ⏸

- **FFC buys it:** **`113. Domain - Registrar Search / Check / Register`**. Live registration needs
  `mode=execute-register` **and** a typed `confirm_domain` exact match.
- **Existing domain with no website and no mail in use:**
  **`102. Domain - Add to FFC Cloudflare + WHMCS Nameservers`**. It copies nothing from the old DNS:
  it writes GitHub's addresses and then moves the nameservers.
- **Existing domain with a live website or mail:** never 102 with its defaults, or both stop. Use
  step 4 of the [`ffc-cutover` skill](../ffc-cutover/SKILL.md): 110, load every old record with
  105's list, compare, then the nameservers.
- After registrar purchase, the zone auto-creates. Verify with a **public DNS lookup** (NS reads
  `ns1.freeforcharity.org` and `ns2.freeforcharity.org`), **not** `101`: 101's `m365` job has no
  skip input and always queries the FFC tenant under `m365-prod`, and external charity domains never
  go through it.
- `113 mode=check` also waits on `cloudflare-prod-write`. To spend one approval instead of two, go
  straight to `execute-register`; the script re-checks availability and enforces the cost cap.

## Phase 2 — DNS + email records ⏸

> **FFC NEVER hosts a charity's email in the FFC Microsoft 365 tenant.** The FFC tenant is for FFC's
> **internal** projects only. Every charity gets **its own** email tenant — Microsoft 365 (nonprofit
> grant) or Google Workspace for Nonprofits — which the charity applies for and owns, with FFC's
> help. So the `3xx` **`M365 (FFC Tenant)`** workflows (`301`–`306`) are **never run for an external
> charity**: `305` would verify the charity's domain in FFC's tenant, and a domain verifies in only
> one tenant, which blocks the charity from adding it to their own. A charity that wants the same
> automation can **copy** those workflows to run against **their own** tenant; they are not run
> against ours on their behalf. Details: `docs/m365-domain-and-dkim.md`.
>
> **Buy the domain last.** For a charity that needs a new domain, build the website repo and get it
> working on its default GitHub Pages URL **first**; purchase the domain only after that, even
> though the domain steps are listed earlier in the chain above. There is no rush.

- **`103. Domain - Enforce Standard (GitHub Apex + M365)`** — GitHub Pages apex A/AAAA + `www`.
  **Only for a domain with no live website:** it points the domain at GitHub, and at a second host
  beside the old one when that record stays. **Never set `manage_m365=true` for a charity** — that
  opt-in runs the `exo_check`/`exo_enable` jobs against the FFC tenant's Exchange Online; the
  default leaves them off. Mail records (MX/SPF/service records) are touched **only** for a domain
  listed in `data/mail-providers.json`, and then for the provider listed there (`Microsoft365` or
  `Google`) — an unlisted domain's mail is left alone. So list a charity's domain with **its own**
  provider before relying on 103 for mail, or use `github_pages_only=true` and add their mail
  records with `105`. **Defaults to `dry_run=true`** — read the preview, then re-run `dry_run=false`
  and approve the gate.
- **Charity's own tenant records:** once the charity has added the domain in _their_ Microsoft or
  Google admin console, write the verification TXT / DKIM / MX records they are given with
  **`105`**, or invite their contact as a zone-scoped Cloudflare Domain Admin with
  **`122. Cloudflare - Zone Member Add`** to self-serve.

## Phase 3 — Website repo + Pages ⏸

- **The domain has a live website? Stop.** This phase points it at GitHub before there is a copy.
  Use the `wordpress-to-pages-migration` skill, section 3, which creates the repo with 720.
- File template **07** (admin-minimal) or **02** (full metadata) and **assign** it — assignment
  fires **`701. Website - Provision`**, which creates `FFC-EX-<domain>` from the template
  (`FFC-IN-Footer_Only_Template` by default; a dispatch may pass `template_repo` for the Single Page
  template), enables Pages, adds the Technical POC as `maintain`, and (if the zone is in FFC CF)
  enforces Pages DNS. Template 02 also collects the one-sentence mission and optional Donate /
  Volunteer page URLs for the footer; a blank URL makes that link email the charity. The `repo` job
  is **chained behind** the DNS approval.
- **Gotcha:** in the issue body, keep all prose **above** the `###` field headings — trailing text
  is slurped into the last field and silently drops the maintainer login.

## Phase 3b — Custom-domain cutover (site already live on github.io)

Full runbook: **Phase 3b** in `docs/charity-onboarding-lifecycle.md`. The traps, in order:

- `103` with `github_pages_only=true` (M365 stays off). 103 runs one at a time, so an old dry run
  for another domain left at its gate blocks yours.
- `120` derives the repo as `FFC-EX-<domain>`. **Rename the repo first** if its name differs (a
  human step; the sandbox proxy can't rename repos or touch Pages settings). Dispatch with explicit
  `domains=` (blank = every domain in `config/ffc-ex-cutover-domains.json`), `skip_cname=true` when
  the site PR carries `public/CNAME`, and DNS left on (its success gates the bind + smoke job).
- Merging the CNAME PR before 120 binds the domain breaks the `github.io/<repo>/` URL and fails that
  deploy's smoke check. Bind and merge back to back, then re-run the deploy if it went red.
- 120's last step sets Enforce HTTPS once the certificate covers the apex and `www`; if it can't
  within 10 minutes the run goes red. Finish it with the `pages-custom-domain-https` skill.
- Replacing an **existing live site**? Use the [`ffc-cutover` skill](../ffc-cutover/SKILL.md)
  instead: comparison first, and there the CNAME PR merges before 120, not after.
- Verify with `121` (`marker=<charity name>`), the http→https and www→apex 301s, and a green deploy
  smoke check on `main`.

## Phase 4 — Rebrand the site from the application

- In `FFC-EX-<domain>`, the single customization point is **`src/lib/site.config.ts`** (name,
  tagline, description, `url`, `ein`, `nonprofitStatus`, contact). Fill it from the Phase 0
  application. Open a **PR** (never push the default branch); run `npm run check:drift` and the
  rebrand check before merging. Watch for em-dashes in card text (some renderers break) and
  Copilot's tagline nits.

## Phase 5 — Analytics ⏸ (google-prod-write)

> This phase is also a **standalone skill** —
> [`analytics-provisioning`](../analytics-provisioning/SKILL.md) — use it when you only need to add
> GA4/GTM to a site without the full chain.

- **`505. Google GA4 Property Provision`** — creates a GA4 property + web stream under the
  **`FFC Supported Sites`** account (that's the real account name — not "Charities"/"Supported
  Charities"). Idempotent by stream `defaultUri`. Returns `G-XXXXXXXXXX`.
- **`503. Google GTM Provision`** — creates the container, seeds the GA4 tag, publishes. Needs the
  `tagmanager.edit.containerversions` scope on the DWD grant (already added).
- Wire both ids into `FFC-EX-<domain>/src/lib/analytics.config.ts` (PR).
- Both run via **domain-wide delegation**: the `ffc-workspace-admin` SA impersonates
  `clarkemoyer@freeforcharity.org`. Key comes from KV
  (`wr-all-cbm-google-workspace-service-account-key`).

## Phase 6 — WHMCS account + onboarding order ⏸

- **`204. WHMCS - Charity Onboard`** — creates the client, contacts, and onboarding order.
  **Defaults to `dry_run=true`**, and is **idempotent** (re-run reports `existing`/`skipped`). Read
  the redacted preview before flipping `dry_run=false`.
- Add **status-marker products** that describe what's now true (e.g. _Domain Registered in
  Cloudflare (Registrar)_, _Hosted by GitHub Pages_) — additive, alongside the onboarding product.
  Catalog adds via **`212. WHMCS - Product Add`**; cancel a mistaken order one at a time with
  **`211. WHMCS - Order Update`** (`action=cancel`).

## Phase 7 — Ongoing support

- Charities file template **08/09** → **`206. WHMCS - Issue → Ticket`**. Triage with **`209`**
  (tickets) / **`210`** (orders); reply with **`207. WHMCS - Ticket Respond`** (dry-run default).

## How to actually run a workflow (mechanics that trip agents)

- **New workflows must be merged to `main` before `workflow_dispatch` by filename works** — a fresh
  file on a branch dispatches `404`. Merge the PR first.
- **From a cloud session, dispatch through REST.** `gh workflow run` calls GraphQL, which the cloud
  GitHub proxy blocks (`HTTP 403: GitHub GraphQL is not available`). Use
  `gh api -X POST repos/FreeForCharity/FFC-Cloudflare-Automation/actions/workflows/<file>/dispatches -f ref=main -f 'inputs[k]=v'`.
- **All dispatch inputs must be strings.** `issue_number: "609"`, never `609` — a numeric value
  fails `422 Invalid value for input`.
- **From the web sandbox:** MCP GitHub tools **can** dispatch `workflow_dispatch` workflows and
  trigger `issues`-event workflows (create+assign an issue via MCP). MCP **cannot** approve
  environment gates — a human reviewer (`clarkemoyer`) approves those (UI → _Review deployments_, or
  `gh api … pending_deployments`).
- **Gates:** `cloudflare-prod-write`, `whmcs-prod`, `m365-prod`, `github-prod`, `google-prod-write`
  pause at `status: waiting`. The `*-read` envs, `zeffy-prod`, and `whmcs-prod-read` are ungated.
  `status: waiting` is the gate, not a failure.
- **Direct WHMCS read from the sandbox:** `az` device-auth → fetch `read-all-ffc-whmcs-*` secrets
  from KV → POST to the APIM gateway with the `Ocp-Apim-Subscription-Key` header (see `CLAUDE.md`).
- **Azure AD IAM writes are blocked by the harness** — hand credential fixes to a human with the
  exact `az` command from `docs/azure-oidc-federated-credentials.md`.
- Never push to `main`; PRs merge via the merge queue. Resolve Copilot review threads before
  queuing.

## Merged-application → shipped-charity checklist

- [ ] `221` → confirmed client id (not a masked-name guess)
- [ ] Domain in CF zone (`113`, or `102` when nothing was live on it), active
- [ ] `103` enforce-standard applied with M365 off (apex + `www` + mail DNS); the charity's own
      Microsoft/Google tenant records added via `105`/`122` — never the FFC tenant
- [ ] `701` provisioned `FFC-EX-<domain>`, Pages live over HTTPS, maintainer added
- [ ] `site.config.ts` rebranded from the application (PR merged, drift clean)
- [ ] `505` GA4 property + `503` GTM container, ids wired in `analytics.config.ts`
- [ ] `204` client + onboarding order + correct status markers (in `210` triage)
- [ ] Support path live (template 08/09 → `206`)
