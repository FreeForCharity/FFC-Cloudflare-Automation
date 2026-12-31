# Charity onboarding lifecycle (end-to-end runbook)

> **Pre-deployment volunteer access interlock:** Before a production Pages custom-domain bind, CNAME switch, apex/www DNS or nameserver activation, confirm the dedicated pre-deployment volunteer team's repository association has been revoked and absence verified. This includes manual Settings/API and other workflows, not just 120. If verification fails, stop; do not activate. See the [activation-path register and lifecycle](predeployment-volunteer-access.md). Preview-only deployment is not cutover. The volunteer grant rollout remains disabled until every applicable route is reviewed, guarded and tested; this instruction does not authorize access or DNS changes.


This is the single narrative that ties together the individual workflows used to bring a new charity
fully online: **domain → Cloudflare zone → M365 email → website → WHMCS account → ongoing support.**
Each phase links to its deep-dive doc; this page is the order, the hand-offs, and the "is this step
done?" checks.

Workflow numbers below are the display numbers shown in the Actions UI (the `NN.` name prefix),
**not the workflow file names** (the two differ — see the safety doc). For how safe each run is and
which ones pause for approval, see
[workflow-safety-and-approvals.md](workflow-safety-and-approvals.md).

> **This is not one-shot.** Several phases pause for a human to **approve an environment
> deployment** before the live step runs (the required reviewer is currently `clarkemoyer`), and the
> website-provision `repo` step is chained behind DNS approval. Expect the rhythm: _dispatch → wait
> for approval → continue_. Phases that gate are marked **⏸ waits for approval** below.

> **Unattended version:** [charity-lane-pipeline.md](charity-lane-pipeline.md) maps each phase onto
> the four-gate journey and says which steps the Onboarding Conductor runs without a human.

## Prerequisites & roles

- **Operator** (files/assigns issues, dispatches workflows): needs **write** access to this repo.
- **Approver** (approves environment deployments for `cloudflare-prod-write`, `whmcs-prod`,
  `github-prod`): a required reviewer, currently `clarkemoyer`. Live phases can't proceed without
  them.
- **Already configured (not per-charity):** Azure Key Vault holds every credential and workflows
  fetch them via OIDC (nothing secret in GitHub); Cloudflare, the M365 tenant, WHMCS, and the FFC
  website template are already connected.

## How work is requested

Admins rarely dispatch workflows by hand — the **issue templates** under `.github/ISSUE_TEMPLATE/`
are the front door. Filing (and, for provisioning, assigning) an issue triggers the matching
workflow. The relevant intake templates:

- **01 — Purchase & Add New .org Domain** → registrar purchase path.
- **03 — [ADMIN ONLY] Add Existing Domain to Cloudflare** → bring an existing domain under FFC.
- **02 — Website Request** / **07 — [ADMIN ONLY] Provision Website (Minimal)** → website repo + DNS.
- **08 — Support Request** / **09 — Break/Fix** → opens a WHMCS ticket (ongoing support).

## The lifecycle at a glance

```
(0) Status check ──► (1) Domain in Cloudflare ──► (2) Standard DNS + M365 ──►
(3) Website repo + Pages ──► (4) WHMCS account + order ──► (5) Ongoing support
                                                   └──► (R) Reconcile / audit (anytime)
```

---

## Phase 0 — Status check (always start here)

- **Find the application by domain FIRST.** Run **221. WHMCS - Application Search** with the domain
  (or org-name) as the query to get the **client id** and read the application (org name, mission,
  desired domain, legal status). Do **not** try to identify the application from the masked triage
  tables (209/210): those show the **applicant's personal first name**, not the org — matching on a
  name guessed from the org name finds the wrong charity (this is exactly what happened on the first
  full-chain run; see [retro](restored-radiance-first-fullchain-retro.md)). The org name lives only
  in the mission text (a product custom field); use **219. WHMCS - Application Detail** for the full
  per-client view once you have the id.
- **Gate 1/2 verdicts for every Pending order:** **232. WHMCS - Charity-Lane Verdicts** (read-only,
  ungated `whmcs-prod-read`) checks each Pending pid 16 / 33 / 40 order against the
  machine-checkable inventory section 5 checks and reports `ACCEPT` / `NEED_INFO` / `ESCALATE` with
  reason codes (catalog in its `charity-lane-verdicts.json` artifact). Every order is also screened
  with FraudLabs Pro the way 228 does it; only a FraudLabs `APPROVE` status can leave an `ACCEPT`
  (the score is reported, never decisive), and a failed lookup is `ESCALATE` (`FRAUD_CHECK_FAILED`).
  It accepts nothing; acceptance stays with 211 / 226 under the `whmcs-prod` gate.
- **Run:** **101. Domain - Status (All Sources)** — read-only across **Cloudflare + M365** (it is
  the `[CF+M365]` workflow and does not query WHMCS). To check for an existing **WHMCS**
  client/domain, run **104. Domain - Export Inventory** (which includes WHMCS) or a WHMCS export
  (30).
- **⚠️ Do not run 101 for an external charity's domain.** Its `m365` job has no skip input and
  always runs against the **FFC tenant** under the `m365-prod` gate, and external domains do not go
  through FFC's M365. For a charity domain, check the zone with a public DNS lookup instead: after
  purchase the nameservers read `ns1.freeforcharity.org` / `ns2.freeforcharity.org`. If a 101 run is
  already waiting, cancel it or reject its `m365-prod` gate.
- **Why:** establishes the starting state so you don't re-create a zone, double-onboard, or process
  the wrong charity's application.
- **Done when:** you have the confirmed WHMCS client id for the domain, and you know whether the
  domain already has a Cloudflare zone and M365 presence (via 01).

## Phase 1 — Domain under FFC Cloudflare ⏸ waits for approval

Pick the path that matches the domain's origin:

- **New domain (FFC buys it):** file template **01**; **113. Domain - Registrar Search / Check /
  Register** handles availability, purchase, and zone creation. Live registration needs
  `mode=execute-register` **and** a typed `confirm_domain` match. See
  [cloudflare-domain-registration.md](cloudflare-domain-registration.md).
- **Existing domain (transfer in / point NS):** file template **03**, then **102. Domain - Add to
  FFC Cloudflare + WHMCS Nameservers** creates the zone and, unless told not to, repoints the
  nameservers. **Only for a domain with no live website and no mail in use.** 102 copies no old
  records, so a live site and its email stop. For a live one follow step 4 of the `ffc-cutover`
  skill (`.claude/skills/ffc-cutover/SKILL.md`). For full registrar transfers, see
  [domain-transfer-automation.md](domain-transfer-automation.md) (preflight **14** → EPP probe
  **16** → post-transfer verify **25**).
- **Done when:** the Cloudflare zone exists and is active (nameservers delegated). Re-run **01** to
  confirm.

## Phase 2 — Standard DNS + email records (charity's own tenant) ⏸ waits for approval

> **FFC never hosts a charity's email in the FFC Microsoft 365 tenant — it is for FFC's internal
> projects only.** Every charity applies for and owns **its own** email tenant (Microsoft 365
> nonprofit grant, or Google Workspace for Nonprofits), with FFC's help. The `3xx` **M365 (FFC
> Tenant)** workflows are **never run for an external charity**: a domain verifies in only **one**
> Microsoft tenant, so `305` would lock the charity's domain into FFC's tenant. A charity that wants
> that automation may **copy** the workflows to run against their own tenant. See the
> internal-vs-external section in [m365-domain-and-dkim.md](m365-domain-and-dkim.md). The charity
> adds the domain in their own Microsoft or Google admin console; FFC only writes DNS records (`103`
> with its default M365-off setting, or `105` for their tenant-specific verification TXT / DKIM / MX
> records) — or invites their contact as a zone-scoped Cloudflare Domain Admin with **122.
> Cloudflare - Zone Member Add** so they self-serve DNS.

- **Run (dry-run first):** **103. Domain - Enforce Standard (GitHub Apex + M365)**. This applies the
  FFC-standard records — GitHub Pages apex A/AAAA + `www` CNAME — and can enable DKIM. It **defaults
  to `dry_run=true`**; read the preview, then re-run with `dry_run=false` and approve the
  `cloudflare-prod-write` gate. **Note:** its `exo_check`/`exo_enable` jobs act on the **FFC
  tenant's** Exchange Online (DKIM create/enable), so they run **only** with `manage_m365=true` —
  **never set it for a charity.** Mail records (MX/SPF/service records) are written **only** for a
  domain listed in `data/mail-providers.json`, for the provider listed there (`Microsoft365` or
  `Google`); an unlisted domain's mail is left alone. List a charity's domain with **its own**
  provider first, or pass `github_pages_only=true` and add their mail records with **105** — never
  let a Google Workspace charity's domain receive Microsoft 365 MX/SPF. See
  [enforce-standard-workflow.md](enforce-standard-workflow.md).
- **Charity's own tenant:** once the charity has added the domain in their own Microsoft 365 or
  Google Workspace admin console, add the records that console gives them with **105**. The FFC
  tenant workflows (`301`–`306`, including **305. M365 (FFC Tenant) - Add Tenant Domain (INTERNAL
  ONLY)**) are for FFC's internal domains only and are not part of charity onboarding.
- **Done when:** **107. DNS - Audit Compliance** reports the domain compliant, and DKIM validates.

## Phase 3 — Website repo + GitHub Pages ⏸ waits for approval

- **Trigger:** file template **02** (full metadata: org name, footer contact, board, socials) or
  **07** (admin-minimal, domain only) and **assign** the issue — assignment fires **701. Website -
  Provision**.
- **What it does:** creates `FFC-EX-<domain>` from the FFC template, enables GitHub Pages, adds the
  Technical POC as a `maintain` collaborator, and — only if the zone is in FFC Cloudflare — enforces
  apex + `www` Pages DNS. The `repo` job is **chained behind** the `dns` approval, so the repo is
  created only after the DNS repoint is approved (`cloudflare-prod-write` + `github-prod` gates).
- **Gotcha:** in issue-form bodies, keep all prose **above** the `###` field headings — trailing
  text is slurped into the last field and can silently drop the maintainer login.
- **Optional (migrating an existing WordPress site):** **702. FFC-EX Clone + Deploy** mirrors the
  live site into the repo and opens a **draft PR** (never pushes to the default branch). See
  [ffc-ex-static-clone-runbook.md](ffc-ex-static-clone-runbook.md) and the
  [fidelity audit](ffc-ex-clone-fidelity-audit.md) before cutover.
- **Done when:** the repo exists, Pages serves the apex over HTTPS, and the maintainer has access.

## Phase 3b — Custom-domain cutover for an existing site ⏸ waits for approval

Use this when the `FFC-EX-<repo>` site is already live on its default `freeforcharity.github.io` URL
and the domain is new or newly in FFC Cloudflare. Validated end to end on 2026-11-03 for
`shawspousesclub.org`. If the charity has an **existing live site** that this one replaces, do the
`ffc-cutover` skill (`.claude/skills/ffc-cutover/SKILL.md`) instead of steps 4 to 7: comparison
first, and the site pull request merges **before** 120, so visitors never get a half-built page. Buy
the domain **after** the site works on the default URL.

1. **Register** with **113**. Even `mode=check` waits on `cloudflare-prod-write`, so to avoid a
   second approval go straight to `mode=execute-register` with `confirm_domain`, `auto_renew=true`
   and the default `max_registration_cost` cap. The script still checks availability and refuses
   anything over the cap before it buys. The zone appears with FFC's nameservers within a minute.
2. **Point DNS** with **103**, `github_pages_only=true` (M365 stays off), dry run first. A clean
   preview for a fresh zone is exactly 9 creates (4 A, 4 AAAA, `www` CNAME to
   `freeforcharity.github.io`, all DNS-only). Then re-run with `dry_run=false`.
   - **103 runs one at a time.** A forgotten dry run for another domain sitting at its gate blocks
     every later 103 run (`status: pending`). Look for an older waiting 103 run before assuming the
     new one is stuck.
3. **Make the repo name match the domain.** **120** derives the repo as `FFC-EX-<domain>`. If the
   site lives in a repo named for another domain (e.g. `FFC-EX-shawspousesclub.com` serving `.org`),
   rename it in Settings → General first. GitHub redirects the old name. The sandbox proxy cannot
   rename repos or touch Pages settings, so this is a human step.
4. **Open the site PR**: add `public/CNAME`, set `siteConfig.url` to `https://<domain>`, and update
   both `security.txt` copies and `public/site-profile.json`. `check:drift` flags any copy still on
   the template URL.
5. **Bind and merge back to back.** Once `public/CNAME` is on `main`, the build uses an empty
   basePath, so the `freeforcharity.github.io/<repo>/` URL breaks until Pages has the custom domain.
   Run **120** with `domains=<domain>` (never blank, which means every domain in
   `config/ffc-ex-cutover-domains.json`), `skip_cname=true` (the PR carries the CNAME),
   `dry_run=false`, and DNS left on. On a zone 103 already set, its DNS step reports
   `Already correct` and changes nothing. It must still succeed, because the bind + smoke job only
   runs after it. Then merge the PR.
   - If the PR merges first, that deploy's own smoke check targets the `github.io` URL and fails on
     the manifest icons ("resolves outside the deployment base"). That is a timing artefact, not a
     site bug. Re-run the deploy after 120 has bound the domain.
6. **Enforce HTTPS** once the certificate is issued and covers both the apex and `www`. 120's last
   step tries for 10 minutes; if it is still not done it fails the run and opens a follow-up issue
   on the FFC-EX repo. Until it is on, `http://` serves 200 instead of redirecting. Track it to the
   end with the `pages-custom-domain-https` skill
   (`.claude/skills/pages-custom-domain-https/SKILL.md`).
7. **Verify**: **121** with `domains=<domain>` and `marker=<charity name>`. Then check that
   `http://` and `www` both 301 to `https://<domain>/`, that every sitemap URL returns 200, and that
   canonical / og:url are on the domain. Finally, a green deploy smoke check on `main`.

- **Done when:** the deploy smoke check on `main` is green against the custom domain, 121 passes,
  and Settings → Pages shows "DNS check successful" with Enforce HTTPS ticked.

## Phase 4 — WHMCS account + onboarding order ⏸ waits for approval

- **Run (dry-run first):** **204. WHMCS - Charity Onboard** — creates one WHMCS client, adds the
  primary + any secondary contacts (with routing/sub-account flags), and places the onboarding order
  (pre-501c3 vs 501c3 product). It **defaults to `dry_run=true`** (redacted preview, no writes) and
  is **idempotent** — re-running dedupes and reports `existing`/`skipped` rather than creating
  duplicates. See [whmcs-charity-onboarding.md](whmcs-charity-onboarding.md).
- **Catalog note:** if a needed product/status-marker doesn't exist yet, add it with **212. WHMCS -
  Product Add** (`config/whmcs-catalog-products.json`, dry-run default). See
  [whmcs-product-catalog.md](whmcs-product-catalog.md).
- **Pick the products that match the charity's true state.** Status-marker products are additive and
  describe what's actually true — e.g. _Domain Registered in Cloudflare (Registrar)_ (the registrar
  path in Phase 1) is distinct from a DNS-only zone, and _Hosted by GitHub Pages_ is distinct from
  the legacy WordPress hosting products. Assign the markers that apply alongside the onboarding
  product rather than instead of it.
- **Done when:** the dry-run preview is correct, the live run reports the client id + order id, and
  the order shows in **210. WHMCS - Orders Triage**.

## Phase 5 — Ongoing support ⏸ waits for approval

- Charities (or admins) file template **08 (Support Request)** / **09 (Break/Fix)**, which open a
  WHMCS ticket via **206. WHMCS - Issue → Ticket** (one-way GitHub → WHMCS).
- Operators surface the backlog with **209. WHMCS - Tickets Triage** (and **41** for orders), then
  reply with **207. WHMCS - Ticket Respond** (templated, dry-run default; a live client-visible
  reply needs a real WHMCS admin username). See [whmcs-support-tickets.md](whmcs-support-tickets.md)
  and [whmcs-orders.md](whmcs-orders.md).
- **Eligibility:** support/hosting is for US nonprofits; international orgs are referred to TechSoup
  (see the support-tickets doc).

## (R) Reconcile / audit — anytime

- **104. Domain - Export Inventory (All Sources)** cross-checks Cloudflare, M365, WHMCS, and WPMUDEV
  for drift (orphaned zones, DNS without an active site, billing mismatches). See
  [domain-inventory-reconciliation.md](domain-inventory-reconciliation.md).
- **Donations:** reconcile WHMCS transactions against Zeffy using **213. WHMCS → Zeffy Import
  Draft** and the read-only Zeffy exports **44–46** (see [zeffy-api.md](zeffy-api.md)).

## Unhappy paths

- **Zone already exists** (Phase 0/1 shows a Cloudflare zone): skip creation. With no live website,
  go to Phase 2 enforce-standard to true-up the records. With one, change nothing: 103 would point
  it at GitHub, so use the `ffc-cutover` skill. Don't re-run 02/09 against an existing zone.
- **Email domain verification pending** (Phase 2): the charity's own Microsoft 365 or Google
  Workspace admin console shows the domain unverified until the records FFC added with **105**
  propagate. Check the records with a public DNS lookup (not **101**, which queries the FFC tenant)
  and have the charity re-run verification in _their_ admin console; they enable DKIM there once the
  domain verifies. Do **not** use **301**/**304** here — those act on the FFC tenant, which is for
  FFC's internal projects only.
- **Maintainer login dropped** (Phase 3): if the provision run logs
  `Skipping invalid GitHub username for maintainer`, the issue body almost certainly had prose
  **after** the last `###` field (it gets slurped into the field value). Fix the body and re-assign,
  or add the collaborator with **729. Repo - Add Collaborator**.
- **Dry-run preview looks wrong** (any write phase): do **not** flip `dry_run=false`. The preview is
  the redacted exact request — fix the intake issue/config and re-run dry first.
- **Run stuck at `status: waiting`:** that's the environment approval gate, not a failure. Ping the
  approver (`clarkemoyer`); the job resumes when approved.

## Rollback / recovery notes

- **DNS:** most DNS-changing workflows preview first (`dry_run=true`), but **102 does not**. Save
  the zone with 109 before any change. To put records back, use the Cloudflare dashboard: 105 can't
  restore a proxied record, and setting one A record rewrites every A record at that name. The full
  way back is in the `ffc-cutover` skill, step 4.
- **Website repo:** **27** and **15** never force the default branch — repo content lands via PR /
  template, so revert by closing the PR or deleting the repo before cutover.
- **WHMCS:** onboarding is idempotent; a mistaken order is cancelled one at a time with **211.
  WHMCS - Order Update** (`action=cancel`, dry-run default).
- **Domain registration (#12)** and **collaborator add (#98)** are **not** reversible by a workflow
  — treat their typed-confirm / live-default behavior accordingly.

## Worked example

Bringing `examplecharity.org` online from scratch:

1. A public DNS lookup confirms no existing zone for the domain (not **101**, whose `m365` job
   queries the FFC tenant); **104. Export Inventory** confirms no WHMCS client. Clear to onboard.
2. File **template 01** to buy the domain → **12. Registrar Register** with `mode=execute-register`
   and `confirm_domain=examplecharity.org` → ⏸ approve `cloudflare-prod-write` → zone created.
3. **03. Enforce Standard** (leave `manage_m365` off), dry-run → review the planned GitHub Pages
   records (plus mail records only if the domain is listed in `data/mail-providers.json` with the
   charity's own provider) → re-run with `dry_run=false` → ⏸ approve → records applied. The charity
   sets up email in **their own** Microsoft 365 or Google Workspace tenant; FFC adds the records it
   gives them with **105**. (Never 305/304 — the FFC tenant is internal only.)
4. File and **assign template 02** → **701. Website - Provision** → ⏸ approve DNS; the chained
   `repo` job then creates `FFC-EX-examplecharity.org`, enables Pages, and adds the maintainer.
5. **204. WHMCS - Charity Onboard** dry-run → confirm the client/contacts/order preview →
   `dry_run=false` → ⏸ approve `whmcs-prod` → client + order created; add the _Hosted by GitHub
   Pages_ status marker (**43**).
6. Done. Future tickets arrive via **template 08/09** → triage/respond with **38/39**.
