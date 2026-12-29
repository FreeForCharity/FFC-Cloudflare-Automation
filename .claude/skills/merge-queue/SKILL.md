---
name: merge-queue
description: >-
  Getting a pull request through this repo's merge queue, and telling a normal wait from a real
  block. Use when a pull request will not enqueue, seems stuck in the queue, reads BLOCKED,
  AWAITING_CHECKS or autoMergeRequest null, when a push is refused with "protected branch hook
  declined", when promoting a draft turns a check red, or when several open pull requests have to
  land in some order. Who may merge, and when, is in AGENTS.md "Merging" and comes first.
---

# The merge queue

**`AGENTS.md`, "Merging", decides who may enqueue and under which condition.** This skill only
covers the mechanics. Never use `--admin`, never push to `main`, and never turn on auto-merge for a
pull request that does not meet the merge condition.

## What must be green

Read the live rules instead of trusting a list:

```bash
gh api repos/FreeForCharity/FFC-Cloudflare-Automation/rules/branches/main --jq '.[]|{type,parameters}'
```

On 2026-12-29 they required `Validate Repository`, `Phantom Revert Guard` and `Test and Build`,
resolved review threads, and CodeQL results. A red check outside that list does not block a merge.

- **"Code scanning is waiting for results from CodeQL"** is a separate gate from the required
  checks, so everything can be green. It wants an analysis for the current test-merge commit, and a
  push moves that commit. The error names the commits it accepts. Re-run the CodeQL workflow; do not
  push an empty commit (L542).
- **Blocked with everything green** is nearly always an unresolved review conversation (L275).

## Enqueue, and confirm it

The commands for a cloud and a local session are in `AGENTS.md`, "Enqueueing once the condition
holds". From a session with GraphQL, `mergeQueueEntry` on the pull request is the proof:

```bash
gh api graphql -f query='{repository(owner:"FreeForCharity",name:"FFC-Cloudflare-Automation"){
  pullRequest(number:<n>){ mergeQueueEntry{ id position state } }}}'
```

- **`autoMergeRequest: null` does not mean it failed.** That field is about auto-merge, not the
  queue (L226). `gh pr merge --auto` can also print nothing and still have worked, and its "merge
  strategy … set by the merge queue" line is not a refusal (L198).
- **The queue's own branch, `gh-readonly-queue/main/pr-<n>-…`, proves an entry when it is there.**
  It exists only while the queue works on that entry, so not finding it proves nothing (L230).
- **The first attempt after a draft is promoted usually fails** with
  `Required status check "…" is expected`. The checks are registering again. Wait a minute and retry
  (L39).

## Waiting

`AWAITING_CHECKS` is normal, even for a few minutes after every check has passed (L39). Allow about
17 minutes from merge group to merge (median 16.6, longest 19.2, over 38 runs measured on
2026-10-07). Do not dequeue, push or edit the branch. Confirm the end with
`gh api …/pulls/<n> --jq .merged`.

## Changing a pull request that is already queued

A push is refused with `protected branch hook declined`, which never mentions the queue. Dequeue,
push, wait for the branch checks, then enqueue again. The two mutations take **different keys**
(L543):

```bash
gh api graphql -f query="mutation{dequeuePullRequest(input:{id:\"$PRID\"}){mergeQueueEntry{state}}}"
gh api graphql -f query="mutation{enqueuePullRequest(input:{pullRequestId:\"$PRID\"}){mergeQueueEntry{position state}}}"
```

Both want the pull request's node id, not the queue entry's `MQE_…` id.

## When Phantom Revert Guard fails on promotion

Promoting re-runs the guard, and it fails if the branch is more than 5 commits behind `main`. Check
first, and touch the branch only if the number says so:

```bash
gh api repos/FreeForCharity/FFC-Cloudflare-Automation/compare/main...<branch> --jq '{ahead_by,behind_by}'
gh api -X PUT repos/FreeForCharity/FFC-Cloudflare-Automation/pulls/<n>/update-branch
```

Update only a branch that is out of the queue. The commit count grows while a draft waits, so one
that was green for days can fail on age alone (L126, L138).

## Can these pull requests land together?

- **Only a real merge answers it.** Merge both into a throwaway worktree and run the suite there. A
  clean text merge can still break (L166), and `git merge-tree` fed a tree id reports a conflict for
  every pair (L325).
- **A conflict is not incompatibility.** Read what collided. Two changes at the same spot, or two
  updates to the same ledger citation, usually both land. Say "either order, the second one redoes
  X", not "they cannot both land" (L555).
- **The answer expires** as soon as `main` or either branch moves, and the branches move most often
  (L351).
- **Never resolve a ledger conflict by keeping both sides.** That ships duplicate rows (L43).

```bash
git fetch origin pull/$A/head:refs/ffc/pr$A pull/$B/head:refs/ffc/pr$B -f
WT=$(mktemp -d); git worktree add --detach "$WT" origin/main
git -C "$WT" merge --no-edit refs/ffc/pr$A
git -C "$WT" merge --no-edit refs/ffc/pr$B || git -C "$WT" diff --name-only --diff-filter=U
( cd "$WT" && python3 .claude/hooks/test_hooks.py && python3 tests/workflow-logic/test_lessons_ledger.py )
```

To check that both changes survived, search the merged file for strings taken from each pull
request's **added lines**, never from its title, and require zero hits on `main`. Do not add up line
counts: overlapping pull requests never sum (L556).
