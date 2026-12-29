---
name: github-api-reads
description: >-
  How to read GitHub without drawing a wrong conclusion. Use before you report that something is
  missing, zero, green, healthy, stale or still open from a `gh api`, `gh search` or MCP read; when
  you page through issues, pull requests, runs or comments; when a write seems not to have taken;
  when GraphQL is refused or rate limited; when `mergeable` reads unknown; and before you say how
  long a workflow has been failing.
---

# Reading GitHub safely

These traps share a shape: the answer is well formed, plausible and wrong. The short budget rules
are in `AGENTS.md`, "GitHub API rate budget".

## Which client works where

- **Cloud session:** `gh api` over REST works. GraphQL is refused with a 403 that names the
  substitutes, and so are the `gh` commands built on it, such as `gh pr view`, `gh pr create`,
  `gh pr ready`, `gh pr merge` and `gh workflow run` (L359). Use REST and the `pulls/{n}/ccr/…`
  routes in the table below.
- **Probe `gh` with a real read:** `gh api repos/{owner}/{repo} --jq .full_name`. In a cloud session
  `gh auth status` calls a working token invalid, because the proxy supplies its own credential.
- **When GraphQL is rate limited, REST still works.** `gh api rate_limit` does not show that limit,
  so the only test is one real GraphQL call: `gh api graphql -f query='{viewer{login}}'` (L320).

| Instead of            | Use                                                                                  |
| --------------------- | ------------------------------------------------------------------------------------ |
| `gh pr view <n>`      | `gh api repos/{o}/{r}/pulls/<n>`                                                     |
| `gh pr list`          | `gh api 'repos/{o}/{r}/pulls?state=open&per_page=100'`                               |
| `gh pr create`        | `gh api repos/{o}/{r}/pulls --method POST --input body.json`                         |
| `gh issue comment`    | `gh api repos/{o}/{r}/issues/<n>/comments --method POST --input body.json`           |
| adding a label        | `gh api repos/{o}/{r}/issues/<n>/labels --method POST -f 'labels[]=<name>'` (L193)   |
| `gh pr ready` (cloud) | `gh api -X POST repos/{o}/{r}/pulls/<n>/ccr/ready_for_review`                        |
| review threads        | cloud: `pulls/<n>/ccr/review_threads`; elsewhere GraphQL only, `gh pr view` has none |
| queue state           | `git ls-remote --heads origin 'gh-readonly-queue/*'`; empty proves nothing (L230)    |

`--input` also spares you shell quoting for a body with backticks, newlines or `$`.

## Before you say "missing", "none" or "zero"

1. **Use `scripts/gh_paginate.py`.** A list returns at most 100 items with no warning that more
   exist, and `--paginate` prints the pages it already has when it fails partway. The helper returns
   the whole list as one JSON array, or refuses (L375).

   ```bash
   python3 scripts/gh_paginate.py 'repos/OWNER/REPO/issues?state=open&labels=agentic-os' --count
   python3 scripts/gh_paginate.py 'repos/OWNER/REPO/actions/workflows' --field path
   ```

2. **If you use `--paginate` yourself,** its `--jq` runs once per page. A filter that prints one
   line per item is fine. One that builds an array gives invalid JSON (L68, `guard_bash.py` rule 9).
   One that takes `last`, `length` or `max_by` gives one plausible answer per page and never an
   error (L551). `--slurp` cannot be combined with `--jq`.
3. **Check each parameter's name.** GitHub ignores one it does not know: `label=` for `labels=`,
   `sort=` on issue comments, a shortened `head_sha` (L109). If filters that must differ return the
   same count, no filter ran. Print the counts side by side.
4. **Never prove absence with `gh search`.** Its index lags, and it misses old items as well as new
   ones. List each repo over REST (L348).
5. **For new comments,** ask `issues/{n}/comments?per_page=100&since=<time>`. That endpoint ignores
   `sort` and `direction` and lists the oldest first, so the last item of an unpaged read is old,
   not new (L586).
6. **Check that the newest match is recent.** A pattern written for one format of a long log returns
   the last entry in that format, with no error (L215).
7. **For lists that do sort, name the direction too.** `pulls?sort=updated` without `direction=desc`
   returns the oldest page (L581).

## What protects a branch, and which branches are abandoned

- **Ask `rules/branches/main`, never `branches/main/protection`.** The second one answers 404
  "Branch not protected" for a branch that rulesets protect (L184).
- **Leave out the queue's own heads when you count orphan branches.** `gh-readonly-queue/…` never
  has an open pull request. Name the branches that differ; do not only count them (L208).

## Sharing the budget

- Sessions, scheduled tasks and workflows can share one account's budget, and a burst in one place
  breaks writes in another (L418). Read your own limit with
  `gh api rate_limit --jq .resources.core.limit`; it is not the same in every kind of session.
- **GraphQL paging needs a variable named exactly `$endCursor`.** Any other name fetches page 1
  again and again until the budget is gone. The Bash hook blocks it (L37).

  ```text
  query($endCursor:String){ … items(first:100, after:$endCursor){ pageInfo{hasNextPage endCursor} … } }
  ```

- A loop that you started in the background may still be running. Watch whether the budget keeps
  falling, not only the list of processes (L37).

## After a write

- **A negative read straight after a successful write means "unknown", not "failed".** Read again
  before you retry (L569). The write's own response is not proof either; read back the state it
  should have changed.
- **A 200 does not mean the field changed.** REST ignores fields it cannot write: `PATCH` with
  `{"draft":false}` answers 200 and the pull request stays a draft (L559).
- **Ask the endpoint that owns the state.** For a board card, the item's own `projectItems`
  connection answers at once, while `gh project item-list` lags (L569). `autoMergeRequest` and
  `.auto_merge` never show merge queue membership (L226).
- **`mergeable: null`, `unknown` or `UNKNOWN` means "not computed yet".** The first read starts the
  work, in REST and GraphQL alike. Read twice and use the second answer. If every pull request in a
  batch reads unknown, that is why (L238).

## Workflow runs and health

- **A run count is not a time window.** On a busy day the newest 40 runs span under an hour. Ask
  each scheduled workflow for its own runs, or use the filter that is applied before the page is
  cut: `actions/runs?status=failure&per_page=30`. Workflow 740 already answers "which schedule is
  failing" (L69, L102).
- **To say how long something has been broken, read back to its last success.** If the page holds no
  success, say "at least" (L567).
- **A runs list can return an old page in the newest position.** Ask for about five, take
  `max(created_at)`, check the dates, and compare with a run you already know. A second read that
  disagrees is the only sign (L316, L334).
- **Find runs by workflow file, not by name.** A run shows its own title without the number, so 502
  does not appear when you grep for `502`. File names cannot be guessed from the number either: list
  `.github/workflows/`. The recipe is in the `ci-triage` skill (L344).
- **Your own dispatch says nothing about the schedule.** 740 counts only runs whose event is
  `schedule`, so a manual run neither closes nor opens its alerts (L553).
