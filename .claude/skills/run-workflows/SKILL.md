---
name: run-workflows
description: >-
  How to dispatch, watch and read a GitHub Actions workflow in this repo, what happens at an
  approval gate, and what a cloud session can and cannot do. Use when asked to run, trigger, re-run
  or check a workflow; when a dispatch answers 403, 404 or 422; when a run sits at "waiting"; when
  provisioning a website repo with 701; or before moving a workflow to a read-only environment. For
  the order of workflows in onboarding a charity, use the charity-onboarding skill.
---

# Running workflows

Pick the workflow from `docs/workflow-catalog.json`, and check its safety level in
`docs/workflow-safety-and-approvals.md` first.

## Dispatch

```bash
R=repos/FreeForCharity/FFC-Cloudflare-Automation
# from a cloud session, where gh workflow run is refused (L359)
gh api -X POST $R/actions/workflows/<file>.yml/dispatches -f ref=main -f 'inputs[domain]=example.org'
# from Clarke's PC
gh workflow run <file>.yml --ref main -f domain=example.org
```

- **Every input is a string.** A number fails with `422 Invalid value for input`: send `"609"`. This
  applies to the GitHub MCP tool `actions_run_trigger` too.
- **A new workflow file answers 404 until it is on `main`.** A changed one can run from its branch
  with `ref=<branch>`, which is the way to test a fix on a real site before it merges. It then runs
  unreviewed code with the environment's credentials, so say so to whoever approves the gate (L127).
- Write workflows default to `dry_run=true`. Do the dry run and read its plan first.

## Approval gates

A run at `status: waiting` is waiting for a person, not failing. Never approve a write gate without
Clarke's explicit yes for that run; silence or an old yes is not one. Cloud sessions cannot approve
at all, and `.claude/settings.json` denies the call. Give him the run's link and one line on what it
will change.

Two rulings of his are behind this, and the later one decides:

- **2026-07-23:** the Conductor could approve a waiting gate when the job only reads, or is a dry
  run, **and** every credential it loads is read scope. The full test is in
  `docs/workflow-safety-and-approvals.md`, "Conductor auto-approval policy".
- **2026-10-19:** the Conductor is retired, and environment gates stay with Clarke (`AGENTS.md`,
  "Merging").

Workflow 753 is separate: it approves only the runs it started itself, for the actions on its own
list (`docs/charity-intake-autonomy.md`).

When Clarke approves from the command line, these are his commands, and two facts about them (L560):

```bash
gh api $R/actions/runs/<id>/pending_deployments --jq '.[] | {env: .environment.name, id: .environment.id}'
gh api -X POST $R/actions/runs/<id>/pending_deployments \
  -F 'environment_ids[]=<env_id>' -f state=approved -f comment="approved"
```

- Use `-F` for `environment_ids[]`. `-f` sends text, and the API rejects it.
- Read the POST's output for an error, and then confirm from the run's own `status`. The output's
  shape does not confirm anything, and hiding it hides a refusal.

**Before anyone approves, read the code that the run will execute.** A run uses the commit it was
created from, not the `main` you just fetched, and a run that waited for days uses an old one
(L155). Check too whether its title shows `dry_run` (L177).

```bash
gh api $R/actions/runs/<id> --jq '"\(.head_branch) \(.head_sha) \(.event)"'
git fetch origin <sha> && git diff <sha> origin/main -- <path>     # empty: your copy is the same
```

A branch other than `main` is no reason to refuse. It is a reason to read its diff first (L127).

## Watch and read

```bash
gh api $R/actions/runs/<id> --jq '{status,conclusion,head_branch,head_sha}'
gh api $R/actions/runs/<id>/jobs --jq '.jobs[]|{name,status,conclusion}'
gh api $R/actions/jobs/<job_id>/logs > log.txt      # emitted errors read ##[error], not ::error::
```

Poll in the background, never with a foreground sleep. The step summary has no API (L363). If the
run is red or stuck, go to the `ci-triage` skill.

## Provision a website repo (701)

**Never run `701. Website - Provision` for a domain with a live website.** Where FFC holds the zone,
its first step points the live domain at GitHub. Create that repo with 720 and follow the
`ffc-cutover` skill.

For a new domain, create an issue **with an assignee**; the assignment starts the run.

- Title `[WEBSITE REQUEST] <domain>`, labels `website-request`, `admin-provision`, `github-pages`,
  `cloudflare`. The body follows `.github/ISSUE_TEMPLATE/07-adminonly-provision-website.yml`.
- `### Website Domain (no http://)` holds the domain. `### Technical POC GitHub Username` holds the
  maintainer's login, or stays empty.
- **Put any explanation above the first `###` heading.** The parser takes everything up to the next
  heading or the end, so a note after the last section becomes part of the login, and the repo is
  made without its maintainer (L564).

If FFC holds the zone, the `dns` job waits for its gate first and the `repo` job starts only after
it, so there is no repo until both are approved.

## Moving a workflow to a read-only environment

List what it writes first. A later step may only have worked because the old credential could write:
726 failed at its last step, updating its own issue. Give a write to this repo's issues the job's
own `GITHUB_TOKEN` through a step-level `env:`, which wins over `GITHUB_ENV`, and declare
`issues: write` (L565, L12).

## Another way to the same result

Before you tell Clarke that a result is blocked, read how the blocked step does its work. When 502's
delivery failed on a dead credential, its generator needed only a `GH_TOKEN`, so the page could be
delivered by an ordinary pull request (L562). This never applies to a gate, a denied permission or a
credential that is his: those are answers, not obstacles.
