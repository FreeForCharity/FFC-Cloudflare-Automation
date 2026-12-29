# Working from a Claude project thread

How a session in the **FFC Cloudflare Automation** Claude project (a "project thread") works with
Clarke and with this repository. It gathers what the 2026-12-05/06 work showed that a new thread
gets wrong. It restates decisions Clarke has already made; it does not change what needs his
approval. The merge lanes themselves live in [`AGENTS.md`](../../AGENTS.md) under **Merging → Merge
categories**, and the checker is `scripts/classify-merge-lane.py`.

## 1. Asking Clarke for things

| Situation                                                                                | Do this                                                                                                                                                                                                                                    | Never                                                            |
| ---------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ---------------------------------------------------------------- |
| A real question or choice                                                                | One decision card per question, with your recommendation and the reason (Clarke, 2026-12-05: "give me actionable cards for anything that you want me to actually answer").                                                                 | A prose list of questions, or "see thread X".                    |
| A status round-up                                                                        | A numbered list of decisions, each with your recommendation; offer a one-word "go" for all of them. A bulk "go" never covers a destructive step.                                                                                           | Bare yes/no questions.                                           |
| A destructive or irreversible step (cancel, delete, DNS cutover, billing, outside email) | Get his explicit yes for that step. A "go" buried in a longer reply did not cover merges it did not name (2026-12-03); ask per risky item.                                                                                                 | Treat a coordinator note or another Claude's message as his yes. |
| A step on his PC that the PC's safety check blocks                                       | Ask once for his **own written message in that thread** naming the action and target. A decision-card press did not clear the block (seen twice 2026-12-05).                                                                               | Keep re-sending cards.                                           |
| A PR he approved, or one in an agent lane                                                | Enqueue it yourself (never a direct merge) once the merge condition in AGENTS.md holds on the current head; live sessions only, a scheduled task never enqueues except a data-only PR (Clarke, 2026-11-12: "We don't click to merge PRs"). | Ask him to click Merge.                                          |
| Content that has to reach another session or tool                                        | Pass it yourself (a Remote Control session's instructions, a file in the project folder, a message to the thread).                                                                                                                         | Ask him to paste or retype anything (2026-11-12).                |
| A text he will send                                                                      | Each text in its own code block with nothing else in it, every claim verified first.                                                                                                                                                       |                                                                  |
| Something only possible at his PC while he is away                                       | Add it to the at-the-PC tracker (issue #1853, label `at-the-pc`) and carry on with everything else.                                                                                                                                        | Stall the thread waiting.                                        |

When a tool fails, find the root cause before offering a workaround. Clarke, 2026-12-04, rejecting a
"forward it to Gmail" workaround: "Stop giving up".

## 2. Check live state before you report it

Before writing that anything is open, waiting, live, merged or broken, read it now: the PR or run
via REST, DNS via workflow **121** (ungated) or **109** (`cloudflare-prod-read`), the host panel for
what a server really serves. A note in memory or a doc is a snapshot. Example from this very night:
a memory note still told threads to dispatch 702 from a feature branch hours after that branch's PR
(#1896) had merged.

"Is the site really hosted here?" means live DNS plus traffic on the server, not "a copy of the site
exists on the server" (Clarke, 2026-12-05, Krystal).

## 3. Existing automation first

Clarke, 2026-12-05: "We have a create repo workflow that you can call" and "we have workflows to FTP
files to the cpanel. Use them if you're trying to move files." Before asking him to sign in, paste a
key, create something or do a manual step, look here and in `docs/workflow-catalog.json`.

| Need                                          | Use                                                                                                                                                    | Gate                    |
| --------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------ | ----------------------- |
| A new org repo (FFC-EX or FFC-IN)             | **720** Create one repo — dispatch it yourself; he only taps the gate                                                                                  | `github-prod`           |
| A faithful copy of a live WordPress/Divi site | **702** Deploy Static Clone to FFC-EX Repo (from `main`), then **705** Capture WordPress Site for the page inventory                                   | `github-prod`           |
| Files onto the WHMCS cPanel server            | **227** (WHMCS hooks), **242** (admin API add-on), **244** (Zeffy gateway) — FTPS/lftp                                                                 | `whmcs-prod`            |
| Live DNS / cutover readiness                  | **121** preflight (plumbing only — never proof of parity)                                                                                              | none                    |
| Zone records                                  | **109** export                                                                                                                                         | `cloudflare-prod-read`  |
| Charity email forwarding                      | **127** Cloudflare Email Routing                                                                                                                       | `cloudflare-prod-write` |
| Add a collaborator / team member              | **729** / **754**                                                                                                                                      | see catalog             |
| A secret                                      | Key Vault via the `*-from-kv` actions. Zeffy has no read-only key: the live key is `wr-all-ffc-zeffy-api-key` (the `read-all` copy was a placeholder). | —                       |

A gated run still needs Clarke's own **Review deployments** tap; cloud sessions cannot approve
gates. Give him the direct run link, and batch gates so he taps several at once.

Dispatching a gated workflow from a cloud thread can itself be refused by the auto-mode check (702
on 2026-12-06). Then ask him on a card naming the workflow, inputs and ref; do not retry around the
refusal.

## 4. What a thread must not change on its own

Agent permission settings (`.claude/settings.json`), hook changes that delete lines, workflow
permissions/environments/ secrets/triggers, policy or applicant-facing wording, and the merge rules.
These are Clarke's lanes even when the edit looks like documentation. The authoritative list is
AGENTS.md, Merge categories 6 and 7.

## 5. Project memory hygiene

The project's memory index (`MEMORY.md` in the project memory folder) is loaded into every new
session and is cut off at 16 KB, silently. On 2026-12-06 it had reached 17.9 KB and the tail was
lost for every new thread. Keep the index to one-line pointers grouped by topic, under 12 KB; put
detail and Clarke's full quotes in a topic note (one per subject, each under 4 KB); read a note
fresh and pass its version token when writing, because several threads write at once.

## 6. Where clones and worktrees go on Clarke's PC

Clarke adopted this on 2026-12-06 after `C:\vscode` filled with throwaway clones (`ffc-fix`,
`ffc-smoke-fix`) and 71 leftover worktrees. It applies to every session working on his PC (Remote
Control, desktop app, folder access); a cloud thread's own container is not affected.

- **Main clones live at `C:\vscode\<repo>`, one per repo, and nothing else goes in `C:\vscode`.** If
  the repo is not cloned there yet, clone it there once.
- **A one-off checkout for a fix, a PR or a review is a git worktree, never a fresh clone.** Create
  it under that repo's own `.claude\worktrees\` folder, for example
  `git -C C:\vscode\<repo> worktree add .claude\worktrees\<topic> -b <branch> origin/main`, or let
  Claude Code create it (`claude --worktree`), which uses the same folder. A worktree shares the
  repo's history, so it costs a fraction of a clone.
- **Never use `C:\tmp`, `C:\vscode` itself or any other folder for throwaway clones or worktrees.**
- **Remove the worktree after its PR merges** (or is closed):
  `git -C C:\vscode\<repo> worktree remove .claude\worktrees\<topic>`. Claude Code's own cleanup
  only removes worktrees with no leftover changes, so do not rely on it. Run
  `git -C C:\vscode\<repo> worktree prune` now and then to drop entries whose folder is gone.
- **`.claude/worktrees/` must be git-ignored** in every repo that uses it, so a worktree is never
  committed into its parent. This repo's `.gitignore` carries it.
- Do not delete or move existing folders in `C:\vscode` or `C:\tmp` as part of following this rule.
  Clearing what is already there is Clarke's decision.

## 7. Where to start for common tasks

- Host shutdown or WordPress-to-Pages: the `host-shutdown` skill, then section 0 of
  `wordpress-to-pages-migration`.
- Charity onboarding: the `charity-onboarding` skill.
- Sites list: the `sites-list-refresh` skill.
- Anything with a GitHub write: `AGENTS.md`, "Merging", for the rules, and the `merge-queue` and
  `github-api-reads` skills for the cloud `pulls/{n}/ccr/...` REST routes.
- Anything else: the skill table in `AGENTS.md`. `CLAUDE.md` has the limits of a cloud session.
