# AGENTS.md — FFC-Cloudflare-Automation

Canonical onboarding for any AI agent (Claude, Copilot, Jules, …) or new admin working in this
repository. Tool-specific notes live in `CLAUDE.md`; org-wide mission/security rules follow the FFC
global policy (never expose secrets; Conventional Commits; PRs, never direct pushes to `main`).

## What this repo is

The automation hub for Free For Charity infrastructure: **105** GitHub Actions workflows that drive
Cloudflare (DNS/registrar), WHMCS (billing/support), Microsoft 365, Zeffy, Google (Analytics/GTM),
WPMUDEV, and the FFC GitHub org itself. PowerShell-first scripts in `scripts/`, credentials from
Azure Key Vault via OIDC (never GitHub secrets).

**Before fleet-wide, credential or monitoring work, read `docs/lessons-ledger.md`.** It is the
durable record of findings that cost previous sessions hours — dead triggers, swallowed 403s,
presence mistaken for validity — each with its evidence link and the guard (if any) now holding it.
Add a row there in the same PR as the fix whenever something surprises you.

**This repo is not all of FFC — read `docs/ffc-repo-map.md` before writing anything about _process_,
_standards_, or _how a charity works on their site_.** This repo is authoritative for how the
automation runs; **`FreeForCharity/FFC-IN-ffcadmin.org`** is authoritative for how FFC develops (the
agent issue→PR workflow, code quality standards, the four-gate intake journey, agentic-OS
governance), and each `FFC-EX-<domain>` repo ships its own charity-facing onboarding docs plus a
preconfigured `.claude/` agent set. The map names what to read for which task and where the two
repos are coupled. It exists because a session once wrote a from-scratch builder guide out of this
repo alone and got the package manager and the merge policy wrong, with the correct source one
public clone away.

## First: check whether this repo's hooks are loaded for YOU (#1237)

Several rules below are written as "`guard_bash.py` blocks / warns about X". That is true only for a
session whose **project root is this repository**. Claude Code loads hooks from the project root and
nowhere else, so `cd`-ing into a clone does not load its `.claude/hooks/`. The known unwired class
is the **multi-repo cloud worker**, which clones five FFC repos side by side and is rooted at their
_parent_, where there is no `.claude` at all. For a session in that state every "the hook has this
covered" sentence in this file is prose, and prose you have to actually follow.

**Do not read a list of session names here as current — including the one above.** Until run 212
this paragraph also named the Conductor, and that had stopped being true: the Conductor workspace is
**wired**, measured twice in one run. `guard_bash.py` blocked an L50 pipeline before the check was
even reached, and `verify-conductor-hooks.py --workspace` on the session's stated root returned
`HOOKS: wired, exit 0`. The error direction was the safe one — a run that believes its guards are
prose follows them by hand — but it told every Conductor run to discount enforcement that was live,
and a wired session that thinks it is unwired also mis-attributes a refusal it should have expected.

The lesson generalises past this one sentence: **wiring is per-session state, so any enumeration of
it in a tracked file is a cache with no invalidation.** The check is cheap and authoritative; this
paragraph is neither. Run it, and believe it over anything written here.

Establish which you are, in one command. **Run it bare — do not pass `--workspace "$PWD"`:**

```bash
python3 scripts/verify-conductor-hooks.py
# HOOKS: wired        -> the rules below are enforced
# HOOKS: NOT WIRED    -> they are advice; docs/runbooks/conductor-hook-wiring.md has the remedy
# HOOKS: UNVERIFIED   -> it had to guess; the message names the root -- re-run with --workspace <that>
```

Bare is not the lazy form here, it is the **safe** one: with no flag the script uses
`$CLAUDE_PROJECT_DIR` when the session exports it (a statement of the real root) and otherwise
refuses to certify a workspace it had to guess. `--workspace "$PWD"` looks more rigorous and is
strictly worse — it launders the guess into a statement, and from inside a clone that ships
`.claude/hooks/` it reports **`HOOKS: wired`, exit 0** for a session that loads nothing.

That is not hypothetical: this section shipped with `--workspace "${CLAUDE_PROJECT_DIR:-$PWD}"` for
one commit, and in a five-repo worker session — where `$CLAUDE_PROJECT_DIR` is unset, so the
fallback takes over — the command it told every agent to run returned exactly that false green. Pass
`--workspace` only when you **know** the session's project root; never as a stand-in for knowing.

**A worker that comes back NOT WIRED can usually wire itself, and when it works the fix takes effect
immediately — but this has been refused, so measure it, do not assume either way (#1820 AC6).**
Rendering the tracked template into the session root:

```bash
python3 scripts/verify-conductor-hooks.py --render \
  --workspace /home/user --hub-clone /home/user/FFC-Cloudflare-Automation
```

On 2026-09-08 the very next Bash call in that same session — an `ls … | tail; echo "RC=$?"` — was
**refused by `PreToolUse:Bash`**, naming L50, and a `git status --porcelain` in the call after it
ran normally. So settings are picked up mid-session rather than only at startup, and a run does not
have to finish unguarded just because it started that way. Do this at run start, before any real
work. See `docs/runbooks/conductor-hook-wiring.md`. Ledger **L218**, corrected by **L261**.

**The render is harness-gated and the gate has answered both ways, which is why the sentence above
says "measure".** On 2026-11-29 `--render` from a worker session was refused _before the script ran_
by the auto-mode classifier (`[Unauthorized Access]`), nothing partially landed, and that run went
unguarded; on 2026-12-05 the identical command in the same session class **succeeded**
(`HOOKS: wired`, exit 0) and `guard_bash.py` then refused two of that run's own commands. So neither
"the worker can always wire itself" nor "the remedy is permanently blocked" is true — both were
published as settled, five days apart, from the same class. **Run it, and record which answer you
got**: assuming the optimistic one discounts a real refusal, and assuming the pessimistic one
hand-follows rules a loaded hook is already enforcing. Ledger **L379**.

**Then check the clock, before you date anything from this host.**

```bash
python3 scripts/check-conductor-clock.py
# CLOCK: ok          -> the host agrees with GitHub; timestamps from it are usable
# CLOCK: SKEWED      -> date the run from the `authoritative` line, NOT from `date -u`
# CLOCK: UNVERIFIED  -> the reference could not be read; treat the host clock as unusable
```

Run 155 opened with `date -u` reporting `2026-09-11T16:05:16Z` while GitHub's `Date` response header
said `Sat, 12 Sep 2026 03:27:48 GMT` — **11h22m of skew, across a date boundary**, on a host that
had resumed from sleep. The session's own date reminder agreed with the host, so the two readings a
run would naturally cross-check were not independent (**L242**) and both were wrong.

Two properties make this worth a bootstrap step rather than a habit. The clock is not one fact among
many — it is the **frame every other reading is dated in**, so a stale one silently re-dates which
#719 comment is newest, whether a scheduled workflow has ticked since an intervention (**L267**),
and how old a pending gate is. And it **self-heals**: by the time a run notices an inconsistency,
NTP has usually corrected it, leaving wrong timestamps already written and nothing left to
reproduce. The check was `ok` on this same host forty minutes after the skew was measured. Ledger
**L270**.

**The reference is reached by whichever probe the host has, and both of them travel through the
egress proxy (#1335).** The check asks `gh api rate_limit --include` first and falls back to `curl`
against `https://api.github.com/rate_limit`. The second probe exists because the first is not
universally available — `gh` may be absent, unauthenticated, or refused for the route — and a
bootstrap check with one probe reports `UNVERIFIED` for a whole session class rather than failing.
Honest, and never a pass: the hooks half of the same trap (L218/L261) lied and was noticed; this
half merely never worked.

⚠️ **This paragraph used to justify the fallback by asserting the scheduled multi-repo worker has
"no `gh` CLI at all, by design". That is false, and the fallback is still right.** Measured from
that session class on 2026-12-05 (#1820, reproducing its 2026-11-29 reading): `which gh` →
`/usr/local/bin/gh`, `gh --version` → 2.89.0, and `gh api rate_limit --include` → **exit 0 with a
`Date` header**, so the probe the file called structurally impossible is the one that very likely
served that run's `CLOCK: ok`. What is actually unavailable is **GraphQL**, not the CLI — the full
capability split, both false probes and the rate-budget corollary are in `CLAUDE.md` under _"`gh`
works in the cloud sandbox; `gh auth status` says it does not"_, and the landing-sweep discriminator
below carries the short form. Keep `curl` for the reasons above, which stand on their own; do not
restore a justification built on an absence.

Two things are worth knowing before re-diagnosing a `UNVERIFIED` here:

- **The proxy allowlists `api.github.com` per PATH, and a blocked path is `Date`-less, not
  `Date`-wrong.** Measured from a worker sandbox: `/rate_limit` → `200` with a `Date`; `/` → `200`
  with **no** `Date`; `/zen` and `/meta` → `403`, no `Date`. The 403 body says sessions are "bound
  to their configured repositories", which reads as a general policy and is not one — `/rate_limit`
  is non-repo-scoped and allowed. The endpoint is pinned by name in the script for that reason; do
  not swap it for the cheaper-looking `/zen`.
- **The transcript carries two responses**, the proxy's `CONNECT` and GitHub's, and only the second
  may supply the timestamp — a proxy-minted `Date` shares this host's surface and is worth nothing
  (**L242**). The script reads the last block and requires it to carry a GitHub origin header.

`UNVERIFIED` still means what it always did: both probes came back empty, so date the run from a
GitHub timestamp rather than from this host.

## Onboarding a charity (start here for the full chain)

If the task is to **onboard / provision / "set up the repo for" a charity or domain** — or you just
need to know which workflow does which onboarding step — use the **`charity-onboarding` skill**
(`.claude/skills/charity-onboarding/SKILL.md`). It is the ordered map (Phase 0 find-the-application
→ domain → DNS/M365 → website repo → rebrand → analytics → WHMCS → support), names the exact
workflows and gates, and lists the gotchas that have burned prior sessions (identify by domain not
masked name; string-only dispatch inputs; merge-to-`main` before dispatch). The narrative runbook it
indexes is `docs/charity-onboarding-lifecycle.md`.

If the task is to **migrate an existing WordPress/legacy site to GitHub Pages** ("migrate <site>",
"capture <site>", "static conversion", "move off HostPapa/Hostinger") — use the
**`wordpress-to-pages-migration` skill** (`.claude/skills/wordpress-to-pages-migration/SKILL.md`):
capture + asset localization, the `FFC-EX-<domain>` scaffold, footer standard, Pages on the default
URL, and the workflow-121 DNS-ready verdict (epic #702).

If the task is to **retire a hosting account or server** ("shut down HostPapa", "get all the sites
off <host>", "cancel <host>") — use the **`host-shutdown` skill**
(`.claude/skills/host-shutdown/SKILL.md`): inventory, final OneDrive backups, the right pipeline per
site (**702 faithful clone**, not an existing scaffold repo), parity review with Clarke, then
cutover and cancel. **A workflow-121 READY verdict is plumbing only and never proves a site is a
faithful copy.**

**Before any cutover of a copied site, read and interpret every script on it.** Clarke, 2026-12-20:
"for cutovers, any script must be fully looked at and interpreted to identify what we have to do on
the static site." A copy keeps the old site's `<script>` tags (inline and `src`), but the WordPress
server, AJAX endpoints and plugin settings behind them are gone. List every script on the copy, say
what it did on the live site (lazy-loading, sliders, forms, AJAX, popups, analytics, consent), and
for each one decide: keep (works statically), replace (bake its result into the HTML or swap in a
static equivalent) or remove. Then scroll the github.io copy in a real browser from top to bottom
beside the live site. Why: Let's Dance (2026-12-20) showed a ~890px blank area at the top of the
homepage because WP Smush lazy-load left a 1x1 placeholder in every `src` until its JS ran; the
build and screenshots looked fine (fix: `scripts/unlazy-smush.py` in FFC-EX-letsdanceactivities.org
PR 39). The same day the copies also lost the contact form on educationandempowerment.org, the
Mailchimp signup on letsdanceactivities.org and the home menu on canadatokeywestcoastalrun.org; each
was a script whose server side was gone. Forms, newsletter signups, donate buttons, menus, search
and embeds are the usual culprits: click each one on both sites.

After **any custom-domain bind or cutover** (workflow 120, a www fix, "Enforce HTTPS is greyed out",
a Pages certificate stuck in `dns_changed`) — use the **`pages-custom-domain-https` skill**
(`.claude/skills/pages-custom-domain-https/SKILL.md`): the four live URLs that must pass, the
certificate states and what to do in each, and why a green 120 run is not a finished cutover.

If the task is to **refresh the Sites Master List** ("update the sites list", "the sites list is
stale", "approve the sites list gate") — use the **`sites-list-refresh` skill**
(`.claude/skills/sites-list-refresh/SKILL.md`): find the waiting 703 run, approve its `github-prod`
gate (and the 601 prompt that follows), merge the data PR, then run and merge the ffcadmin sync.

## Working from a Claude project thread

If you are a session in the **FFC Cloudflare Automation** Claude project working with Clarke, read
**`docs/runbooks/working-from-a-project-thread.md`** first. It covers how to ask him for things (one
decision card per real question; his own typed words for a step his PC's safety check blocks; never
ask him to paste, retype or click merge), checking live state before reporting it, and the
**existing-automation-first** table: workflow **720** creates org repos (dispatch it yourself, he
only taps the gate), **227/242/244** move files to the WHMCS cPanel over FTPS, **702** makes
faithful site copies from `main`. On Clarke's PC, one-off checkouts are git worktrees under the
repo's own `.claude\worktrees\` (main clones at `C:\vscode\<repo>`, never `C:\tmp`), removed after
the PR merges; see section 6 of that runbook.

## Picking a workflow

1. **Read the catalog first**: `docs/workflow-catalog.json` (machine-readable) or the generated
   section of `.github/workflows/README.md`. Public rendering: <https://ffcadmin.org/automation/>.
2. **The number tells you the target system** — 3-digit, category-first: `1xx` Cloudflare/DNS/Domain
   · `2xx` WHMCS · `3xx` Microsoft (FFC tenant — internal) · `4xx` Zeffy · `5xx` Google · `6xx`
   WPMUDEV · `7xx` GitHub (website + repo) · `8xx` Candid (GuideStar) · `9xx` reserved.
3. **Names**: `NNN. Target - Description [TAG]`; the `[TAG]` lists every API the workflow **calls**
   (`+`-joined). "Calls" means the API actually invoked — not the service the records are _for_
   (M365 DNS written via Cloudflare = `[CF]`) and never plumbing (KV auth, posting an issue
   comment).
4. **Prefer Reads before Writes.** Check the safety level in the catalog /
   `docs/workflow-safety-and-approvals.md` before dispatching anything.

## Safety model (summary — full doc: `docs/workflow-safety-and-approvals.md`)

1. Read vs write credential scopes (`read-all-*` vs `wr-all-*` Key Vault secrets).
2. Environment approval gates — write envs (and some read envs like `m365-prod`, `wpmudev-prod`)
   pause at `waiting` for a human reviewer. Read-only WHMCS workflows use the ungated
   `whmcs-prod-read`.
3. `dry_run` defaults to **true** on write workflows; live requires `dry_run=false`.
4. Typed confirmation for the highest-stakes actions (e.g. domain registration).
5. Key Vault is the **single source of truth** for credentials; rotation = new KV version, no GitHub
   change. Never reintroduce a GitHub-secret copy.

## Merging (validated flow — do not bypass)

- `main` requires status checks **Validate Repository** + **Phantom Revert Guard** (strict), and
  merges go through the **merge queue**, which builds a merge group and re-runs those checks.
- **Review threads must be resolved before the queue accepts a PR.** Fix real findings first, then
  resolve via GraphQL: `resolveReviewThread(input:{threadId:…})`.
- **Every agent marks its own PR ready for review; do not leave work as a draft (Clarke,
  2026-10-11).** Gemini and Codex skip drafts, so a draft collects little review and simply waits.
  As soon as your PR's CI is green, mark it ready for review, whether you are a scheduled worker,
  the Conductor or a live session. Then work the reviews it draws, from Gemini, Claude, Codex,
  Copilot or a human: fix the real findings, answer the rest, resolve the threads, and re-check
  after each push (reviewers re-review). Opening a PR as a draft while CI is still running is fine;
  leaving it a draft after CI is green is not.
- **Who merges (Clarke, 2026-10-11): the Conductor or a live session, after review, never by
  auto-merge.** A live session working with Clarke counts as a human session: he is present and the
  work is being discussed. So either the **Conductor** or a **live session** may review a PR and
  enqueue it. A **scheduled worker** never enqueues its own PR. No agent turns on auto-merge
  (`gh pr merge --auto` on a PR that is not yet ready, `ccr/auto_merge`,
  `enablePullRequestAutoMerge`). With a merge queue, auto-merge means _enqueue the moment the
  required checks pass_. The only things `main` requires are **Validate Repository**, **Phantom
  Revert Guard** and resolved review threads, with **0 approving reviews**. AI reviews are requested
  but never required, and a review thread blocks only once it exists. So auto-merge set when a PR is
  opened or promoted lets it land before any reviewer has posted.
  - **The merge condition: no open question, every test passing, and enough test coverage to trust
    that.** Do not wait on a human whose review would only be a look-over with no question in it.
    Enqueue when all of these hold on the **current head**:
    1. **CI is green** and the PR is conflict-free.
    2. **Copilot has reviewed the current head.** That means a review from
       `copilot-pull-request-reviewer[bot]` whose `commit_id` is the head, or an earlier commit when
       everything since is merges of `main`. A ruleset that carries `copilot_code_review` (or
       another gate rule) only enforces it for actors not covered by a bypass actor; bypass actors
       are part of the gate definition, not a detail of it (workflow 726 audits them).
       - **The `copilot-pull-request-reviewer` check run on the head SHA is the PRIMARY signal, and
         it decides refusal on its own:** `absent` = not armed, `queued`/`in_progress` = wait,
         `failure` = refused (do not enqueue; report it), `success` = read the body. Do not infer a
         refusal from the body when the check run says `success`.
       - Its body must **contain** `<!-- ccr-overview-v2 -->` — **not necessarily open with it.**
         Copilot now prefixes genuine, complete reviews with a `> [!NOTE]` banner about a degraded
         model tier ("unable to complete this review at the selected tier due to model policy or
         plan restrictions"), which pushes the marker off offset 0. **That banner is a tier notice,
         not a refusal:** the review that follows it is whole, carries a verdict and lists its
         findings. Asserting the marker's _position_ reports real reviews as refusals — measured
         2026-11-06 on 2 of 12 open `agentic-os` PRs (#1721), and **10 of 10** reviewed PRs in the
         same cohort on 2026-11-09, both false negatives on 🟢 `Approval recommended` bodies. The
         wording is Copilot's and may change again; the durable rule is that **position is the wrong
         thing to assert on**.
       - Copilot's error bodies ("wasn't able to review", "encountered an error") are not reviews.
         Those arrive with a `failure` or `absent` check run, so the check-run read above separates
         them from a tier-degraded real review without parsing prose at all.
       - `scripts/copilot_review_condition2.py` is the canonical implementation of this clause; call
         it rather than re-deriving the test. If it failed, or has not started 60 minutes after the
         push, do not enqueue; report it. Any other AI reviewer that has started (Gemini, Codex,
         Claude) must also have finished.
    - **An error body is recoverable, but only by RE-REQUESTING — and `requested_reviewers` is the
      wrong field to confirm it with.** Measured end to end on #1589 in run 259, after runs 257 and
      258 each spent a step guessing. Of the three things that look like remedies, exactly one
      works:
      - **Re-requesting works.** `gh api --method POST repos/<o>/<r>/pulls/<n>/requested_reviewers`
        naming `copilot-pull-request-reviewer[bot]`. On #1589 the POST landed ~13:14Z; a
        `copilot-pull-request-reviewer` check run appeared on the head at **13:18:43Z** and a real
        `<!-- ccr-overview-v2 -->` review was delivered at **13:23:01Z** — about 5 minutes to the
        check run and 9 to the verdict. **Allow ~10 minutes before concluding anything.**
      - **A fresh push does NOT re-arm it.** #1589's `b8b480c1` was an empty chore commit pushed at
        07:49:28Z purely to re-trigger: no check run was created for **5.5 hours**, until the
        re-request produced one. So the branch CI re-running is not the reviewer re-arming.
      - **Promoting out of draft does NOT re-arm it.** #1645 was promoted in run 258 and its error
        body was still the only review on head 5h18m later.

      **The trap, and it cost run 259 a wrong conclusion in a public escalation:
      `requested_reviewers` is empty BOTH when the bot was never armed AND after it has delivered
      its review.** Run 259 re-read that field at **13:22:40Z**, about 9 minutes after its own
      successful POST, saw `[]`, and reported the re-request as a silent no-op — while the review
      was **21 seconds** from completing (13:23:01Z). The field does not model the question.
      **Confirm with the check run on the head SHA instead**, which distinguishes all three states
      (`absent` = not armed, `queued`/`in_progress` = wait, `completed` = read the review):

      ```bash
      gh api "repos/<o>/<r>/commits/<head-sha>/check-runs?per_page=100" \
        --jq '.check_runs[] | select(.name|test("copilot";"i")) | "\(.status)/\(.conclusion)"'
      ```

      This is the read-after-write rule in CLAUDE.md ("a negative read straight after a successful
      GitHub write means _unknown_, not _failed_") reached through a field that looks authoritative
      and is not — the same shape as `autoMergeRequest` reading `null` for both "never enabled" and
      "already queued".

      Do not read an error body as an outage. Copilot stays healthy throughout — during the 5h in
      which 17 hub PRs sat error-bodied it posted real reviews on others at 09:17, 10:16, 10:59,
      12:17, 12:33 and 13:01Z, and #1650 (opened in that window) was reviewed 8 minutes after its
      push. PRs created _after_ the triggering event review normally; only the ones caught _in_ it
      are stuck, which is why "is Copilot up?" is the wrong question and "does this head have a
      `<!-- ccr-overview-v2 -->` review?" is the right one.

      **Re-request in small batches and confirm each one.** The cohort is created by load — all 17
      were stamped inside run 257's 22-minute `update-branch` sweep — so firing 17 re-requests at
      once risks reproducing the burst that caused it. #1645 caps the batch at 3 for this reason;
      apply the same cap here and confirm each check run before sending the next. And
      `scripts/audit-open-pr-readiness.py` cannot see this condition at all (#1648), so its `ok`
      bucket overstates the landable set by however many PRs are error-bodied.
    3. **No open question.** Every review thread is answered and resolved. Nothing in a review, a
       comment or the PR body asks for a decision that has not been made.
    4. **Coverage matches the change.** New or changed behaviour has a test that would fail without
       it, and that test runs in CI. A documentation-only PR needs only the repository's existing
       checks. A behaviour change with no covering test is not ready: add the test, or say why it
       cannot have one and leave the PR for Clarke.

  - **The local Conductor is retired (Clarke, 2026-10-19).** Supervision and landing moved to the
    FFC Cloudflare Automation Claude project. A thread session in that project which Clarke started
    or is working in is a **live session** under this rule: it may mark PRs ready and enqueue them
    under the merge condition above. A **scheduled task** is a scheduled worker wherever it runs,
    the project included, so it never enqueues, except a data-only PR (Merge categories, 3).
    Environment gates and the Clarke lanes below stay with @clarkemoyer. Read "the Conductor"
    elsewhere in this file as history: #719 and #1608 are no longer written by a supervisor, and
    `747` reports `conductor-silence` as context only.
  - **Merge categories (Clarke, 2026-11-15): what Claude enqueues without asking, and what still
    waits for him.** Clarke approved these so that basic merges do not wait on his yes. Every
    category still needs the merge condition above on the current head. Check the lane first with
    `python3 scripts/classify-merge-lane.py --pr <n>` (exit 0 = AGENT, 1 = CLARKE, 2 = could not
    evaluate, which counts as CLARKE). It reads the PR's own file list and patches, and answers
    CLARKE whenever it cannot see something.

    **Claude enqueues these without asking** (a live session; category 3 also a scheduled run):
    1. **Docs:** Markdown, `docs/`, `.claude/skills/`, `.claude/routines/`.
    2. **Code:** `scripts/`, `tests/` and other code that changes no workflow file.
    3. **Data:** PRs that change only automated data files (`sites-list/`, `data/`), such as the
       sites list and dependabot refreshes. This is the one category a **scheduled run** may also
       enqueue; the checker reports it as `scheduled run may enqueue: yes`.
    4. **Workflow logic:** a `.github/workflows/` edit whose changed lines touch no permission,
       environment, secret, variable, trigger, action reference or `continue-on-error`, in a
       workflow that holds no write credential (no environment outside `*-read`, no secret but
       `GITHUB_TOKEN`). The required-check and guard workflows (722, 723, 726, 727, 728) may only
       gain lines.
    5. **Additive hooks:** `.claude/hooks/` or `.githooks/` changes that delete no line. Adding a
       guard cannot weaken one.

    **Still waits for Clarke** (leave it green and say so; enqueue only when Clarke, in a live
    session, says to): 6. Workflow changes to permissions, environments, secrets, variables,
    triggers or action versions; any edit to a workflow that holds a write credential; new, deleted
    or renamed workflows; `.github/actions/`; `.claude/settings*`; `.mcp.json`; any deleted line in
    a hook. 7. Any PR whose effect is a Tier 2 action in `docs/human-intervention-map.md` (money,
    live-site DNS cutover, deletes or cancels, identity tenants); the application quality gate
    (`config/charity-lane-gate-policy.json`, `config/charity-lane-adjudicated-orders.json`,
    `scripts/charity_lane_gate.py`, `scripts/charity-lane-completeness.ps1`); policy wording
    (privacy, legal, text applicants see); and these merge rules, including the checker itself.

    **When Copilot does not review (Clarke, 2026-11-15).** For a PR in categories 1 to 5 only, a
    Claude code review of the current head stands in for condition 2 when Copilot has not started
    (no `copilot-pull-request-reviewer` check run) 60 minutes after the last push or re-request.
    Record it as a PR comment that names the head SHA, says it stands in for Copilot, and lists the
    findings; fix any real finding before enqueueing. A Copilot `failure` (a refusal) is not
    covered: report it. Measured cause: Copilot posted no review on this repo after 2026-11-10, and
    re-requests drew no check run.

    The checker cannot see the two judgment calls in 7 (a Tier 2 effect, policy wording), so an
    AGENT verdict is necessary, not sufficient: read the diff for those before enqueueing. A PR
    Clarke asked for in a thread carries his approval for its own changes, whatever its category.

  - **Marking ready from a cloud session** (the GitHub proxy has no GraphQL):
    `gh api -X POST repos/<owner>/<repo>/pulls/<n>/ccr/ready_for_review`. From a local session:
    `gh pr ready <n>`. Neither turns on auto-merge, and neither should be followed by anything that
    does.
  - **Enqueueing once the condition holds:** from a local or Conductor session, `enqueuePullRequest`
    (or `gh pr merge <n> --auto` on a PR that already meets it, which enqueues it at once),
    confirmed with `mergeQueueEntry` as described below. From a cloud live session, which has no
    GraphQL, `gh api -X PUT repos/<owner>/<repo>/pulls/<n>/ccr/auto_merge` at that moment and not
    before, confirmed with `git ls-remote --heads origin 'gh-readonly-queue/main/pr-<n>-*'`.
  - **Promoting re-runs branch CI.** If Phantom Revert Guard then fails for being behind `main`,
    merge `main` into the branch and enqueue again. That is the documented fix, not a reason to
    wait.

- **Copilot re-reviews every push and can file fresh threads.** After pushing fixes, re-poll
  `reviewThreads` before promoting or queueing — one resolution pass is not enough (a 2026-07-20 PR
  needed three rounds).
  - **A fetched ref is a SNAPSHOT and the thread API is LIVE — comparing them dates your conclusion
    to the older of the two, and it surfaces as a finding against the AUTHOR.** Reviewing #1141
    (run 133) the Conductor fetched `pull/1141/head` at `aa73211`, worked in a worktree, then
    queried `reviewThreads`. Both Copilot threads read `isResolved=true, isOutdated=true` while the
    worktree still showed the dead parameter and the duplicated `secrets.*` — a clean,
    well-evidenced reading of _threads resolved without being addressed_. It was wrong: `cdc27aa`
    had landed in the interval and fixed both. The author is an agent actively pushing, so heads
    move in minutes. What makes this worth a bullet rather than a footnote is the **direction of the
    error** — every other stale-read rule here costs a retry, and this one costs an accusation,
    which a reviewer is unlikely to double-check because it already feels uncharitable to make.
    Re-resolve the head (`git fetch origin <branch>`, compare `rev-parse` against what you fetched)
    before drawing any conclusion from a thread, and read `isOutdated=true` as **"the hunk moved, go
    re-read the current file"** — never as evidence in either direction. Ledger **L216**.
- **Reviewing a guard: reintroduce the defect it claims to catch.** Reading the workflow proves a
  new check is _wired_ (present in the `validate` job, no `continue-on-error`); it proves nothing
  about whether it _detects_. Put the original defect back and watch the guard fail. Do it in a
  throwaway worktree so the author's branch is never mutated:
  `git worktree add "$(mktemp -d)" --detach origin/<branch>`, break the thing, run the checker,
  expect a non-zero exit naming the real call site. Let `mktemp -d` pick the path rather than
  hard-coding one: a fixed `/tmp/wt` collides when the directory already exists or two reviewers run
  concurrently, and in the Windows git-bash environment `/tmp` resolves to a _different_ directory
  for bash than for a Windows `python3`, so a worktree bash created there is `FileNotFoundError` to
  the checker you then run against it. On #933 (the #930 command-resolution guard) deleting
  `Remove-Html` from `scripts/whmcs-api-common.ps1` reproduced the exact #929 finding at
  `scripts/whmcs-application-search.ps1:128`. Also probe the fail-closed claims the same way — a
  corrupt input file and a missing tool should each exit 1, not skip. A guard that cannot be shown
  to fail is decoration.
  - **Prove the plant landed before you believe the result.** A reintroduction that silently does
    not apply produces a green run, which reads as "the guard has a hole" — the technique's own
    false negative, and it points the wrong way. On #965 (run 62) a `str.replace(..., 1)` renamed a
    path in the file's **prose** instead of the ledger row intended; the guard stayed green and the
    first reading was that its path-existence check did not work. It did — replacing all 5
    occurrences fired it on all 4 real rows. Assert the mutation: count the occurrences you meant to
    change and fail loudly if the count is not what you expected, or diff the file, before drawing
    any conclusion from a green run. Same for neutering a rule to mutation-test it.
  - **And a landed plant can still be the wrong experiment: parse the mutant before you believe its
    exit code.** The bullet above covers the mutation that does not apply. The opposite failure is a
    mutation that applies and leaves behind something that is no longer a program — and it fails in
    the _flattering_ direction, because a guard that cannot start exits non-zero exactly like a
    guard that caught you. Reviewing #1132 (run 129), re-adding a workflow to
    `check-workflow-input-interpolation.py`'s `KNOWN_UNGUARDED` put a set element into a dict
    literal; the guard exited 1 with a `SyntaxError` and scored as a clean detection, and every
    later mutation of that file would have scored the same way. Compile or parse the mutated
    artifact first — `py_compile.compile(path, doraise=True)`, `node --check`, `yaml.safe_load` —
    and refuse to count the result unless it parses. Two corollaries: **match on the guard's own
    finding text**, never on "any output line mentioning the thing I broke" (a traceback mentions it
    too, which is exactly how the false positive read as real); and **check the sibling mutations
    disagree** — a set of mutations that all fire is weaker evidence than a set where each fires a
    different, correctly-named subset. Ledger **L203**.
  - **A verified mutation is not a verified experiment: assert the CONTROL immediately before each
    mutation, and restore with an explicit source.** The two bullets above check the plant and check
    the mutant. Both can pass while the experiment measures the wrong tree, and it fails toward "the
    guard is weak". Reviewing #1137 (run 131), mutation M2 was applied with
    `git checkout origin/main -- <workflow>` — which writes the **index** as well as the worktree —
    and the restore before M1 was the reflexive `git checkout -- <path>`, whose source is that
    index. M1 therefore ran against the original consistent state, the guard exited **0** correctly,
    and the first reading was that the stale-entry half did not fire. The mutation script had
    asserted its anchor, asserted its insertion count and `py_compile`d the result: the plant was
    perfect and the control was wrong. So run the guard on the untouched tree first and require the
    exit code you expect, then mutate:

    ```bash
    git restore --source=HEAD --staged --worktree -- <paths>   # explicit source, not the index
    python3 <the-guard>; echo "baseline=$?"                    # MUST be 0 before you believe a 1
    ```

    Note what this is not: **L182** is the opposite direction, a restore that is too aggressive and
    reverts to `HEAD` over uncommitted work under test. Here the restore went somewhere else
    entirely because an earlier command silently redefined where it reads from — and `git status` is
    clean afterwards in both cases, so neither is visible by inspection. Ledger **L209**.

  - **A relational defect needs a post-condition on the mutated text, not just a landed
    substitution.** The three bullets above check the plant, the mutant and the control. All three
    can pass while the mutated tree holds **no defect at all**, whenever the thing under test is a
    _relation_ between two pieces of code — ordering, precedence, scope, nesting — rather than the
    presence of one. Reviewing #1148 (run 136), `801`'s emptiness guard was moved from above its
    call to immediately before the `& pwsh …` line to test an ordering assertion; anchor asserted,
    substitution verified, control green, `rc=0`, nothing failed. `801` spells the entire call on
    **one** line (`… -Ein $env:INPUT_EIN -OutputFile $out`), so "before the call line" is still
    _above_ the parameter use. Moving the guard **below** that line, the ordering test fires alone,
    as its author documented. Assert the relation you meant to break —
    `guard_index > first_use_index` — and refuse to read the exit code until it holds. Note the
    direction this fails in: an uncaught mutation reads as "the tests are weaker than claimed",
    which is a finding against the author. Ledger **L221**.
  - **And the control has to have FINISHED. A partial run compared against a complete one blames the
    change under test.** The bullet above is a control measuring the wrong tree; this is the same
    failure one level out. Reviewing #1139 (run 132) the full suite was started on the composed tree
    and on clean `origin/main` as two background tasks, and both output files were read while both
    were still being appended to: **924 PASS / 83 FAIL** against **107 PASS / 0 FAIL**, and the set
    difference attributed **~80 failures to the PR**. Complete, they read **1086 / 83** and **1076 /
    83** with a byte-identical list of 16 failing modules — the PR added its own ten tests and broke
    nothing. Nothing about the early read looks partial: both files are well-formed, every line is a
    real result, and `grep -c` answers instantly and truthfully about the bytes written so far. The
    tell is in the **pair**, not in either file — a control whose PASS count is an order of
    magnitude below the treatment has not finished. `run_all.py` ends by printing a terminal summary
    line naming the failing modules, so require that line in **both** files before comparing:

    ```bash
    # run_all.py:398,400 — exactly one of these is the last line of a finished run.
    # Still true after #1290 added the classified breakdown: that prints ABOVE the
    # failure line precisely so this stays the terminal one.
    for f in pr.txt base.txt; do
      grep -qE '^(::error::workflow-logic tests failed:|All [0-9]+ workflow-logic test modules passed\.)' "$f" \
        || { echo "$f INCOMPLETE — do not compare"; exit 1; }
    done
    ```

    Quote the strings from `run_all.py` rather than from memory: the first draft of this recipe
    guessed `^workflow-logic tests passed`, which the script never prints, so the green half of the
    check could only ever have failed closed. It also used `\|` — a GNU basic-regex extension —
    where `grep -E` is what makes an alternation portable. Copilot caught the second on #1140; the
    first was found by reading the source it claims to match, which is the habit that would have
    caught both.

    Do not settle it by watching the line counts stop growing — a slow module is indistinguishable
    from a finished run for as long as you are willing to wait. Ledger **L211**.

- **If the thing under review is read-only, also run it live.** Mutation-proving establishes that
  the tests discriminate; it cannot establish that the code behaves against real data, because every
  test injects its own fixtures and its own clock. For a script that only reads — the board audit,
  the catalog generator, the status-feed generator — a live run against production is free (no gate,
  no write) and routinely produces the strongest evidence in the review. On #1012 every mutation the
  reviewer applied was caught, and the finding that actually settled the review was the live run:
  the first item the new grace window deferred in production was **#1012 itself**, uncarded and 43
  minutes old, in the same invocation that still exited 1 on a genuine finding. That demonstrates
  the tolerate-latency and still-catch-drift halves simultaneously, on real timestamps, which no
  unit test in the PR could do. Check the script's auth contract first (most take `GH_TOKEN` and
  nothing else) and confirm it takes no write path before running it.
- **Supersession check before ready+queue.** Before promoting a PR, grep `main` for the
  function/capability names the PR adds — a same-purpose implementation may have landed on `main`
  after the PR branched (on 2026-07-20, #772's basePath probe duplicated `basePathMismatch` merged
  40 minutes earlier in #773; only the merge conflict stopped a double-ship). The claim-sync
  workflow (737) labels linked issues from `Refs #N` as well as `Closes #N`, but the `claimed` label
  only tells you a PR exists — it says nothing about what has already landed on `main` — so the grep
  is still the check.
- **A green check has a timestamp, and so does the tree it was green about — compose against the
  base you will actually merge into.** `pull_request` checks describe the merge of the head into the
  base **as the base then stood**, and nothing re-fires them when `main` advances (this repo does
  not require branches to be up to date; the merge queue is the mechanism instead). So a PR can read
  `CLEAN` with every required check `SUCCESS`, honestly, and still be red in the merge group. On
  #1117 the required checks ran at 13:26:25Z; #1121 landed the `reserved-ids` block ten minutes
  later at 13:36:41Z; #1117 carries the row that block reserves, and the ledger guard fails on
  exactly that pair. Three hours on, nothing on the PR showed it. Compose and run the guards:

  ```bash
  WT=$(mktemp -d); git worktree add -q "$WT" origin/main && cd "$WT"
  git merge --no-edit <pr-head-sha>          # a CONFLICT is not this check's finding — that is DIRTY
  python3 tests/workflow-logic/test_lessons_ledger.py; echo "exit=$?"
  ```

  And note the half that is easy to miss: **doing this correctly does not keep it correct.** Run 123
  composed #1117 properly — against #1120 — and then invalidated its own result by merging #1121 ten
  minutes later. Re-compose after anything lands, including your own PR. Ledger **L191**; the
  mechanical form is filed as #1123.

  **And composing against `main` is not enough when the other PR has not landed yet.** The recipe
  above finds the collision once the sibling is in `main`; while both are open it reports green for
  both, because mergeability and every required check are computed against the base alone. Measured
  2026-08-23: #1214 declares `L248 #1209` / `L249 #1209` / `L250 #1212` in the `reserved-ids` block
  and #1212 lands those three as rows; each composes green against `main`, git merges the pair
  cleanly (different lines), and `test_lessons_ledger.py` fails on the union in **either** order.
  Whichever reaches the queue second is the one that fails, with a message about a diff it does not
  contain. When your diff touches a `reserved-ids` entry, compose against the head of the PR the
  entry names — it is written down for you — and prune the matching lines if you are second. Ledger
  **L191**; the reservation-specific form is in the block's own preamble in
  `docs/lessons-ledger.md`.

- **Re-check the PR is still open before pushing to its branch.** Merging main into an agent branch
  whose PR merged moments ago silently **re-creates the auto-deleted branch** — the tell is
  `[new branch]` in push output for a push you meant as an update. If you see it, delete the
  resurrected branch and stop.
- **Fetch refs individually.** `git fetch origin main <agent-branch>` aborts the **entire** fetch
  with "couldn't find remote ref" if the second ref was never pushed — leaving `origin/main` stale,
  so a clean branch falsely appears N commits ahead of main (seen 2026-07-20 on the #748 worker
  run). Fetch `main` on its own before comparing against it.
- Enter the queue with `gh pr merge <n> --auto` — no strategy flag: the queue sets it, and passing
  `--merge` or `--squash` prints "The merge strategy for main is set by the merge queue" (confirmed
  on hub + ffcadmin, 2026-07-20).
  - **That message is not a rejection, and this line used to say it was.** The flag is ignored; the
    enqueue happens anyway. On #1128 (run 127) `gh pr merge 1128 --squash --auto` printed that one
    line and nothing else, and the very next `gh pr merge 1128 --auto` answered
    `Pull request … is already queued to merge` with no command between them. `CLAUDE.md`'s queue
    section has always described the same string as an advisory on a **successful** `--auto`, so the
    two documents contradicted each other on identical bytes. Read the message as neither verdict —
    it says only which flag was discarded. Reading it as a refusal leaves a verified PR sitting
    un-enqueued, or sends a second merge command at a PR already in the queue. Ledger **L198**.

  `.auto_merge != null` confirms the enqueue took, but null does NOT prove a dequeue (it can read
  null while queued — see below).

  **Probe with a read before reaching for the mutation — and note that this file and `CLAUDE.md`
  have disagreed about which probe is authoritative.** `CLAUDE.md`'s merge-queue sections (see _"a
  `null` `autoMergeRequest` does not mean the enqueue failed — `mergeQueueEntry` is the proof"_)
  have always named the **`mergeQueueEntry` read** as the proof, and record it being decisive on
  #905 and on runs 176/177. This line named the mutation. Both work; only one of them is a write.

  Prefer the read. The per-PR form is in `CLAUDE.md`; the branch-level form additionally shows
  **ordering**, which is what you want after enqueuing more than one PR:

  ```bash
  gh api graphql -f query='query{repository(owner:"FreeForCharity",name:"FFC-Cloudflare-Automation"){
    mergeQueue(branch:"main"){entries(first:20){nodes{position state pullRequest{number}}}}}}'
  ```

  Preferring it is not stylistic: the command classifier latches after **any** write, so a mutation
  used as a probe can cost the rest of a run's _reads_. Run 214 sent a `resolveReviewThread`
  mutation and had the next call — a read-only `gh pr view --json headRefOid` — refused as
  `External System Writes`.

  Run 215 is the measurement for the silent case `CLAUDE.md` describes: `gh pr merge 1554 --auto`
  and `gh pr merge 1555 --auto` each printed **nothing at all**, not even the advisory above, and
  both PRs then read `auto_merge: null`, `mergeable_state: clean`, `merged: false` — byte-identical
  to a refusal. The branch-level query showed them queued at positions **1 and 2**,
  `AWAITING_CHECKS`. Silence plus a null is a **successful** enqueue; do not send a second merge
  command on that evidence.

  Keep the `enqueuePullRequest` mutation for the one case no read settles — an **empty** entry list,
  where "never enqueued" and "already merged and dequeued" look the same. Its "already in the queue"
  answer is also what you get when enqueuing directly:
  `gh api graphql -f query='mutation{enqueuePullRequest(input:{pullRequestId:"<node_id>"}){mergeQueueEntry{position state}}}'`
  - **Read the probe's answers apart, because some of them are failures wearing the wrong clothes —
    and do not treat the list below as closed.**
    `UNPROCESSABLE: "Pull request is already in the queue"` means queued — the answer you are
    usually after. A populated `mergeQueueEntry` means you just enqueued it. But
    `NOT_FOUND: "Could not resolve to a node with the global id"` means **your node id is wrong**,
    and it is indistinguishable at a glance from the legitimate reading "this PR no longer exists" —
    the shape that would make a run conclude a queued PR had vanished. Derive the id in the same
    command rather than pasting a literal: `PRID=$(gh pr view <n> --json id --jq .id)`. Hit on run
    75; cost was small only because the PR was known-good at the time.
    - And `UNPROCESSABLE: "Pull request is closed"` means it **merged** — the best outcome the probe
      can report, delivered as a bare `gh` error on stderr with a non-zero exit. Seen on ffcadmin
      #870 (run 128), where `gh pr merge --auto` on an already-green PR merged it outright and
      printed nothing, so the probe was the first thing that said so. Settle it on
      `gh pr view <n> --json state,mergedAt`, not on the error text.
    - And `UNPROCESSABLE: "Pull request Required status check \"<name>\" is in progress."` is the
      probe doing its documented job — it names the specific blocker, which is the whole reason the
      Debugging tip below prefers it over `gh pr merge --auto`. Wait for that check; do not re-fire
      the mutation in a loop.
    - **Anything not in this list is unclassified, not a fault.** This enumeration is a claim about
      the API at the time it was written and it decays like any other measurement; a reading you
      cannot place here means go and look at `state`/`mergedAt`, not that something broke. The list
      grew by two while the PR that added this paragraph was open — the closed-PR answer came from
      ffcadmin #870 and the in-progress-check answer from that PR's own enqueue attempt minutes
      later. Ledger **L201**.

- **Debugging tip:** `gh pr merge --auto` can mask the real blocker behind a GraphQL "rate limit"
  error. The `enqueuePullRequest` mutation returns the true reason (unresolved conversation, CodeQL
  still running, …).
- **Once a PR is in the queue, a branch-level check failure does NOT dequeue it — leave the branch
  alone.** Promoting a draft re-runs branch CI, and Phantom Revert Guard can fail there (branch
  behind `main`) while `.auto_merge` reads null — which looks like a bounce but is not: the merge
  group re-runs the required checks against `main` and merges anyway (seen on #797, 2026-07-21).
  Queued branches also reject pushes ("protected branch hook declined") and the update-branch API
  returns 422 "dequeue the associated pull request". Before syncing any "behind" branch, probe queue
  membership first (that 422, or `enqueuePullRequest` saying "already in the queue"); only merge
  `main` into a branch that is genuinely out of the queue.
- Never merge with `--admin`; never push to `main`.
- **Safety-table conflicts are normal, not a red flag.** Prettier reflows every row of
  `docs/workflow-safety-and-approvals.md` when a new cell widens a column, so two PRs that each "add
  one row" conflict across the whole table. Resolve by taking `main`'s table, re-inserting your row
  after its numeric neighbor, then `npx --yes prettier@3.8.1 --write` the file and re-run
  `python3 scripts/check-workflow-doc-consistency.py` + the catalog generator to confirm no drift.

## Adding or changing a workflow

1. Pick the next free number in the right category; file name `NNN-<slug>.yml`; display name
   `NNN. Target - Description [TAG]`.
2. Add a row to `docs/workflow-safety-and-approvals.md` (CI enforces coverage).
3. Regenerate the catalog: `python3 scripts/generate-workflow-catalog.py` (CI fails on drift).
4. Credentials via a `*-secrets-from-kv` composite action; jobs set `permissions: id-token: write`
   and an `environment:`.
5. Write workflows: `dry_run` input defaulting to `true`, a `concurrency` group
   (`cancel-in-progress: false`), and an approval-gated environment.
6. **Embedded logic gets a unit test.** If the workflow contains decision logic (a `github-script`
   block, non-trivial bash, pwsh parsing), add a scenario under `tests/workflow-logic/` — the
   harness extracts the real script from the YAML and runs it against fixtures (fake `gh`, mocked
   `core`/`context`). CI runs `tests/workflow-logic/run_all.py` on every PR; see that dir's README.
7. **Editing an already-tested step? Update its fixture in the same PR.** The workflow-logic harness
   extracts the _live_ script from the YAML, so changing a step's bash (new file copied, new env
   var, new `gh` subcommand) breaks that module's fixtures — and it surfaces only in the merge
   group, after review. Before editing a workflow, grep `tests/workflow-logic/` for its file name;
   if a module extracts the step you're touching, extend its fixture seeding/shim in the same PR
   (e.g. #732 added a `cp ../agentic-os-status.json …` to the 502 deliver step that
   `test_502_deliver.py`'s work-dir fixture didn't seed).

## Work claiming (avoid stepping on other agents)

Multiple actors (scheduled conductor runs, live sessions, Copilot agents, humans) share this backlog
and all authenticate as the same user. Before starting ANY issue:

1. **Available = `is:open -label:claimed`.** The pickup query is
   `org:FreeForCharity label:agentic-os is:open -label:claimed`. If an issue has the `claimed` label
   or an open linked PR, it is TAKEN — pick something else.
   - **Prefer `agent-ready`.**
     `org:FreeForCharity label:agent-ready is:open -label:claimed -label:blocked` is the same query
     narrowed to issues that are _actually pickable_: unclaimed, unblocked, one-PR-scoped and
     carrying acceptance criteria. `agentic-os` is the programme-wide **topic** label and stays on
     everything, so it also counts epics, machine-managed rolling issues (740/738 open and close
     those themselves), items blocked on a human with credentials, and durable findings kept as
     records — none of which an agent can execute. Counting the topic label is why the Conductor's
     "keep 5–15 open" band read 46 and drifted upward for eight consecutive runs of trimming that
     could never converge (#922). Add `agent-ready` when you file an issue that meets the bar.
     - **`-label:blocked` is load-bearing, and it is the half this line used to omit.** The sentence
       that ended _"remove it when the issue becomes blocked"_ made `agent-ready` and `blocked`
       mutually exclusive by convention only, and convention is not a filter. Groomers have
       deliberately kept both labels on an issue precisely so it **returns to the pool by itself**
       the moment `blocked` comes off — #1028 says so in as many words ("Both labels stay on, so it
       returns to the ready pool the moment the premise is settled"), which is the better design and
       was silently unsupported: the query as written had no `blocked` term, so #1028 sat in the
       pickup results for three days as a first-class candidate while being explicitly blocked
       pending a controlled experiment. Measured on run 130 against `main` `8774a1a`, over REST
       rather than the lagging search index: the documented query returned **42** issues and #1028
       was one of them; adding `-label:blocked` returns 41 and removes exactly that one. Picking it
       up would have been worse than wasted effort — its AC1 tells the implementer to write a
       diagnosis into `guard_bash.py` that #1028's own later comments show mis-explains the cases,
       and hook PRs are the class Clarke reviews by hand. **Two labels that contradict each other
       are a bug in the query, not in the labelling** — the grooming convention was right and the
       query was wrong, so fix the query and let the labels mean what groomers already use them to
       mean.
   - **An issue that states why it is blocked is making a claim about a tree that has since moved —
     re-run its probe before inheriting it.** A blocker is prose: it does not re-execute, no check
     fails when it stops being true, and nothing links it to the PRs that quietly fix it. #1042
     parked itself behind a `guard_bash.py` false positive it named verbatim; #1062, #1018 and #1115
     then landed on that file for unrelated reasons and none referenced #1042. Six days later,
     feeding seven real routine commands to the current guard returned **7 of 7 allow** — the
     blocker had been gone for at least a day and the issue still read as blocked. Nothing about a
     stale blocker looks stale, and a precisely-written one reads as more authoritative, not less.
     When grooming, spend the one command it takes to re-measure. Ledger **L197**.
   - **`-label:claimed` currently under-reports: check for a cross-repo PR before you start.** The
     backlog lives in the hub while much of the code lives in a template or site repo, so the normal
     shape is a hub issue implemented by a PR in another repository — and 737 neither runs in those
     repositories nor matches the qualified reference form they use. On 2026-07-30 three
     `priority: high` hub issues (#934, #893, #880) sat in the pickup query with finished PRs
     against them. Until #939 lands, search open PRs **org-wide** for the issue number before
     claiming: `gh api -X GET search/issues -f q='org:FreeForCharity is:pr is:open <N>'`.
   - **A grep for `refs #N` is not a check for "does any PR reference this issue".** The qualified
     cross-repo form — `Refs FreeForCharity/FFC-Cloudflare-Automation#934` — has the `owner/repo`
     between the keyword and the `#`, so a pattern anchored on `keyword` + `#` matches nothing and
     reports a _clean_ result. Match `(closes|fixes|refs)[: ]+(owner/repo)?#N`. This is the same
     blind spot as `claim-sync-lib.js`'s `LINK_RE`, and it fooled a conductor run before it was
     found in the code (#939).
2. **Claim before working**: add the `claimed` label AND post one comment
   `CLAIM: <actor> <planned-branch> <UTC timestamp>` where `<actor>` identifies you
   (`conductor-run-N`, `live-session`, `copilot-agent`, or a human name — the shared login does not
   identify you). Opening a PR that says `Closes #N` is also a claim (automation will sync the label
   from linked PRs once the claim-sync workflow lands).
   - **`Refs`/`Closes` CLAIM. To merely cite an issue, use a full link.** The two readings of
     `Refs #N` — "this PR does part of that issue" and "that issue is where the related work lives"
     — are indistinguishable to 737, which claims on both. A citation written as `Refs #N` therefore
     removes a live pickup from the query for as long as the PR stays open, silently and invisibly
     to its author: a docs draft citing #945 hid the run's designated top pickup for six hours
     (#948). So **cite with `https://github.com/FreeForCharity/<repo>/issues/N`** (or a bare
     `<repo>#N` with no keyword) and keep `Refs`/`Closes` for work you are actually taking. 737
     comments on the PR naming every issue it claimed, so a mistake is visible immediately — rewrite
     the reference as a link and remove the `claimed` label.
   - **From another repo, qualify the reference.** The backlog is here; the code usually is not. A
     bare `#N` in a template or `FFC-EX-*` PR means _that_ repo's issue #N, so write the hub issue
     out in full — `Refs FreeForCharity/FFC-Cloudflare-Automation#N`. That qualified form is what
     737's daily sweep reads to claim the hub issue on your behalf; a bare number claims nothing
     here and leaves the issue in the pickup query for someone else to duplicate (#939).
3. **Release on stop**: if you abandon the work, remove the label and comment. Claims with no open
   linked PR and no activity for 48h are considered expired and may be swept. **A draft PR holds a
   claim as hard as a ready one** — 737's daily sweep reports (never releases) every issue whose
   only claimant is a draft older than 48h, so if a draft of yours shows up there, promote it or
   close it rather than leaving the pickup suppressed.
   - **Multi-repo / multi-part issues: claim your portion, not the issue.** Post the
     `CLAIM: <actor> …` comment scoped to the part you are taking (name the repo/portion) and do
     **not** add the exclusive `claimed` label — the remainder must stay visible in the pickup
     query. When you finish, comment what you shipped and what remains (pattern validated on #748,
     2026-07-20). Caveat: the claim-sync workflow (737) will still add the exclusive label while
     your `Refs #N` PR is open (it parses `Refs` too, seen on #806 → epic #752, 2026-07-22) and
     auto-releases it only once the **last** open linked PR merges or closes (it checks all open PR
     bodies before removing) — during an open scoped PR, treat the label as advisory and the
     scoped-claim comment as the source of truth for what portion is taken.
4. **Fleet-wide file changes** (any file synced across the FFC-EX fleet, e.g.
   `post-deploy-smoke.yml`): claim the hub tracking issue FIRST — every fleet sync must have one —
   and before editing, check the target file's last commit in 2-3 fleet repos; a commit within the
   last hour means a rollout may be in flight (two sessions racing the same fleet fix produced
   conflicting variants on 2026-07-19).

### The landing sweep, and when it is finished (#1261, #1272, #1281)

The scheduled cloud worker opens each run with a **PR cap**: if 3 or more `agentic-os` PRs are open,
it spends the run landing them — fixing CI failures, addressing review comments, resolving threads,
updating PR descriptions — instead of starting new work. That rule lives in a prompt stored on
Clarke's account and, until this section, appeared nowhere in this repository, so a worker reading
`AGENTS.md` faithfully learned nothing about the cap or about when a sweep should stop. It has no
natural terminal state, and that is what this section supplies.

**A PR is _complete_ — not landing work — when all four hold:** CI green · **0 behind `main`** · all
review threads resolved · it already carries a landing-sweep comment. Check each open `agentic-os`
PR against that test **before** starting a sweep. Every clause is measured **per PR against
`main`**, which is what the test is for and also its limit. A PR that passes all four but is still a
draft is not complete: marking it ready is the worker's job (see **Merging**) — read "the cohort is
not the sum of its PRs" below before publishing any punch list built from it.

**A fully-complete PR set is a reportable failure of the system, not a clean result.** It means no
_worker_ action is available; it does not mean nothing is wrong. Five complete PRs aged 3–7 days is
the pipeline not running. The framing this section used to carry — "no landing work is available,
not _work to redo_" — is correct about the worker's next action and reads benign, and that is how
fifteen consecutive runs filed a two-week stall as a routine no-op (#1388). Report it as a stall
with a number attached, never as a state.

**Do not re-verify an unchanged tree**: re-measuring produces a verification matrix that reads like
progress and moves nothing. **But do measure the one thing the PRs cannot tell you — whether `main`
is moving.** "Every PR is complete" renders two different situations identically, and they need
different escalations:

| reading                                                                        | cause                                                                                                   | what the note must say                                                            |
| ------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------- |
| no merges at all in the recent window                                          | **nobody with enqueue rights is present**                                                               | escalate the absence                                                              |
| merges landing, none from the stalled cohort, **and the supervisor is silent** | **the landing actor itself is absent** — nothing is wrong with the PRs and no actor exists to move them | escalate the **supervisor's** absence, and say the cohort is merely waiting on it |
| merges landing, none from the stalled cohort, **supervisor alive**             | **queue starvation** — a human is present, working another lane                                         | escalate _that_, by name, with the punch list                                     |

**The middle row is the one this section was written without, and it is the one that actually
happened** (Conductor run 175). The first sixteen escalations measured `main` correctly, found it
frozen, and reported **starvation** — a human present and prioritising elsewhere. The true cause was
that the Conductor, which then both promoted and enqueued, had not run for **fourteen days**: six
complete PRs, nothing structurally wrong with any of them, and no actor to move them. Every fact
quoted was right and the label was wrong, which is the same failure this section exists to prevent,
one level in.

So **the merge reading alone cannot separate rows two and three** — both show merges landing and
none from the cohort. Spend one more read on the supervisor before choosing between them; the block
above on checking that the actor you are waiting on still exists is that read, and
`747. Repo - Conductor Liveness` is its mechanical form. A silent supervisor turns "a human is busy
elsewhere" into "the thing that lands PRs does not exist", and those need different notes to
different readers.

One call decides the merge half of it:

```bash
gh api 'repos/FreeForCharity/FFC-Cloudflare-Automation/pulls?state=closed&sort=updated&direction=desc&per_page=20' \
  --jq '.[] | select(.merged_at) | "\(.merged_at) #\(.number) \(.title)"'
```

Three parameters are each load-bearing, and dropping any one of them fails **toward the absent-human
reading** — the wrong answer, in the reassuring direction. All three were measured, two of them
after this section shipped without them:

- **`select(.merged_at)`**, because `state=closed` returns closed-**unmerged** PRs too, and counting
  one of those as a merge turns starvation back into absence.
- **`sort=updated`**, because the default is `created` — and the window is then the newest 20 PRs
  _by creation_, which is not the newest 20 merges. **This repo is a live instance, not a
  hypothetical:** the newest 20 closed-by-creation reach back only to 2026-09-22, while #1341 was
  created 09-19. The stalled PRs are by definition the **oldest-created** ones, so the moment one of
  them merges it is exactly the merge a `created`-sorted window drops. The discriminator would go
  blind to the event it exists to detect.
- **`direction=desc`**, and this one is a trap rather than a refinement. `direction` defaults to
  `desc` only while `sort` is `created` or absent; **once you name a `sort` it defaults to `asc`.**
  Measured: `state=closed&sort=updated` with no direction returns PRs **#1, #3 and #5, merged in
  November 2025**. So adding `sort=updated` _alone_ is strictly worse than changing nothing — it
  reports zero recent merges off a ten-month-old page. The two parameters are a pair; never add the
  first without the second.

**The sandboxed worker has `gh` and can issue this exact call** — what it does not have is
**GraphQL** (#1820, correcting what this line asserted on #1360's authority). So read it with
`gh api` as spelled above, or through the GitHub MCP server's **`list_pull_requests`** tool with
`state: closed`, `sort: updated`, **`direction: desc`** and the `merged_at` field — the `asc`
default applies identically there, and it was measured through that client. The discriminator is the
field, not the client.

Confirm `gh` with a real read (`gh api repos/{owner}/{repo} --jq .full_name`) and **never with
`gh auth status`**, which reports the token invalid in that sandbox while every REST call succeeds —
the false negative that most plausibly produced the claim this paragraph used to make. The full
capability split, both false probes and the rate-budget corollary are in `CLAUDE.md`; **#1360 keeps
its substance and loses its stated cause** (the readiness audit still needs a non-GraphQL path; the
reason the worker cannot run it is the 403, not a missing CLI). Prefer _"X is refused"_ —
falsifiable, and it names the substitute — to _"we do not have X"_ anywhere in this file: a
capability claim is per-session state with no invalidation, L261's defect one subsystem over. Ledger
**L378**.

Named bare, as `CLAUDE.md` names every other MCP tool (`actions_run_trigger`, `pending_deployments`,
`actions_list`, `get_job_logs`), because **the prefix is the runtime's, not the tool's**: the same
tool is `mcp__github__list_pull_requests` to a Claude Code session and something else again to
another agent, and this file is onboarding for _any_ of them. Match on the tool name and the
parameters; if your runtime's spelling differs, that is a prefix, not a different tool.

One residual imprecision, stated rather than left to be rediscovered: `updated_at` is not
`merged_at`, so an old PR commented on today outranks an untouched newer merge. It is a sound
**bound** rather than an ordering — `merged_at <= updated_at` always — so one page suffices unless
the page's oldest `updated_at` is still above the newest `merged_at` seen, in which case page
forward. #1341's `79e230e` paid for that reasoning in code; this is the hand-run form of it.

Measured instance — the run that filed #1388 and the run that fixed it: `main` had advanced **ten**
times on 2026-09-24/25 (#1370 #1371 #1373 #1374 #1376 #1378 #1379 #1382 #1383 #1384), **zero** of
them `agentic-os`, while #1341 #1346 #1347 #1361 #1386 sat `clean` and 0 behind. The Conductor
really was down and promotion really was blocked _by the Conductor_ — so every fact quoted in
support of the absent-human reading stayed true while the **inference** from it expired. L215's
shape one level up: the premise went stale, not the evidence.

**Escalate on persistence, not only on state.** Prescribing the same note however long the state has
held is what made it unreadable. Carry these, and let them grow:

- **how many consecutive runs** the cap has been held by complete PRs (fifteen, by #1388's count,
  before anything said so);
- **the age of the oldest complete PR**, in days — not "a while";
- **whether that count rose since the last run.** The cap is **monotonic by construction**: each run
  in the terminal state spends itself on the backlog, which opens one more PR, which becomes
  complete, which raises the cap. No worker run can lower it. A stall two weeks old must not read
  like one that started this morning.

**Never post a note byte-identical to the previous one.** It is indistinguishable from the last
fifteen, which is exactly why they went unread. At minimum it must carry the oldest-complete-PR age
and the merge-activity reading above: both change even when the verdict does not, so a reader sees
movement or its absence without diffing prose.

**Who does what on a complete PR: the worker promotes, the Conductor enqueues (changed
2026-10-11).** Until then both steps were the Conductor's alone, and run 153 put the cost exactly:
_"The verification was never the bottleneck. Promotion was, and promotion is ours alone."_ Drafts
also drew no AI review while they waited. Now a worker marks its own PR ready for review as soon as
CI is green, and works the reviews it draws (see **Every agent marks its own PR ready** under
[Merging](#merging-validated-flow--do-not-bypass)). The only step left for the Conductor is the
enqueue, under the merge condition in **Who merges** (a live session may enqueue under the same
condition), so a sweep that finds green, resolved PRs still in draft has found worker work, not a
Conductor wait.

**A PR in a Clarke lane is never worker-landing-work, whatever its state.** Run
`scripts/classify-merge-lane.py` as the **first** filter, ahead of the four-part test. Until
2026-11-15 every `.claude/hooks/` PR was Clarke's alone (#1027); on 2026-09-15 all four open
`agentic-os` PRs (#1297, #1310, #1312, #1313) were hooks PRs, a cap held entirely by work no worker
could move. Hooks PRs that only add lines are now category 5 (see **Merge categories**).

**"Escalate to a human" must name a destination a human actually reads.** #719 alone is not one —
that is its own tracked defect (**#1269**: 739's silence alarm fired 4 times correctly into #719
across a 30-day outage, with 0 addressees). Post the note on #719 _and_ follow #1269 for the
delivery channel rather than inventing one here.

**Before filing a sweep as a normal terminal state, check that the actor you are waiting on still
exists (#1339).** A complete PR set means no landing work is available — and it reads exactly the
same whether the Conductor is healthy with nothing to enqueue or has not run in five days. On
2026-09-14 it stopped mid-run and **~39 consecutive worker runs** each computed "0 worker-actionable
PRs" correctly, in increasing detail, and filed it as routine; the open pile grew 4 → 13 with all 17
monitoring workflows green. The sentence _"the only remaining action is promotion, which is the
Conductor's"_ (pre-2026-10-11 wording; the remaining action is now the Conductor's enqueue) is true
on a healthy day and true during an outage, and the cohort's state cannot tell them apart. **A
terminal state reached 39 times in a row is not a terminal state, it is an outage.**

So when the sweep terminates with 0 actionable PRs, spend one read on the supervisor before
concluding anything:

- **`747. Repo - Conductor Liveness`** measures this every two hours and keeps a rolling issue open
  while it holds. An open 747 issue, or a `conductor-silence` signal past its 6h warn threshold,
  means the run's one contribution is to escalate the **supervisor's** absence — not to re-verify an
  unchanged cohort for the tenth time.
- Reading it by hand is one call, and #719 is the same source 747 uses. **Match the separator
  loosely** — #719 has changed heartbeat format twice (bold `**Conductor run 174 — START**` since
  run 167, `## Run 166 — END` before that, bare `RUN 86 START` before ~87), so pin the run number
  and the phase word and let anything sit between them:

  ```bash
  gh api --paginate 'repos/FreeForCharity/FFC-Cloudflare-Automation/issues/719/comments?per_page=100' \
    --jq '.[] | "\(.created_at) \(.body[0:60])"' \
    | grep -iE 'run [0-9]+[^A-Za-z0-9]*(START|END)([^A-Za-z0-9]|$)' | tail -3
  ```

  A newest entry older than a few hours is the finding. Note this needs `--paginate` and a
  **streaming** `--jq`, for the two reasons in the rate-budget section above — and `per_page=100`,
  because `--paginate` does not raise the page size on its own. The default is **30**, and #719
  carries 871+ comments, so omitting it spends ~30 requests where 9 do the same work. That is a
  self-inflicted cost in the one section of this file that is about the shared rate budget.

  **Over-match on purpose here — on the SEPARATOR, not on the phase.** The two failure directions
  are not symmetric: a loose pattern shows you a worker comment that mentions a run, which you
  discard by reading it, while a tight one prints nothing and reads as _"no heartbeat found"_ —
  indistinguishable from the outage you are checking for. This line shipped tight and wrong:
  `run [0-9]+ .?(START|END)` allows exactly one character between the number and the phase, so
  against the four formats above it matched **1 of 4** — only the pre-87 bare form — and missed both
  spellings the log actually uses. Measured, not argued (Copilot caught it on #1341).

  That licence stops at the phase word, and the trailing `([^A-Za-z0-9]|$)` is what stops it.
  Without it `(START|END)` also matches `STARTED` and `ENDED`, and **that** over-match is not the
  harmless kind: it does not show you something you discard by reading, it shows you something that
  reads exactly like a heartbeat. Worse, it disagrees with the monitor — `CONDUCTOR_RE` carries
  `(?![A-Za-z0-9])` and rejects both — so the hand check would report a heartbeat 747 does not
  count, and an operator would dismiss a true alert as a false alarm. Measured on the four inputs:

  | line                            | this grep | `CONDUCTOR_RE` |
  | ------------------------------- | --------- | -------------- |
  | `**Conductor run 174 — START**` | match     | match          |
  | `run 174 END`                   | match     | match          |
  | `run 174 STARTED`               | **no**    | no             |
  | `run 174 ENDED`                 | **no**    | no             |

  Before the boundary was added the first column read `match` on all four. A diagnostic that is
  looser than the thing it diagnoses is worse than one that is merely loose.

  That makes three instances of one mistake in a single PR: the shipped `CONDUCTOR_RE` stopped at
  run 166 for the same reason, and the safety-table row broke on a related formatting assumption.
  **When you write a pattern against a log you do not control, enumerate its real formats from the
  log itself and test against all of them** — every one of these was written from the formats the
  author happened to have seen.

Nothing in this repository can restart the Conductor — it runs on an operator workstation reachable
only by @clarkemoyer — so the deliverable is the escalation, not a fix.

**Since 2026-10-19 there is no Conductor to restart.** An open 747 issue now means nothing is
landing: say so on that issue, and the remedy is a landing sweep from a live session in the Claude
project (see **Who merges**), not a workstation restart.

**The cohort is not the sum of its PRs — test it pairwise before publishing a punch list.**
`mergeable_state: clean` and `behind=0` are each evaluated **against `main`**, independently per PR,
so a set can be uniformly complete and still contain a pair whose **second** enqueue fails. Nothing
in the four-part test asks whether the complete PRs are mergeable **with each other**, and a punch
list that says "five enqueues, nothing else" inherits that gap: every clause true per PR, the batch
conclusion false. One loop, seconds, no network:

```bash
git merge-tree --write-tree origin/<branch-a> origin/<branch-b>   # rc 0 = clean, rc 1 = conflict
```

⚠️ **Read the output, not only the exit code — and do not redirect it away.** `rc 1` is also what a
**mistyped or unfetched ref** returns (`merge-tree: <ref> - not something we can merge`), measured
identical to a real conflict. So the first draft of this bullet, which ended `>/dev/null`, made the
two indistinguishable — and this failure points the expensive way: a phantom conflict invents a
coupling that is not there, and the enqueuer then serializes the cohort or hand-resolves a file
nothing is wrong with. A genuine conflict **names the path** with stage numbers:

```
100644 de98044…  1	docs/lessons-ledger.md
100644 83b8316…  2	docs/lessons-ledger.md
```

That is CLAUDE.md's non-zero-exit rule applied to a doc rather than a test: a check asserting a
failure code must also assert something about the output, or it cannot tell the system under test
from its own harness. Caught by the test module for this section, on the command this section ships.

Then publish an **order**, name the coupled pairs, and for each coupling give the end state the
second merge must reach — not merely "these two conflict". **A conflict whose resolution has a
correctness condition beyond applying cleanly is where the red actually lands**, because that
resolution passes review by eye and fails CI. `docs/lessons-ledger.md`'s `reserved-ids` block is the
known case (#1278): `test_lessons_ledger.py` fails in **both** directions — an undeclared gap is an
error, and so is a reservation for an id that has since become a row.

Measured on the #1388 cohort: nine of the ten pairs among #1341/#1346/#1347/#1361/#1386 compose
cleanly. #1346 (which appends row `L302`) and #1347 (which appends `L303` **and** declares `L302` in
`reserved-ids`) conflict in **either** order, and the natural resolution — markers removed, both
rows kept, block untouched — then fails that module. The correct end state is the same whichever
merges second: **both rows present in id order, and the `reserved-ids` block empty.**

Two mechanics for whoever promotes or enqueues, both already paid for:

- **The first `enqueuePullRequest` after `gh pr ready` is expected to fail** with
  `Required status check "Phantom Revert Guard" is expected`, even when that exact SHA already
  carries a green run of it. Promoting a draft re-registers the branch checks; it is a
  re-registration race, not a missing check. Poll the head SHA's `check-runs` and retry — do not
  diagnose it.
- **Do not pre-emptively `update-branch` on a PR that is 0 behind.** Being behind is the trigger,
  not promoting. A merge commit on a worker's branch is pure cost. Check first:
  `gh api repos/FreeForCharity/FFC-Cloudflare-Automation/compare/main...<branch> --jq '{ahead:.ahead_by,behind:.behind_by}'`.

## GitHub API rate budget (shared — be frugal)

Every agent session, scheduled task, and PAT-based workflow authenticates as the same user and
shares **one REST core budget and one GraphQL points budget** (cost varies per query, so heavy
queries drain the latter faster than a request count suggests), with separate reset anchors.
Concurrent sessions polling with GraphQL-backed commands have exhausted the points budget for hours.

**Read the budget, do not assume it — this section said 5,000/5,000 and the sandboxed worker
measures core 15,000 (#1820 AC4), on two readings five days apart, with `gh api user` still
answering `clarkemoyer`.** One call at run start settles it for the session you are actually in:
`gh api rate_limit --jq .resources.core.limit`. **The number is the finding; the cause is not
established** — it is consistent with the proxy injecting an App or Enterprise identity rather than
the user PAT #605 reasons about, which would mean this class does not draw on the shared pool at
all, but that is unconfirmed. So keep frugality as the standing rule: it costs nothing, and the
pessimistic assumption is the safe one while sessions are concurrent. Detail in `CLAUDE.md`.

- **Poll with REST only**: `gh api repos/OWNER/REPO/pulls/N`, `.../commits/SHA/check-runs`,
  `.../actions/runs/ID`. The `gh pr ...` / `gh issue ...` verbs are **GraphQL** — never put them in
  a loop.
- One consolidated watcher per concern, interval ≥ 60s, bounded iterations.
- GraphQL is for the few mutations that need it (`enqueuePullRequest`, `resolveReviewThread`) —
  single-shot; on `RATE_LIMIT`, read `gh api rate_limit` and wait for the reset instead of retrying.
- Create/close issues and comments via REST (`gh api .../issues --method POST`).
- **Reading the _newest_ comments on a long issue needs `--paginate`.** The comments endpoint
  returns at most 100 per page **oldest-first**, so on a 100+-comment issue (e.g. the Conductor Log
  #719) an unpaginated `gh api .../comments --jq '.[-3:]'` slices the tail of page **one** — the
  _earliest_ comments — not the latest. Use `gh api --paginate .../comments --jq '.[] | ...' | tail`
  (or request the last page explicitly). This silently breaks "the newest `START` comment is the
  source of truth for the run number" — a conductor run misread its own run number this way
  (2026-07-24).
  - **The `--jq` above must be a STREAMING filter, and that is load-bearing, not stylistic.**
    `--paginate` runs the expression **once per page** and concatenates the outputs. A streaming
    filter (`.[] | …`) emits one line per item, so the pages concatenate cleanly — which is why the
    form taught here is correct. An **array-building** filter (`--jq '[.[] | …]'`) emits one array
    **per page**: `[…][…][…]`, which is not valid JSON. `gh` exits 0 and says nothing, and the
    failure lands much later as a parse error at a byte offset in the middle of page 2, nowhere near
    the command that caused it (run 70, ~10 minutes and two wrong hypotheses). The fix is not the
    obvious one — `--slurp` is the right flag but **cannot be combined with `--jq`** — so fetch raw
    and flatten afterwards:

    ```bash
    gh api --paginate --slurp repos/OWNER/REPO/issues/719/comments > pages.json
    # pages.json is an array OF PAGES — flatten it before use
    ```

    `guard_bash.py` warns about the array-building shape (#989). It warns rather than blocks because
    reducing each page to a scalar and recombining downstream is legitimate — see
    `726-repo-rulesets-drift-audit.yml:205`, which does exactly that on purpose.

  - **Once the pagination is right, the FILTER is the next thing that silently dates the answer —
    and a long log has more than one format in it.** Run 133 derived its own run number from #719
    with `--jq 'select(.body|test("RUN [0-9]+ START"))'` and got **Run 86** against an actual 132.
    Every run since ~87 writes `## Run N — START` with an **em dash**, so the pattern matched only
    the pre-87 era it was written for. Nothing errored, and this is the failure mode to internalise:
    `--paginate` had correctly returned all 451 comments and the filter honestly reported the newest
    thing it could see, so the two bugs compose into one well-formed, in-range, 46-runs-stale
    number. **A wrong answer here is worse than an empty one** — an empty result gets investigated,
    and this one only surfaced because `state/CONDUCTOR.md` disagreed. The value cannot tell you it
    is stale, so assert something it cannot fake: that the newest match is **recent** (within a run
    interval of now), or that the match **count** is a sane fraction of the total the endpoint
    returned. Applies to any extractor over an append-only log — #719, a changelog, a CI history.
    Ledger **L215**.

    **And this bullet's own example went stale in exactly the way it warns about — #719 has carried
    THREE formats, not two.** "Every run since ~87 writes `## Run N — START`" was true when it was
    written and stopped being true at **run 167**, where the log switched to a **bold** form:
    `**Conductor run 174 — END** (2026-09-14 10:04–10:20Z)`. An agent following the sentence above
    would write the heading-only pattern again, which is what `739`'s
    `scripts/process-health-metrics-lib.js` had — so it reported "has not run since run 163" (#1343)
    while `747` and #1339 both read run **174**, the era ceiling rather than the Conductor's last
    breath (#1353). Read the enumeration out of **code** rather than retyping it from a doc, this
    one included. **There are two copies in the tree and they differ on purpose**: `RUN_HEADER` in
    `scripts/process-health-metrics-lib.js` (739) and `CONDUCTOR_RE` in
    `scripts/conductor-liveness-lib.js` (747, landed in
    [#1341](https://github.com/FreeForCharity/FFC-Cloudflare-Automation/pull/1341)). 747 admits a
    blockquote prefix and scans the whole body; 739 refuses both, because it also pairs START with
    END, so a blockquoted `END` there would retire a live dead-run alarm as well as fake a
    heartbeat. Read whichever module you are editing, expect them to differ, and do not "reconcile"
    them. The table below is a reading aid, not the source.

    | era      | spelling                          |
    | -------- | --------------------------------- |
    | run 167+ | `**Conductor run 174 — END** (…)` |
    | ~87–166  | `## Run 166 — END`                |
    | ≤86      | `RUN 86 START`                    |

- **An unpaginated list read cannot support an ABSENCE claim.** `per_page=100` is the maximum, not a
  guarantee, and the **default is 30**. A truncated list is indistinguishable from a complete one,
  so "X is missing" / "nothing is pending" / "zero failures" drawn from one may simply be false —
  run 64 nearly reported two incident-tracked workflows as deleted, and run 73 hit the same thing at
  the 30 default. Add `--paginate`, or compare `.total_count` against what you actually received.
  `guard_bash.py` warns (#971); a bounded single-page read is fine when you want the newest N and
  are claiming nothing about the rest.
  - **…and `--paginate` itself cannot support an absence claim, because its failure mode is to write
    the pages it already has to STDOUT and exit non-zero.** A mid-loop error therefore hands the
    caller a well-formed, in-range fragment with nothing in the data to say it is one — and composed
    with L50 (never read an exit code through a pipe) the fragment reads as the whole set. For a
    read that feeds a negative conclusion use **`scripts/gh_paginate.py`**, which pages `&page=N`
    itself, forces `per_page=100`, emits ONE valid JSON array, and **returns only when it has
    witnessed a short final page** — no witness, no value, and never a partial list (#1688):

    ```bash
    python3 scripts/gh_paginate.py 'repos/OWNER/REPO/issues?state=open&labels=agentic-os' --count
    python3 scripts/gh_paginate.py 'repos/OWNER/REPO/actions/workflows' --field path
    ```

    It also refuses the numeric-id form (`repositories/{id}/…`) up front, which the cloud worker's
    egress proxy answers with a 403 naming itself rather than the truncation it causes.

- **`gh api graphql --paginate` only advances a variable named exactly `$endCursor`.** `gh`
  substitutes the next page cursor into that name and no other, so a query declaring `$cursor` (or
  anything else) keeps `after:` null and **re-fetches page 1 until the budget stops it**. It fails
  silently and looks like success: a large file of well-formed, entirely duplicate rows. **The rate
  limiter is the only thing that ends it.** On 2026-07-30 this ran for ~6.5 hours in a backgrounded
  task, wrote **2,454,201 rows / 98 MB** — 24,542 re-fetches of page 1 — that `sort -u` collapsed to
  **107**, and **drained the shared 5,000-point GraphQL budget to zero**, starving every other agent
  session on the account until the hourly reset. (The 107-rather-than-100 is itself the proof: page
  1's _contents_ drifted as board items were added during those hours, while the page index never
  moved.) Two tells, and **the second one matters more**: a line count that is a clean multiple of
  100 with a `sort -u` that collapses it — and, if you background the command, a `gh api rate_limit`
  that keeps falling after you believe it finished. Do not conclude a backgrounded `gh` loop has
  stopped from a process listing; the 2026-07-30 run checked `ps` and saw no `gh`, then sampled the
  file at 18,000 rows and reported that figure — understating the real damage **136-fold**. The fix
  is
  `query($endCursor:String){ … items(first:100, after:$endCursor){ pageInfo{hasNextPage endCursor} … } }`.
  `guard_bash.py` now blocks the wrong-name form outright, since such a command can never return
  page 2. Plain **REST** `--paginate` takes no variables and is unaffected.

## Dispatch / watch / approve recipes

```bash
gh workflow run <file>.yml --ref main -f key=value          # dispatch
gh run view <id> --log                                       # read results
gh api repos/FreeForCharity/FFC-Cloudflare-Automation/actions/runs/<id>/pending_deployments \
  --jq '.[] | {env: .environment.name, id: .environment.id, can: .current_user_can_approve}'
gh api -X POST repos/FreeForCharity/FFC-Cloudflare-Automation/actions/runs/<id>/pending_deployments \
  -F "environment_ids[]=<env_id>" -f state=approved -f comment="approved"   # approve a gate
```

Poll runs in a background task with an `until` loop — never foreground-sleep.

**Reviewing a pending gate: resolve the run's own `head_sha` first (L155).** A run executes the code
at the SHA it was created from, _not_ the `main` you just fetched, and the gap is widest for exactly
the runs that sit at a gate — a scheduled run parked for days is reviewing a tree from days ago. Any
statement of the form "this run will/won't do X because the code does/doesn't contain Y" is a claim
about a specific tree, so name that tree before making it:

```bash
sha=$(gh api repos/FreeForCharity/FFC-Cloudflare-Automation/actions/runs/<id> --jq .head_sha)
git fetch origin "$sha" && git show "$sha":<path>          # read the code the run will run
git diff "$sha" origin/main -- <path>                      # empty => your working copy was safe
```

Read the file at that SHA, or diff just the paths your argument depends on — a large `rev-list`
distance does not by itself invalidate an analysis, and a small one does not make it safe. Run 106
reported that #1064's functions "do not exist" from a `main` fetched 36 seconds before they landed;
run 107 reviewed the 703 gate whose run is **123 commits** behind `main` and confirmed with one
`git diff` that `703-sites-list-generate.yml` is byte-identical across all 123 — same check,
opposite answer, and only the check tells you which case you are in.

**…and `--ref` can name a BRANCH, which is both a genuinely useful capability and the sharpest case
of the rule above.** `gh workflow run <file>.yml --ref <branch>` checks the workflow _and its
scripts_ out from that branch, so a fix to a pipeline can be validated against a real site **before
it merges** — on 2026-09-21 `706` was dispatched on `claude/new-heights-education-app-kr7yq0` and
the conversion passed a gate it had been failing, in production, against the charity's live site,
with the fix still in an open PR. Nothing else gives you that.

The other half is not optional. A branch dispatch runs **unreviewed code with the environment's
credentials**, so approving a gated run means checking which ref it is on, not only which workflow
it is:

```bash
gh api repos/FreeForCharity/FFC-Cloudflare-Automation/actions/runs/<id> \
  --jq '"\(.head_branch)  \(.head_sha[0:8])  \(.event)"'
# main  1ec71c6c  schedule          -> reviewed code
# claude/…  ff5155f1  workflow_dispatch -> an open PR's code, holding the gate's credential
```

`head_branch != main` is not a reason to refuse — it is a reason to read the diff at that SHA before
approving, using the commands above.

**When you read the run's logs to judge it, read the EMITTED annotations — never grep the log for
the annotation syntax (L178-B).** A step's `run:` body is echoed back into the log inside its
`##[group]Run …` block, so every `echo "::error::…"` the author wrote as a _fail-closed branch that
did not fire_ appears in the log as the literal text `::error::`. Grepping for that string returns
the script's source, not its output, and the two read identically:

```bash
# WRONG — returns the fail-closed branches the step never took
gh api repos/FreeForCharity/FFC-Cloudflare-Automation/actions/jobs/<job_id>/logs | grep '::error::'

# RIGHT — the runner renders an emitted annotation with a different prefix
gh api repos/FreeForCharity/FFC-Cloudflare-Automation/actions/jobs/<job_id>/logs > log.txt
grep -E '^\S+Z ##\[error\]' log.txt

# BEST for "did this step pass" — ask the jobs API, which has no prose in it at all
# `.steps[]?` (not `.steps[]`): a job that has not started yet carries `steps: null`,
# and the bare iterator dies on it with `jq: error … Cannot iterate over null`, rc=5,
# AFTER printing some job lines — a partial read that looks like a completed one.
gh api repos/FreeForCharity/FFC-Cloudflare-Automation/actions/runs/<id>/jobs   --jq '.jobs[] | "\(.name) \(.conclusion)", (.steps[]? | select(.conclusion=="failure") | "   FAILED \(.number): \(.name)")'
```

The discriminator is the **channel**, not the text: script source is `::error::` inside a `Run`
group, an emitted annotation is `##[error]`. Reading source as output inverts the finding in
whichever direction is worse for the run. On 2026-09-28 the same grep, twice in one run, reported
nine `::error::` lines in `706`'s `convert` job — a job that was **24/24 success with every gate
passed**, the nine being branches it never entered — and then returned `727`'s entire decision tree
while hiding the one line that was actually emitted
(`branch has untouched updates in critical paths`). A gate review is exactly where that matters: the
rehearsal log is the evidence the approval rests on.

**A failing-test count is not a problem count, and both documented counting rules report the test
(run 245, 2026-10-10).** `CLAUDE.md` already says never to score a suite by grepping `FAIL`, and to
read the `::error::workflow-logic tests failed:` line instead, because a truncated roster reports no
`FAIL` at all (L194). That remedy is right about _which modules_ failed and still under-reports _how
much is wrong_, because one failing test can carry any number of independent defects in its
assertion message. Both counters agree, and both are the wrong unit:

| signal on run 38068756569 (#1601) | said                     | actually |
| --------------------------------- | ------------------------ | -------- |
| `grep "  FAIL"`                   | 1 line                   | —        |
| `##[error]failure breakdown:`     | `1 assertion failure(s)` | —        |
| citations needing repair          | —                        | **2**    |

`test_every_source_citation_in_the_ledger_resolves_and_points_at_content` asserts
`not problems, "\n".join(problems)`, so every problem it found is in the message — the second one on
the **line after** the `FAIL` line. Nothing truncated and nothing lied: one test failed, and it had
two things to say. Reading the headline and fixing the anchor it named would have pushed a second
red for the same cause.

- **Read the assertion body, not the line that announces it.** `grep -A20 "  FAIL"` rather than
  `grep "  FAIL"`; the problems are the payload and the `FAIL` line is the envelope.
- **When a test aggregates over a population — citations, rows, workflows, files — assume more than
  one member is broken until you have enumerated them.** The guards in
  `tests/workflow-logic/test_lessons_ledger.py` are nearly all of this shape.
- **Fix the class, not the instance the message happened to name.** The run that found this
  enumerated every `run_all.py:` citation in the ledger instead of acting on the headline, which is
  the only reason both were repaired in one push.

Fifth member of the flattering-direction family `CLAUDE.md` tracks: the measurement is sound, the
count is honest, and the inference — "one failure, one fix" — is the defect. It differs from its
siblings in that following this repo's **own** documented remedy still lands on it, which is why it
is written here rather than as a correction to L194.

**A held gate also stops the schedule behind it, and `status=waiting` will not show you that
(L212).** A run parked at a gate holds its `concurrency` slot for as long as it waits, so the next
scheduled run is admitted to the group but gets **no job at all** until the older one is reaped.
Measured on 703 (`group: sites-list-generate`, `cancel-in-progress: false`), whose gate has now been
held for 68 consecutive runs: the 2026-08-03 run object was created `09:12:25Z`, and its `generate`
job carries `created_at == started_at == 2026-08-04T07:25:50Z` — the same second the 2026-07-27 run
was cancelled by 734. It neither missed its schedule nor reached the gate; it sat jobless for 22
hours. The list of waiting runs shows exactly one entry throughout and looks orderly, so ask the
**job**, not the run:

```bash
run=<id>
gh api "repos/FreeForCharity/FFC-Cloudflare-Automation/actions/runs/$run" --jq '"run  created \(.created_at)"'
gh api "repos/FreeForCharity/FFC-Cloudflare-Automation/actions/runs/$run/jobs" \
  --jq '.jobs[] | "job  created \(.created_at)  started \(.started_at)  \(.name) [\(.status)]"'
# run  created 2026-08-03T09:12:25Z
# job  created 2026-08-04T07:25:50Z  started 2026-08-04T07:25:50Z  generate [waiting]
```

A job `created_at` later than its run's is the signature. Report the **outcome** a long hold is
costing, not the hold: 703 has not regenerated the sites list since 2026-07-25, because each week's
run is queued behind the held one and then reaped.

**Triaging a CI anomaly: ask upstream first, then ask _which step_ failed (L159).** The check that
separates "our defect" from "their outage" is cheaper than every check that presupposes ours, so run
it before inspecting concurrency groups, `uses:` refs or the diff:

```bash
# Unauthenticated, no token, costs nothing against the GitHub rate budget.
curl -s https://www.githubstatus.com/api/v2/summary.json |
  grep -oE '"(name|status|description)": *"[^"]*"' | head -40
```

Read it in two parts, because they disagree and the disagreement is the point: `components[]` can
say `operational` while an `incident` is still `investigating`/`monitoring`. Neither is proof on its
own — settle it by finding a **real run that took a runner and finished** in the window you care
about. Then:

- **If `Set up job` is the failing step, no repository code ran**, so the break cannot be yours no
  matter how incriminating the diff looks (`Failed to resolve action download info` is the usual
  text).
- **A stalled run is not self-healing.** Runs cancelled with zero steps executed are recorded as
  `failure`, so a required check can go from a self-resolving `queued` to a terminal `cancelled` and
  auto-merge alone will no longer land the PR.
- **Before blaming an identity** (app vs user, signed vs unsigned) for a suppressed event, check
  whether that same identity **succeeded in this repo a few hours earlier**. One call, and it
  usually kills the attribution hypothesis outright.

**"No green checks" is two different states — get the jobs count before choosing a remedy (L160).**

```bash
gh api repos/FreeForCharity/FFC-Cloudflare-Automation/actions/runs/<id>/jobs --jq '.total_count'
```

| signature                                          | mode                  | do this                       |
| -------------------------------------------------- | --------------------- | ----------------------------- |
| **no run object** for the head sha                 | A — event never fired | act: close+reopen, or re-push |
| run exists, `queued`, **`total_count = 0`**        | B — no runner took it | wait; acting costs a head     |
| run exists, `queued`, 0 jobs, **platform healthy** | B, parked             | now close+reopen              |

Close+reopen re-fires `pull_request` checks on the **same sha** with no new commit (`reopened` is in
722's default types and 727's explicit list), which on this behind-count-gated queue is strictly
cheaper than the empty commit (L156).

**Signing off on a PR: quote the sha you checked, and re-read it before acting on someone's sign-off
— including your own (L161).** A review is bound to `headRefOid` and does not travel; a commit
landing between the review and the merge silently voids it while every surface still reads green.

```bash
gh pr view <n> --json headRefOid,mergeStateStatus --jq '"\(.headRefOid[0:7]) \(.mergeStateStatus)"'
```

**Verifying a publish: read the data artifact, never the rendered page (L162).** `mergedAt` says
nothing about what the CDN serves, and a status page that republishes its own log will hand back a
_previous_ run's claim about itself when you grep the HTML.

```bash
curl -s https://ffcadmin.org/data/agentic-os-status.json | grep -oE '"generated_at": *"[^"]*"'
```

**Asking what protects a branch: use the rules endpoint, never `branches/*/protection` (L184).**
Every FFC repo is governed by **rulesets**, and the legacy branch-protection endpoint does not see
them — it returns `404 {"message": "Branch not protected"}` for a branch that in fact requires a
pull request, status checks, code scanning, Copilot review and a merge queue. That failure fails
**open**: the literal reading of the 404 is permission, in the permissive direction, with no error
to notice.

```bash
gh api repos/FreeForCharity/<repo>/rules/branches/main --jq '[.[].type] | unique | join(", ")'
gh api repos/FreeForCharity/<repo>/rulesets --jq '.[] | "\(.name) [\(.enforcement)]"'
```

The first call gives the **effective** rules for that branch in one request; the second names the
rulesets producing them. A concrete tell that you asked the wrong one: `gh pr merge --delete-branch`
refusing with `Cannot use -d or --delete-branch when merge queue enabled` on a branch you had just
described as unprotected.

**Counting orphan branches: subtract the merge queue's own heads first (L209's sibling, L208).** The
usual figure is `remote heads` minus `open PR heads`, and while any PR is in the merge queue that
overstates it: the queue creates a `gh-readonly-queue/main/pr-<n>-<base-sha>` head which has no open
PR **by construction**, so the subtraction counts live queue machinery as an abandoned branch.

```bash
gh api --paginate "repos/FreeForCharity/<repo>/branches?per_page=100" \
  --jq '.[].name' | grep -vE '^main$|^gh-readonly-queue/'
```

The trap is self-inflicted and order-dependent: a run that enqueues a PR and _then_ counts gets one
more than a run that counts first, and neither number looks wrong. Run 131 measured 8 this way
against #986's inventory of 7, and the discrepancy was a queue head for a PR that same run had
enqueued twenty minutes earlier. **Name the difference rather than counting it** — a one-branch gap
against a known inventory is a question about the denominator before it is evidence of drift.

**Find a workflow's runs by FILE NAME, never by matching the run's `.name` (L33).** A run object's
`.name` is the rendered `run-name:`, not the workflow's `name:`. Workflow 228 titles its runs
`WHMCS Fraud Review (FraudLabs Pro)`, so filtering `actions/runs` for a name starting with `228`
returns **zero results while 228 is actively failing on a schedule** — a silent wrong answer, not an
error. Resolve the workflow first, then list its runs:

```bash
id=$(gh api repos/FreeForCharity/FFC-Cloudflare-Automation/actions/workflows/228-whmcs-fraud-review.yml --jq .id)
gh api "repos/FreeForCharity/FFC-Cloudflare-Automation/actions/workflows/$id/runs?branch=main&per_page=10" \
  --jq '.workflow_runs[] | "\(.created_at) \(.event) \(.conclusion)"'
```

Workflow 740 already gets this right (`740-scheduled-workflow-failure-alert.yml:170-170`) — the trap
is in ad-hoc queries, which nothing guards.

**Read `created_at` BEFORE `conclusion`, and never score a prediction against a tick that predates
the thing it is about.** The recipe above prints the timestamp first on purpose. A scheduled
workflow holds its previous verdict between runs — it has no state meaning _"not re-measured yet"_ —
so a fix that landed after the last tick leaves the monitor showing `failure` in exactly the colour
it would show if the fix had not worked. On 2026-09-11 run 153 cleared all 17 findings on board #9
at ~12:2xZ and predicted 745 would go green; 745's newest run was `34576090435` at **07:48:07Z**,
~3h45m _earlier_, and reading it as a falsification would have sent the next run hunting for a bug
in `scripts/audit-agentic-os-board.py` that does not exist. If the newest run started before your
change, the only correct verdict is **not yet evaluable** — log that as a result, not as a deferral,
so the run after you does not re-score it. When you need the answer sooner than the cron, measure
directly (most audit scripts run locally with `GH_TOKEN="$(gh auth token)"`) rather than
reinterpreting a stale run. Ledger **L267**.

**A dependency-advisory red is dated by the advisory's publication, not by your last commit.** The
sibling trap to L267: there, a scheduled workflow held a verdict that predated your fix. Here it
holds a verdict that postdates nothing at all — no code changed, and the repo went red anyway.
`pnpm audit --audit-level high` compares an unchanged lockfile against a database that moves without
you, so the transition from green to red carries **no commit to blame**, and every instinct that
says "find what broke it" is pointed at the wrong object.

Measured on 2026-10-11 across two repos. `FFC-IN-ffcadmin.org` and `FFC-EX-canary` both ran their
daily `Security Audit` green on **2026-09-30** and red on **2026-10-01**, and stayed red for 11
consecutive scheduled runs. Neither repo's `next` pin moved. What moved was
[`GHSA-vcvr-r3jv-pc5j`](https://github.com/advisories/GHSA-vcvr-r3jv-pc5j), published
**2026-09-30T14:48:30Z** — after that day's cron, before the next one. Two independent repos
flipping on the same tick is the signature: a code change cannot red-line repos that share no
commit, but an advisory covering a version range they both satisfy does it to all of them at once.

The same measurement produced the second half of the rule. `ffcadmin` **was** remediated — it moved
to `16.3.6`, exactly the patch floor for the 09-30 critical — and it is still red today, because
[`GHSA-cjq9-62q9-8jv4`](https://github.com/advisories/GHSA-cjq9-62q9-8jv4) published
**2026-10-07T20:30:55Z** and moved the floor to `16.3.8`. So a repo can be correctly fixed and go
red again a week later with no regression, and the rolling alert issue shows one unbroken 11-day
failure streak across **two different causes**. Scoring that streak as a single outage — or as a fix
that did not work — is wrong in both directions. (The mechanical half of this is #1152: 740 records
the run conclusion and not the cause, so a failure that changes cause reads as the same outage
continuing.)

What to do instead, before you attribute a `Security Audit` or `audit`-class red to anything:

1. **Read the repo's open Dependabot alerts and the newest `published_at` among them.** One call:
   `gh api repos/OWNER/REPO/dependabot/alerts?state=open --jq '...'`, and
   `gh api advisories/GHSA-xxxx --jq '.published_at, .severity'` for the dates. If the newest
   publication falls between the last green tick and the first red one, the advisory is your cause
   and **no commit is implicated**.
2. **Date the streak by cause, not by colour.** Use the workflow endpoint
   (`actions/workflows/<id>/runs?event=schedule`), not the repo run feed — the repo feed serves a
   slice capped across all workflows, which under-reports a daily job's history to a day or two.
3. **Separate inherent severity from reachability before escalating.** A `critical` from Dependabot
   is the advisory's severity, not this deployment's exposure. Every FFC site builds
   `output: 'export'` with `images.unoptimized: true` and ships static files to Pages — there is no
   Next.js server, route handler or middleware in production, so the server-side RCE paths in these
   advisories are **not reachable on the live sites**. Both templates carry that config and
   reference `next/og` in zero files, so the whole FFC-EX fleet inherits it. These bumps are
   CI-greening and build-runner hygiene. They are real work and they are **not** a production
   incident, and paging a human as though they were spends credibility that the next real incident
   needs.
4. **Check whether an open issue already says all of this.** #1511's body carried the reachability
   analysis in §"Severity: fix the CI, do not panic about production" from 2026-10-09; run 250's END
   nonetheless escalated the same facts as an unqualified 🚨, and runs 251 and 252 carried the
   escalation forward before run 252 re-derived the analysis from scratch and found it already
   written. A security escalation whose premise contradicts an open `priority: high` issue in the
   same repo is a regression against your own prior work, not a discovery.

## Key docs

| Doc                                                            | What                                                                                                |
| -------------------------------------------------------------- | --------------------------------------------------------------------------------------------------- |
| `docs/workflow-safety-and-approvals.md`                        | per-workflow safety levels, gates, guards                                                           |
| `docs/workflow-catalog.json`                                   | generated machine-readable catalog                                                                  |
| `docs/google-api.md`                                           | Google architecture (KV-backed), GA/GTM models, provisioning record                                 |
| `docs/whmcs-apim-routing.md` / `docs/whmcs-product-catalog.md` | WHMCS credential path + products                                                                    |
| `docs/charity-onboarding-lifecycle.md`                         | end-to-end charity onboarding order                                                                 |
| `docs/lessons-ledger.md`                                       | what previous sessions learned the expensive way — read before fleet, credential or monitoring work |
| `CLAUDE.md`                                                    | Claude-specific environment notes (sandbox constraints, auth quirks)                                |
| `docs/runbooks/working-from-a-project-thread.md`               | how a Claude project thread asks Clarke for things, checks live state, and uses existing workflows  |
