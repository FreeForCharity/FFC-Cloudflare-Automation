---
name: agentic-os-upkeep
description: >-
  Upkeep of FFC's Agentic OS: the public board (org project 9), the public status feed on
  ffcadmin.org, the log issue #719, the claimed label and workflow 737, and the check that a
  session's hooks are loaded. Use when auditing or fixing the board, delivering or citing the status
  feed, looking in #719 for what was decided, claiming an issue, or when a session may be running
  without this repo's hooks.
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

A `claimed` label set by hand lasts 48 hours, then workflow 737 removes it. Put `Refs #N` in the
pull request's body instead; 737 sees it and adds a claim that lasts (L132, L129). A citation
written as `Refs #N` claims that issue too (L44).

## Are this repo's hooks loaded?

Only a session whose **project root** is this repo loads `.claude/hooks/`, `.claude/settings.json`
and these skills. A session that cloned several repos side by side loads none of them (L218, L361).
Run the check in `AGENTS.md`, "First: check whether this repo's hooks are loaded for YOU", and
believe its answer over any list of session types. Pass `--workspace` only when you know the project
root; a guess once made the check certify itself (L261). The full reasoning is in
`docs/runbooks/conductor-hook-wiring.md`.

So "a hook covers it" settles a lesson only for sessions that load hooks. For the others, write the
rule down where they will read it.
