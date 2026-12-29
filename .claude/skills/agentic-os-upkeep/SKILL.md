---
name: agentic-os-upkeep
description: >-
  Upkeep of FFC's Agentic OS: the public board (org project 9), the public status feed on
  ffcadmin.org, the log issue #719, the claimed label and workflow 737, and the check that a
  session's hooks and clock can be trusted. Use when a session starts and the hooks or clock check
  does not say `wired` or `ok`, when auditing or fixing the board, delivering or citing the status
  feed, looking in #719 for what was decided, or claiming, grooming or releasing an issue.
---

# Agentic OS upkeep

The local Conductor was retired on 2026-10-19 (`AGENTS.md`, "Merging"). Where older notes or ledger
rows say "the Conductor", read them as history.

## The public board

- **Nothing moves by itself.** Org project 9 adds no issue or pull request and updates no status
  (L25, L323). Every card is placed by hand.
- **Audit with the script:** `GH_TOKEN=… python3 scripts/audit-agentic-os-board.py` (add `--json`
  for data). It only reads, prints `expected=N board=M`, and exits non-zero on a finding or an
  incomplete read. Do not pipe it into `tail` and then read `$?` (L50).
- **To check one card,** ask the issue or pull request for its `projectItems`. The project's own
  list lags by seconds and costs many GraphQL points (L569).

  ```bash
  gh api graphql -f query='{repository(owner:"FreeForCharity",name:"FFC-Cloudflare-Automation"){
    issue(number:<n>){ projectItems(first:5){ nodes{ id project{ number } } } } } }'
  ```

- **After a batch, compare counts.** A loop that prints success per item cannot show the item it
  skipped: a last line with no newline is dropped, and `gh` inside `while read` eats the next line.
  Give `gh` `</dev/null`, separate columns with tabs because statuses contain spaces, and assert
  `processed == expected` (L546).

## The public status feed

The feed is `https://ffcadmin.org/data/agentic-os-status.json`; the page is `/agentic-os/`.
`/automation/` is the workflow catalog, a different page.

- **502 builds it once a day** (cron `17 7 * * *`), so it cannot confirm anything that moves in
  hours, such as waiting gates. Read `generated_at` first (L554, L152).
- **To deliver it by hand** when 502's delivery is broken, generate it with
  `GH_TOKEN=… python3 scripts/generate-agentic-os-status.py --output feed.json`, check that the
  command succeeded (L273), and open a pull request in FFC-IN-ffcadmin.org that updates
  `public/data/agentic-os-status.json`. If a second copy is ever published, add it to `FEED_PATHS`
  in `scripts/public-feed-freshness-lib.js` in the same pull request (L236).
- **Check the committed file, after the commit.** That repo reformats JSON in a pre-commit hook, so
  the staged file is not the final one (L568):

  ```bash
  sha256sum feed.json
  git cat-file -p HEAD:public/data/agentic-os-status.json | sha256sum    # the two must match
  ```

## The log issue, #719

- **#719 is the record of past runs.** A local state file is a copy that falls behind without
  showing it (L336).
- **You cannot find Clarke's reply by author.** Every agent posts as `clarkemoyer`, so a search for
  his comments finds the agents' own. Never take a yes to a gate from there. He answers in his
  Claude project, or by approving, dispatching or merging, and his silence is neither a no nor a yes
  (L552).
- No agent can approve or request changes on a pull request here, because they all share the
  author's account. Post blocking feedback as a comment and leave the pull request in draft (L544).

## Claiming an issue

The rules are in `AGENTS.md`, "Work claiming". What is behind them:

- **A `claimed` label set by hand lasts 48 hours**, then workflow 737 removes it. `Refs #N` in the
  pull request's **body** lasts as long as the pull request is open (L132, L129).
- **A citation written as `Refs #N` claims that issue too,** and hides it from every other agent
  (L44). 737 comments with every issue it claimed. If you see a mistake, replace the reference with
  a link and remove the label.
- **To find a pull request for an issue, match the qualified form as well:**
  `(closes|fixes|refs)[: ]+(owner/repo)?#N`. The code is often in another repo, and a pattern for
  `refs #N` alone finds nothing there (L38, L33).
- **`agentic-os` is a topic, not a queue.** It also counts epics, rolling issues and records.
  `agent-ready` means unclaimed, unblocked, one pull request in size, with acceptance criteria; add
  it when you file an issue like that (L587). Keep `-label:blocked` in the query, because an issue
  may carry both labels on purpose (L205).
- **Taking one part of an issue:** 737 may still add the label while your pull request with
  `Refs #N` is open. Until then the comment that names your part is the truth. When you finish, say
  what shipped and what remains (L585).
- **Run a recorded blocker's own test again before you accept it.** Nobody updates the issue when
  another change fixes the cause (L197).
- **A file that is synced across the FFC-EX fleet** is easy to change twice. Two sessions once fixed
  the same one in the same hour, in two different ways (L579).

## Start of a session

Only a session whose **project root** is this repo loads `.claude/hooks/`, `.claude/settings.json`
and these skills. A session that cloned several repos side by side loads none of them (L218, L361).
Run the two checks in `AGENTS.md`, "At the start of a session", and believe their answers over any
list of session types.

- **`HOOKS: NOT WIRED`:** render the settings into the session's root. They take effect at once, in
  the same session. The session may refuse this step; then follow the hook rules by hand and say so.

  ```bash
  python3 scripts/verify-conductor-hooks.py --render \
    --workspace /home/user --hub-clone /home/user/FFC-Cloudflare-Automation
  ```

- **`HOOKS: UNVERIFIED`:** the check had to guess the root. Pass `--workspace` only when you know
  it. A guess once made the check certify itself (L261). The full reasoning is in
  `docs/runbooks/conductor-hook-wiring.md`.
- **`CLOCK: SKEWED`:** take the time from the check's `authoritative` line. A host that had been
  asleep was once 11 hours behind, and it corrected itself before anyone could look (L270).
- **`CLOCK: UNVERIFIED`:** neither `gh` nor `curl` reached GitHub's `rate_limit` address. Use dates
  from GitHub. The address is fixed on purpose: the cloud proxy answers other addresses without a
  date (L300).

So "a hook covers it" settles a lesson only for sessions that load hooks. For the others, write the
rule down where they will read it.
