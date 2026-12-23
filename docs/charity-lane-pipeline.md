# Charity-lane pipeline: unattended onboarding from application to preview

**Status: TESTING PERIOD.** Adopted by Clarke on 2026-10-11 and under test until the charity-lane
epic [#1618](https://github.com/FreeForCharity/FFC-Cloudflare-Automation/issues/1618) (label
`epic:charity-lane`) shows every step working end to end on real charities. The epic's tracker is
the live record of which steps work today; this page is the design.

**Constraint (Clarke, 2026-10-11):** the pipeline runs on capabilities and credentials that already
exist: no new GitHub environments, no new tokens, no new cloud environments.

This is the automated version of ffcadmin's four-gate journey. The journey itself (policy, gates,
proof fields) stays authoritative in FFC-IN-ffcadmin.org:
[gated-journey-operator-runbook.md](https://github.com/FreeForCharity/FFC-IN-ffcadmin.org/blob/main/docs/gated-journey-operator-runbook.md)
and
[application-prerequisites-inventory.md §4a/4b](https://github.com/FreeForCharity/FFC-IN-ffcadmin.org/blob/main/docs/application-prerequisites-inventory.md).
This page says **who does each step without a human**, through which workflow, and where it stops.

## Why it can run unattended

These are new or small charity sites. Nothing a non-technical reviewer can judge exists until the
site is running at a real URL. Code review is not how a charity reviews a website. The meaningful
human review is the charity looking at its finished site on the GitHub Pages default URL. So every
step up to that point is automated, and a human is pulled in only for a **real problem** (below) or
a **Tier 2** action.

## Three roles

"Tier 1" and "Tier 2" in this document always mean the **action** classes from
[human-intervention-map.md](human-intervention-map.md) (Tier 2 = money, a live site's DNS, cancels,
deletes, identity). The actors are named roles:

| Role                          | Who                                                                             | Does                                                                                                                       |
| ----------------------------- | ------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------- |
| Workers                       | The Agentic OS Cloud Worker routine, picking up tagged items                    | Narrow, well-understood work: write a charity's site content and hand it to the conductor                                  |
| Onboarding Conductor          | The `FFC Conductor` routine (brief: `.claude/routines/onboarding-conductor.md`) | Runs the four gates: decides applications, queues workers, delivers content, validates the preview, prepares DNS           |
| Clarke                        | Phone                                                                           | Only Tier 2 actions and real problems, as numbered `DECISION NEEDED:` lines on the conductor ledger (#1608)                |
| Platform (internal lane only) | Platform Conductor                                                              | Reviews and lands PRs to this hub and to `FFC-IN-*` repos under the AGENTS.md merge rules. Reserved lanes stay with Clarke |

Workers run on their own schedule rather than as subagents inside the conductor's session. That
keeps the builder and the checker separate, isolates a failed build from the conductor's run, and
gives each build its own session as an audit trail (Clarke, 2026-10-11).

### Two lanes, split by where a change lands

- **Charity lane (`FFC-EX-*`, WHMCS orders, charity tickets):** the Onboarding Conductor acts on its
  own, inside the gate policy.
- **Internal lane (this hub, `FFC-IN-*`):** the Onboarding Conductor never pushes to or merges in
  these repos. When the pipeline needs a change here, it opens a PR, and the Platform Conductor (or
  Clarke, for reserved lanes) lands it.

A cloud session can only reach the repos attached to it, so every write into an `FFC-EX-*` repo goes
through a hub workflow that refuses any repo outside `FFC-EX-*`.

## The flow

```mermaid
flowchart TD
  A[232 verdicts<br/>pending pid 16/33/40] --> B{Verdict}
  B -- ACCEPT --> C[226 approve / 211 accept<br/>via gate script]
  B -- NEED_INFO --> N[205 onboarding_need_info ticket<br/>via gate script]
  B -- ESCALATE --> X[DECISION NEEDED]
  C --> D[ffcadmin WHMCS Intake sync<br/>kind:intake work order]
  D --> Q[Hub item CHARITY-LANE<br/>lane:build-ready]
  Q --> F[701 provision on default Pages URL<br/>via gate script]
  Q --> W[Cloud Worker claims item<br/>writes content to a hub branch]
  W --> G[707 content apply<br/>via gate script]
  F --> G
  G --> H[Gate 3 validation<br/>all machine rows PASS?]
  H -- no --> Q
  H -- yes --> I[205 preview_ready ticket<br/>via gate script]
  I --> J{Charity reply}
  J -- changes --> Q
  J -- approved --> K[Gate 3 complete<br/>charity may order domain]
  K --> L[Gate 4 domain order 39/41]
  L -. accept = money .-> X
  L --> M{New domain,<br/>no live site?}
  M -- yes --> O[103 Pages apex<br/>via gate script + live-site check]
  M -- live site exists --> P[READY FOR CUTOVER<br/>DECISION NEEDED]
```

### Gate 1: application decision

1. **Verdicts:** the conductor dispatches `232. WHMCS - Charity-Lane Verdicts` (ungated,
   `whmcs-prod-read`). It returns one PII-free row per Pending pid 16 / 33 order: ACCEPT, NEED_INFO
   or ESCALATE, with reason codes. The checks are the machine-checkable part of the inventory §5
   set: organization Facebook and LinkedIn pages answer (a well-formed LinkedIn organization page
   that LinkedIn will not show a bot is INFO, not a blocker, since 2026-11-12), the ToS and US
   attestations are ticked, the track matches the legal-status answer, the EIN is present (and a
   confirmed 501(c)(3) for pid 33), and there is no duplicate client, org or domain. Every order is
   then screened with FraudLabs Pro exactly as `228` does it (228's `fraudlabspro-prod-read`
   environment and key), deciding on the FraudLabs status alone: `APPROVE` passes, `REJECT` is
   ESCALATE `FRAUD_FLAGGED`, `REVIEW` is ESCALATE `FRAUD_REVIEW`, and a failed or missing lookup is
   ESCALATE `FRAUD_CHECK_FAILED`. The score is reported but never decisive: a high score on a $0
   onboarding order is the documented false-positive pattern (#813). The decision table is the
   `finalize` job's; the WHMCS job's own report is unscreened and is transport only.

   **Pre-acceptance completeness review (since 2026-11-13, blocking).** Orders 875 and 876 were
   accepted with admin links in required fields, one person in all three officer slots and a GitHub
   username that does not exist, because nothing checked the website half of the application.
   Clarke: "Make sure that we are absolutely not approving applications that are not complete." So
   every pid 16 / 33 row also runs `scripts/charity-lane-completeness.ps1`, the inventory §5
   standard in one place:
   - every required website field answered with a usable value, read exactly as `234` reads it (an
     admin, dashboard, login or generic home-page link counts as unanswered): legal name, mission,
     founding year, footer email / phone / city & state, template choice, domain ownership, tagline,
     descriptions, program 1, Facebook and LinkedIn pages, maintainer GitHub username, the three
     officers' website names, and for pid 33 the Zeffy, Idealist and Candid links;
   - the Zeffy, Idealist, Candid and current-website links open (404 / 410 = NEED_INFO; any other
     failure = ESCALATE `LINK_UNVERIFIED`; Zeffy's Cloudflare managed challenge is INFO
     `LINK_BOT_WALL`, as LinkedIn's 999 is);
   - the maintainer's GitHub account exists (`GITHUB_USER_NOT_FOUND`; a failed lookup is ESCALATE);
   - three different officers (`OFFICERS_NOT_DISTINCT`), each with their own personal LinkedIn
     profile (`OFFICER_LINKEDIN_*`), and the officers' consent ticked.

   A row with no review is ESCALATE `COMPLETENESS_NOT_CHECKED`. Each NEED_INFO code carries the
   plain-English `applicant` line the need-info ticket uses. `226 approve` runs the same review for
   every order it is asked to accept and refuses (and fails the run) on any blocking code, so a
   by-hand accept is gated too. The one exception is an order Clarke adjudicated himself, on an
   application filed on the older form (Clarke, 2026-11-13: accept the order, then immediately send
   a follow-up ticket with the preview URL and the gaps). Such an order is listed in
   `config/charity-lane-adjudicated-orders.json`, by order id and date only, through a PR merged on
   his approval. `226` still runs the review, accepts the order as `accepted-adjudicated` with its
   gap codes and the applicant fix list in the accept results, and warns that the
   `onboarding_accepted_gaps` ticket is owed. The conductor sends that ticket in the same pass.
   Adjudication covers completeness gaps only, never a fraud, sanctions or eligibility finding. The
   content half of §5b (does the current website describe the same organization, mission and leaders
   as the application) is a judgment, so the conductor does it before every accept (routine step 2).

   **Officer LinkedIn check, by web search only (Clarke, 2026-12-13).** The completeness review only
   proves each officer link is a well-formed `/in/` profile URL. Whether the profile is real and
   belongs to the named officer is part of the §5b judgment, and it is checked through public web
   search, never by opening LinkedIn. LinkedIn's User Agreement (section 8.2) bans bots, scrapers
   and browser add-ons on its site, so no workflow, script or agent fetches, crawls or drives a
   browser to a LinkedIn profile, including in Clarke's signed-in browser. For each officer:
   1. Search the web for `"<officer name>" site:linkedin.com/in`, and again with the organization
      name or city added.
   2. **MATCH:** the application's exact profile URL appears in the results under the same name.
      Note it and move on. A headline that names the charity or its field is a bonus, not a
      requirement.
   3. **NOT INDEXED:** no result for that URL. Many profiles are private or unindexed, so this alone
      never blocks or declines. List the officer and link for Clarke to open himself.
   4. **MISMATCH:** the URL is indexed under a different name, or one person appears under several
      officer names. Escalate to Clarke. It is never a decline on its own (see the "never decline"
      rule).

   Record the result in the private review thread, not in this public repo. Write officer names and
   profile links only there. A sign-in based "Verify with LinkedIn" link for officers (the Verified
   on LinkedIn API) is planned as the stronger check; nothing is built for it yet.

2. **Decide:**
   - **ACCEPT:** `226` in `approve` mode with exactly that one order id, through the gate script
     (rule `226-approve-one`). `226 approve` sends WHMCS's acceptance email. At most three accepts
     per run during the testing period. Accepts Clarke has already cleared (adjudicated orders, or a
     fresh ACCEPT he asked to send) may go up to ten in one run under rule `226-approve-batch`
     (Clarke, 2026-11-16), so one approval covers them; 226 still reviews each order separately.
   - **NEED_INFO:** `205` with the `onboarding_need_info` template and a plain-English list of the
     missing items (rule `205-templated`), at most once per order per week. The order stays Pending
     and is re-checked next run.
   - **ESCALATE:** a `DECISION NEEDED` line. Cancels and fraud marks stay Tier 2.
3. Acceptance turns the service **Active**, and **the accept starts the site build** (Clarke,
   2026-11-29: "We build by automation"). For every order it accepted, `226 approve` dispatches
   `701` on `main` with the application's own website fields (read exactly as `234` reads them),
   `skip_dns=true`, and the applicant's GitHub username as `technical_poc_github_username`, which
   701 grants `maintain` on the new repo and greets in its first issue. 701 still waits at its
   `github-prod` gate. An order with no usable desired-domain answer is accepted but not built; the
   run warns and the domain is found per Gate 3 step 2. A repo that already exists is not rebuilt.
   ffcadmin's `WHMCS Intake` sync (daily 08:00 UTC) still opens the `kind:intake` work order, which
   carries the Gate 3 checklist. ffcadmin's volunteer-assignment hand-off (`verify-assignment` →
   `trigger-provisioning`) never started a build: it has no token configured, no work order is
   assigned, and the work order body carries no domain.

### Gate 2: website order (pid 40)

Same loop for Pending pid 40 orders. The 232 verdict confirms the referenced pid 16/33 service is
**Active**; an ACCEPT goes through `211 action=accept` (rule `211-accept-one`). Automation-placed
marker orders from `224` need no gate.

### Gate 3: build and validate on the default Pages URL

1. **Queue:** for each accepted charity the conductor keeps exactly one hub issue titled
   `[CHARITY-LANE] <domain or org>` labelled `charity-lane` and `lane:build-ready`, linking the
   ffcadmin work order. Labels move it through `lane:building`, `lane:built` and `lane:validate`.
2. **Repo name:** `FFC-EX-<domain>` from the application's desired domain. Since 2026-10-14 pid 33
   asks it (optional `desired-domain`, "Your website domain"); when it is blank the conductor first
   searches for an existing site (750's EIN-based query, then a web search) and otherwise sends an
   `onboarding_need_info` ticket asking for the domain; it never guesses. A charity found to have
   its own live site is provisioned with 701 `skip_dns=true` and follows the ready-for-cutover path.
3. **Provision:** `701. Website - Provision` with `dry_run=false` through the gate script (rule
   `701-provision`). A charity at this gate has no FFC zone yet, so 701 publishes on
   `https://freeforcharity.github.io/FFC-EX-<domain>/` and skips DNS.
4. **Content:** the Cloud Worker claims the item, builds `src/lib/site.config.ts` from the
   application (ffcadmin's footer bridge, fail-closed) and page data under `src/data/`, and pushes
   the files to the hub branch `claude/site-content/<domain>`. That branch is transport only and is
   never merged. The conductor then delivers it with `707. Website - Content Apply`, which opens a
   PR in the `FFC-EX-*` repo and accepts only allowlisted content paths. 707 then waits for the
   site's own CI and merges the PR when every check passed (G3.3b, #1626); otherwise it leaves the
   PR open and prints the reason, which the conductor raises as a decision.
5. **Validate:** ffcadmin's `Gate 3 Auto-Validation` checks HTTP 200, the footer markers, viewport
   and broken asset paths. With FFC-IN-ffcadmin.org#1448, CI status, required sections, a 375px
   pass, console errors and accessibility become PASS/FAIL rows too, and only the charity's approval
   stays MANUAL. The Cloud Worker runs it and posts the table on the hub item. A FAIL goes back to
   the worker; a second consecutive FAIL on the same row is a real problem. One exception: when the
   only FAIL is CI and the only failing workflow it lists is the site's `Security Audit`, the worker
   can't fix it, because dependencies are outside its content paths. The conductor runs workflow 751
   once for the repo (#1641, rule `751-overrides-sync` in #1644), which opens a PR syncing the
   site's `pnpm.overrides` and `next` floor to its template, and the item waits for that PR.
6. **Charity review:** when every machine row passes, the conductor sends `205` with the
   `preview_ready` template and the preview URL. Workflow `233. WHMCS - Charity-Lane Ticket Reply`
   (ungated, `subject_prefix=[Website Preview]`) classifies the charity's reply as APPROVED,
   CHANGES, UNCLEAR or NO_REPLY without printing its text (#1638), and fails closed toward UNCLEAR.
   APPROVED completes Gate 3, and the charity may order its domain. CHANGES go back to the worker
   (how the change text reaches the worker is an open decision on #1618). UNCLEAR, or no reply after
   14 days, is a decision. See [whmcs-support-tickets.md](whmcs-support-tickets.md).

### Gate 4: domain and DNS

- The domain order (pid 39 register, pid 41 transfer) is FFC's first spend. `225` (ungated) verifies
  the order's Pages URL. **Accepting it stays Tier 2**: the conductor posts the verified order as
  `DECISION NEEDED`.
- **New domain, no live site:** once the zone is in FFC Cloudflare, the conductor runs `103` with
  `github_pages_only=true` and M365 left off (rule `103-pages-apex` refuses `manage_m365=true`),
  then the `CNAME` change in the `FFC-EX-*` repo. That run skips setting the domain on the repo, so
  a person sets it in Settings → Pages; the site is live only when it answers 200 with its own
  title. The gate script runs a live-site check first and refuses if the apex or `www` already
  points outside GitHub Pages or answers from a non-GitHub server. Mail records are left to the
  charity's own tenant (lifecycle Phase 2).
- **Domain already serving a live site:** the conductor stops at **ready for cutover**: `121`
  preflight READY, preview approved by the charity. That is plumbing only: the cutover itself
  (`120`) is Tier 2 and also waits for the comparison in the `ffc-cutover` skill.

## Queue labels

Each charity has one hub issue, `[CHARITY-LANE] <domain or org>`, labelled `charity-lane` plus
exactly one lane label. Every transition removes the previous lane label.

| Label                 | Meaning                                                      | Set by    | Next                                         |
| --------------------- | ------------------------------------------------------------ | --------- | -------------------------------------------- |
| `lane:build-ready`    | Accepted; waiting for the Cloud Worker                       | conductor | `lane:building`                              |
| `lane:building`       | A worker has claimed it (lease in a claim comment)           | worker    | `lane:built`, `lane:needs-info`              |
| `lane:needs-info`     | The application is missing data; `onboarding_need_info` sent | worker    | `lane:build-ready` once the data changes     |
| `lane:built`          | Content is on `claude/site-content/<domain>`                 | worker    | `lane:validate` after 707 delivers and lands |
| `lane:validate`       | Preview is live; Gate 3 checks running                       | conductor | `lane:charity-review`, or back to build      |
| `lane:charity-review` | `preview_ready` ticket sent; waiting for the charity         | conductor | `lane:gate3-done`, or back to build          |
| `lane:gate3-done`     | The charity approved its preview                             | conductor | Gate 4                                       |
| `lane:live`           | Brand-new domain serving the site on its apex                | conductor | (done)                                       |

## Gate clearing

Clarke authorized the conductor (2026-10-11) to clear environment gates for these steps on the
existing reviewer environments. It does so **only** through `scripts/charity_lane_gate.py`, against
`config/charity-lane-gate-policy.json`:

- The script checks the request against one rule. Inputs are a closed set with enum, pattern and
  length limits; anything unlisted is refused before dispatch.
- It dispatches the run itself, identifies exactly that run, and approves only the environments the
  rule lists. It never approves a run it did not dispatch.
- Cloudflare writes also need the live-site check to pass.
- Every use posts an audit comment on #1608 (contact inputs redacted). Refusals are left waiting for
  Clarke.
- Never allowed: `211` cancel or fraud, `226` reconcile or multi-order approve, `113` register,
  `120` cutover, accepting a domain order, any `m365-prod` write.

The policy file is the authority; changing it changes what an unattended agent may approve, so it is
a policy change for Clarke. `.claude/settings.json` allows only the script's subcommands, not raw
`pending_deployments` calls.

**Since 2026-11-12 the script runs inside GitHub Actions as workflow 753** (gate broker,
[charity-intake-autonomy.md](charity-intake-autonomy.md)), because cloud sessions cannot approve
gates and the local Conductor is retired. A session or scheduled task asks for a gated step by
dispatching `753-charity-lane-gate-broker.yml` with `mode=run`, `rule=<id>` and `inputs_json`. 753
also runs Gate 1/2 itself every day (`advance`: 232, then up to three accepts) and the weekly sites
list (`sequence weekly-sites-list`).

## Real problems (the only escalations)

- An ESCALATE verdict, an ineligible applicant, or a fraud flag.
- The same validation row failing twice in a row, or a worker run that ends without delivering.
- A gate-script refusal, or a waiting gate the conductor did not dispatch.
- Anything Tier 2: money (domain orders), a live site's DNS, cancels, deletes, identity or
  permission changes, anything in the internal lane's reserved paths.

## Cloud facts that shape this (measured 2026-10-11)

- `gh workflow run` fails in cloud sessions because it calls GraphQL; dispatch through
  `gh api -X POST …/actions/workflows/<file>/dispatches`.
- A cloud session reaches only its attached repos, so the hub is the only writer into new `FFC-EX-*`
  repos.
- Repo hooks and settings load in a single-repo cloud session; a multi-repo session reads no repo
  settings.

## Components

| Piece                             | Where                                                                                   | PR                       |
| --------------------------------- | --------------------------------------------------------------------------------------- | ------------------------ |
| Design (this page)                | `docs/charity-lane-pipeline.md`                                                         | #1617, #1624             |
| Gate 1/2 verdicts                 | `232-whmcs-charity-lane-verdicts.yml`                                                   | #1620                    |
| Gate clearing                     | `scripts/charity_lane_gate.py`, `config/charity-lane-gate-policy.json`                  | #1621, #1627             |
| Conductor brief                   | `.claude/routines/onboarding-conductor.md`                                              | #1622, #1625, #1630      |
| Content delivery                  | `707-website-content-apply.yml`; `205` templates                                        | #1623                    |
| Land content PRs (G3.3b)          | `707` waits for the site's CI, then merges                                              | #1626                    |
| Worker brief and queue            | `.claude/routines/site-builder.md`                                                      | #1625                    |
| Duplicate lookup                  | `750-charity-lane-lookup.yml`, `scripts/charity_lane_lookup.py`                         | #1628                    |
| Existing live site: build, no DNS | `701` input `skip_dns`                                                                  | #1631                    |
| Onboarding need-info ticket       | `onboarding_need_info` in `config/whmcs-ticket-templates.json`                          | #1632                    |
| Charity reply classifier          | `233-whmcs-charity-lane-ticket-reply.yml` (no reply text printed)                       | #1638                    |
| Public website fields             | `234-whmcs-charity-lane-site-fields.yml`, `config/charity-lane-site-fields.json`        | #1639                    |
| Gate 3 validation rows            | ffcadmin `gate3-validate`                                                               | FFC-IN-ffcadmin.org#1448 |
| Fraud screening in the verdicts   | `232` + FraudLabs via `fraudlabspro-prod-read`                                          | #1635                    |
| Security Audit fix (site deps)    | `751-website-security-overrides-sync.yml`, `scripts/fleet-overrides-sync.js`            | #1641                    |
| Conductor runs 751 (audit only)   | rule `751-overrides-sync`, brief step 6                                                 | #1644                    |
| Volunteer holds, build queue      | `scripts/volunteer_assign.py`, [volunteer-site-builders.md](volunteer-site-builders.md) | this PR                  |
