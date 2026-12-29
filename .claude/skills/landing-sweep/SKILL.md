---
name: landing-sweep
description: >-
  Land the open agentic-os pull requests, and report honestly when none of them can move. Use when
  you start a scheduled worker run and the pull request cap is reached, when asked to land, sweep,
  promote or enqueue the open pull requests, when every open pull request looks finished and nothing
  merges, when workflow 747 raises an issue, or before you publish a list of pull requests to
  enqueue.
---

# Landing the open pull requests

The scheduled cloud worker opens each run with a **cap**: if 3 or more `agentic-os` pull requests
are open, it spends the run landing them instead of starting new work: fix CI, answer reviews,
resolve threads, update descriptions. Who may mark ready and who may enqueue is in `AGENTS.md`,
"Merging". In short, the worker marks its own pull requests ready, and a live session enqueues.

### The landing sweep, and when it is finished

1. **Take out the Clarke lanes first.** Run `python3 scripts/classify-merge-lane.py --pr <n>` on
   each one. A pull request that waits for him is not landing work, whatever its state.
2. **A pull request is complete when all of these hold:** CI green, 0 behind `main`, all threads
   resolved, marked ready, and it already carries a landing-sweep comment. Everything else is work:
   do it.
3. **Do not re-verify an unchanged tree.** It produces a table that reads like progress and moves
   nothing.

**A fully complete set is a reportable failure of the system, not a clean result (#1388).** It means
that a worker has nothing left to do, and that nothing is landing. Say which cause it is, with
numbers (L580).

#### Which cause is it?

```bash
gh api 'repos/FreeForCharity/FFC-Cloudflare-Automation/pulls?state=closed&sort=updated&direction=desc&per_page=20' \
  --jq '.[] | select(.merged_at) | "\(.merged_at) #\(.number) \(.title)"'
```

| What you read                               | Cause                                        | What to report                          |
| ------------------------------------------- | -------------------------------------------- | --------------------------------------- |
| No merges at all lately                     | nobody who can enqueue is present            | the absence                             |
| Merges, none from this set, and 747 is open | nothing is landing this kind of pull request | that a live session has to sweep        |
| Merges, none from this set, 747 is quiet    | queue starvation: someone is on another lane | that, by name, with the list to enqueue |

Each parameter in that query is load-bearing:

- `select(.merged_at)`, because `state=closed` also returns pull requests that were closed unmerged.
- `sort=updated`, because the default lists the newest **created**, and the stalled ones are the
  oldest.
- `direction=desc`, because naming a `sort` changes the default: it then defaults to `asc` and
  returns the oldest page in the repo (L581).

With the GitHub MCP server's `list_pull_requests` tool, use `state: closed`, `sort: updated` and
`direction: desc`, and read `merged_at`. `audit-open-pr-readiness.py` needs GraphQL, so it cannot
run in a cloud session (#1360).

**Workflow `747. Repo - Conductor Liveness` checks every two hours whether anything is landing.**
Since the local Conductor was retired on 2026-10-19, an open 747 issue means that nothing is: say so
on that issue. The remedy is a sweep from a live session in the Claude project. A stop like this
once lasted 14 days while about 39 worker runs each reported a normal, finished sweep.

#### What the report must carry

- how many consecutive runs the cap has been held by complete pull requests;
- the age of the oldest complete PR, in days;
- whether that count rose since the last run. It is monotonic: each run in this state opens one more
  pull request, and no worker run can lower it;
- the merge-activity reading from the table above.

**Never post a note byte-identical to the previous one.** Fifteen identical notes hid a two-week
stall. Post it where a person reads it: #719 alone is not such a place (#1269).

#### Before you publish a list to enqueue

Each "clean" is measured against `main`, one pull request at a time. Two clean ones can still break
each other, so test them pairwise:

```bash
git merge-tree --write-tree origin/<branch-a> origin/<branch-b>
```

Exit 0 is clean and exit 1 is a conflict. **A mistyped or unfetched ref also exits 1**, with
`not something we can merge`, so read the output: a real conflict names the file (L582). A clean
text merge can still fail the tests; the `merge-queue` skill, "Can these pull requests land
together?", has the full check (L166).

Then publish an order, name the coupled pairs, and for each coupling give the end state that the
second merge must reach. "These two conflict" is not enough: the known case is the `reserved-ids`
block in `docs/lessons-ledger.md` (#1278), where keeping both sides applies cleanly and then fails
CI.

**The measured case (#1388).** `main` moved ten times in two days while #1341, #1346, #1347, #1361
and #1386 sat complete, and fifteen runs reported that nobody was there to merge. Every fact they
quoted was true, and the conclusion had expired (L215). Nine of the ten pairs merged cleanly. #1346
and #1347 did not: whichever came second had to keep both ledger rows **and** empty the
`reserved-ids` block.

## Reading the #719 log for a heartbeat

The log's run headers have changed format three times: `RUN 86 START`, `## Run 166 — END`,
`**Conductor run 174 — END**`. A pattern written for one of them returns an old run and no error
(L215). Take the pattern from the code: `CONDUCTOR_RE` in `scripts/conductor-liveness-lib.js` (747)
and `RUN_HEADER` in `scripts/process-health-metrics-lib.js` (739). They differ on purpose.
