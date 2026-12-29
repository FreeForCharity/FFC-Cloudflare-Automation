---
name: ci-triage
description: >-
  Find out why a check, a workflow run or a schedule in this repo is red, stuck, missing or silent
  before you blame a change. Use when CI fails for no clear reason, when checks never appear or stay
  queued, when a Security Audit or pnpm audit turns red with no commit behind it, when a scheduled
  workflow seems to have stopped, when a job log shows errors, or before you say that a fix did or
  did not turn a workflow green.
---

# Why is this red, stuck or missing?

Ask in this order. Each step is cheaper than the next one, and an early answer saves the rest. To
report what you find ("missing", "failing for a week"), use the `github-api-reads` skill too.

```bash
R=repos/FreeForCharity/FFC-Cloudflare-Automation
```

## 1. Is it GitHub's outage? (L159)

```bash
curl -s https://www.githubstatus.com/api/v2/summary.json |
  grep -oE '"(name|status|description)": *"[^"]*"' | head -40
```

A cloud session's shell cannot reach that address; read it with the session's web tool instead. A
component can read `operational` while an incident is still open, so confirm with a real run that
took a runner and finished in the same window. Before you blame an identity (an app, a user, an
unsigned commit) for an event that never fired, check whether that same identity worked here a few
hours earlier.

## 2. Did it run at all? (L160)

```bash
gh api $R/actions/runs/<id>/jobs --jq .total_count
```

| What you see                                       | What it means         | What to do                           |
| -------------------------------------------------- | --------------------- | ------------------------------------ |
| No run for the head commit                         | the event never fired | close and reopen the PR, or re-push  |
| A run, `queued`, 0 jobs, GitHub has an incident    | no runner took it     | wait                                 |
| A run, `queued`, 0 jobs, GitHub is healthy         | the run is parked     | close and reopen the PR              |
| A scheduled run whose job was `created` much later | an older run held it  | look for a run waiting at a gate (4) |

Read **check runs** (`$R/commits/<sha>/check-runs`), not the commit's `status`: Actions does not
write there, so it says `pending` for ever (L26).

Closing and reopening re-fires the checks on the **same** commit, which costs less than an empty
commit (L156). A run that was cancelled before any step ran does not start again by itself.

## 3. Which step failed, and what did it say?

- **If `Set up job` failed, no code from this repo ran**, so the change cannot be the cause (L159).
- **Read the errors the run emitted, not the script's text.** The log repeats each step's source, so
  every `echo "::error::…"` branch that never ran is in there too. An error that did fire reads
  `##[error]` (L277).

  ```bash
  gh api $R/actions/runs/<id>/jobs \
    --jq '.jobs[] | "\(.name) \(.conclusion)", (.steps[]? | select(.conclusion=="failure") | "  FAILED \(.name)")'
  gh api $R/actions/jobs/<job_id>/logs > log.txt; grep -E '^\S+Z ##\[error\]' log.txt
  ```

- **One failing test can hold several problems.** Read the whole assertion message
  (`grep -A20 "  FAIL"`), and fix everything it lists before you push again (L583).

## 4. Is a schedule really broken?

- **Find the runs by the workflow's file name.** A run's own title is not the workflow's name, and a
  repo-wide list of runs covers only a short time, so a search there can say "never ran" about a
  workflow that fails every day (L344).

  ```bash
  gh api "$R/actions/workflows/<file>.yml/runs?branch=main&per_page=10" \
    --jq '.workflow_runs[] | "\(.created_at) \(.event) \(.conclusion)"'
  ```

- **Read the date before the result.** A schedule keeps its last colour until it runs again. If the
  newest run started before your fix, the answer is "not known yet", not "the fix failed" (L267).
  Most audit scripts can be run by hand when you cannot wait.
- **A run waiting at a gate blocks the next one.** It holds the `concurrency` slot, so the next
  scheduled run exists with no job until the first one is approved, cancelled or reaped. The list of
  waiting runs shows only one entry. Report what the wait costs, such as "no new sites list since
  July 25" (L212).

## 5. A security audit is red and nobody changed anything (L584)

`pnpm audit` compares an unchanged lockfile with a database that moves. When unrelated repos turn
red on the same day, suspect a new advisory, not a commit.

1. Compare the newest advisory's publication date with the runs. If it falls between the last green
   run and the first red one, that is the cause.

   ```bash
   gh api 'repos/<o>/<r>/dependabot/alerts?state=open&per_page=100' \
     --jq '.[] | "\(.security_advisory.published_at) \(.security_advisory.severity) \(.security_advisory.ghsa_id)"' | sort
   ```

2. Date the streak by cause, not by colour. A repo can be fixed correctly and turn red again a week
   later for a new advisory, and the alert issue shows one unbroken streak.
3. Say how it affects the live sites before you escalate. FFC sites are static exports on GitHub
   Pages, so an advisory about the Next.js server does not reach them (L367).
4. Look for an open issue that already says so before you write it up as news.
