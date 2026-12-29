# Repo notes for Claude

@AGENTS.md

The line above loads `AGENTS.md`: the hard limits, the merge rules, the table of skills and where a
new lesson goes. If you cannot see its "Hard limits" in this session, open that file and read it
before you do anything else. This file adds only what is true for Claude sessions, so that no rule
stands in both. **Do not add lessons to either file.**

## In a cloud session

- `gh api` works over REST. GraphQL is refused, and so are `gh pr`, most `gh issue` commands and
  `gh workflow run`. `gh auth status` calls the token invalid even though it works. The error text
  and the `github-api-reads` skill name the substitutes.
- You can dispatch workflows, through REST or the GitHub MCP tools. You cannot approve a gate.
- The shell and a headless browser cannot load github.io, YouTube or most charity domains. A blank
  page there can be the sandbox, not the site. Look with the session's own browser tool or in
  Clarke's Chrome, or run `scripts/check-site-copy.mjs` through workflow 121.
- A session that cloned several repos side by side loads none of this repo's hooks or skills. Follow
  the hook rules yourself, and open a skill by its path: `.claude/skills/<name>/SKILL.md`.

Older comments that say "CLAUDE.md records …" or cite a section of `AGENTS.md` that is not there
mean the versions before 2026-12-29. Their rules are now in the skills and the ledger.
