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
resolved review threads, and CodeQL results. A red check outside that list does not block a merge. A
rule does not hold for an actor who may bypass it; workflow 726 lists those actors.

- **"Code scanning is waiting for results from CodeQL"** is a separate gate from the required
  checks, so everything can be green. It wants an analysis for the current test-merge commit, and a
  push moves that commit. The error names the commits it accepts. Re-run the CodeQL workflow; do not
  push an empty commit (L542).
- **Blocked with everything green** is nearly always an unresolved review conversation (L275).

## Enqueue, and confirm it

Only once the merge condition holds, and only from a live session (a scheduled run may enqueue a
data-only pull request, category 3):

```bash
P=repos/FreeForCharity/FFC-Cloudflare-Automation/pulls/<n>
gh api -X POST $P/ccr/ready_for_review                       # cloud: mark ready, any time after CI is green
gh api -X PUT $P/ccr/auto_merge                              # cloud: enqueue, at that moment and not before
gh pr merge <n> --auto                                       # local: enqueue a PR that already meets it
```

In a cloud session, confirm with `git ls-remote --heads origin 'gh-readonly-queue/main/pr-<n>-*'`.
From a session with GraphQL, `mergeQueueEntry` on the pull request is the proof. Use this read, not
the enqueue mutation, to check, because some sessions refuse the reads that follow a write:

```bash
gh api graphql -f query='{repository(owner:"FreeForCharity",name:"FFC-Cloudflare-Automation"){
  pullRequest(number:<n>){ mergeQueueEntry{ id position state } }}}'
```

- **`autoMergeRequest: null` does not mean it failed.** That field is about auto-merge, not the
  queue (L226). `gh pr merge --auto` can also print nothing and still have worked, and its "merge
  strategy … set by the merge queue" line is not a refusal (L198).
- **The queue's own branch, `gh-readonly-queue/main/pr-<n>-…`, proves an entry when it is there.**
  It exists only while the queue works on that entry, so not finding it proves nothing (L230).
- **When the read shows no entry, the `enqueuePullRequest` mutation names the real blocker**, where
  `gh pr merge --auto` may print nothing or a false rate-limit error. "Already in the queue" means
  queued, "Pull request is closed" means it **merged**, and "Could not resolve to a node" means that
  your node id is wrong. Look up any other answer in the pull request's own state; the list is not
  complete (L201).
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

## Before you push to someone's branch

- **Check that its pull request is still open.** Pushing to the branch of a merged one silently
  creates the deleted branch again. The sign is `[new branch]` in the push output. Delete that
  branch and stop (L576).
- **Fetch one ref at a time.** `git fetch origin main <branch>` stops completely if the branch does
  not exist, and leaves `origin/main` old, so a clean branch looks many commits ahead (L577).

## A conflict in the safety table

Two pull requests that each add a row to `docs/workflow-safety-and-approvals.md` conflict across the
whole table, because prettier pads every row again. That is normal. Take `main`'s table, put your
row back after its numeric neighbour, run prettier on the file, then
`python3 scripts/check-workflow-doc-consistency.py` and the catalog generator (L578).

## Copilot's review

The rule is condition 2 in `AGENTS.md`, "The merge condition". Its test is a script:
`python3 scripts/copilot_review_condition2.py --pr <n>`.

- **Judge a review by the check run, and by whether the marker is anywhere in the body.** A banner
  above the marker once made 10 of 10 real reviews read as refusals (L573).
- **After an error body, only a new request can bring a review**, and it does not always. A push or
  a promotion does nothing. `requested_reviewers` is empty both before the bot is asked and after it
  has delivered, so confirm with the `copilot-pull-request-reviewer` check run on the head, and
  allow 10 minutes (L574).
- **Do not update many branches at once.** One sweep of `update-branch` calls gave 17 pull requests
  an error in place of a review. The cap is 3 at a time (L575).
- **A failure within a minute, with no output, is the size limit**, not chance. Asking again gives
  the same answer (L331).

## Can these pull requests land together?

- **Only a real merge answers it.** Merge both into a throwaway worktree and run the suite there. A
  clean text merge can still break (L166), and `git merge-tree` fed a tree id reports a conflict for
  every pair (L325).
- **A conflict is not incompatibility.** Read what collided. Two changes at the same spot, or two
  updates to the same ledger citation, usually both land. Say "either order, the second one redoes
  X", not "they cannot both land" (L555).
- **The answer expires** as soon as `main` or either branch moves, and the branches move most often
  (L351). A pull request's own green checks expire in the same way: nothing runs them again when
  `main` moves. If your change touches the ledger's `reserved-ids` block, compose it with the pull
  request that the entry names, and not only with `main` (L191).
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
