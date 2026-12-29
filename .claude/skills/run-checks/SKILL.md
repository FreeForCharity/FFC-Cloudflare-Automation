---
name: run-checks
description: >-
  Test a change to the FFC-Cloudflare-Automation repo end to end: the checks CI runs, a test that
  fails without the change, and one real or dry run whose result you read back. Use before you open
  or update a pull request here, when asked to run, verify, smoke-test or sanity-check the repo or a
  change, when CI is red, and when a local test result disagrees with CI. To run a workflow for a
  charity, see the charity-onboarding skill.
---

# Testing a change end to end

A change is tested when three things are true:

1. **The checks CI runs pass on it** (steps 1 to 3).
2. **A test fails without the change and passes with it** (step 4).
3. **You ran the changed thing once and read the result it left behind**, not only its exit code
   (step 5).

Say in the pull request which of the three you did, and name every check you could not run. Commands
run from the repo root. Steps 1 to 4 need no secrets and change nothing outside your clone.

## 1. Fast checks (under a minute)

`git add` your files first: several guards read only tracked files, so a new file is invisible to
them (L143).

```bash
git diff --check
( cd "$(git rev-parse --show-toplevel)" && npx --yes prettier@3.8.1 --check . --ignore-unknown )
for s in $(grep -oE 'python3 scripts/check-[a-z-]+\.py' .github/workflows/722-ci.yml | awk '{print $2}' | sort -u); do
  python3 "$s" > /tmp/check.txt 2>&1 || { echo "FAILED $s"; tail -3 /tmp/check.txt; }
done
python3 scripts/generate-workflow-catalog.py --check
python3 .claude/hooks/test_hooks.py | tail -1
```

- **The loop reads its list from `722-ci.yml`**, so it follows CI. Three of the guards need
  PowerShell and fail without it. `check-environment-protection.py` and
  `check-ledger-id-collisions.py` need GitHub access and the variables CI sets. Leave those to CI
  and say so.
- **Prettier:** use the pinned version, from the root, with `--ignore-unknown`. Without that flag
  one file it cannot parse stops the whole run (L240). From a subfolder, `.` checks only that
  subfolder and still prints a clean result; passing the root as a path instead ignores
  `.prettierignore` (L566). To fix formatting, use `--write <your files>`. The ledger is exempt;
  never reformat it.
- **After changing a workflow file,** run `actionlint`, update the table in
  `docs/workflow-safety-and-approvals.md`, and regenerate the catalog with
  `python3 scripts/generate-workflow-catalog.py`.

## 2. The logic tests

Find the modules that cover what you changed and run them alone first. Each one is a plain script:

```bash
grep -l '<file you changed>' tests/workflow-logic/test_*.py
python3 tests/workflow-logic/test_<name>.py
```

Then run the whole suite in the background. It took 7 minutes on a Linux session on 2026-12-29 (208
modules) and takes 20 or more on Clarke's PC. CI runs exactly this:

```bash
python3 tests/workflow-logic/run_all.py > suite.txt 2>&1; echo "rc=$?" >> suite.txt
grep -E '^(::error::workflow-logic tests failed:|All [0-9]+ workflow-logic)|^rc=' suite.txt
```

- **Judge it by that last line, never by counting `FAIL`.** A module that dies early prints no
  `FAIL` at all (L194). If the line is missing, the run has not finished (L211).
- **Before you blame your change for a red module, run the same module on `main`** in a separate
  worktree (L61). Never switch branches in the folder where a suite is running (L549).
- **CI decides.** A local red still means something: name the module and quote its message. Without
  PowerShell, the tests that need it are skipped, so a local green does not cover them. On Clarke's
  PC, see the `windows-host` skill (L08).

## 3. PowerShell

CI also parses the scripts, runs PSScriptAnalyzer and Invoke-Formatter, and runs Pester on
`scripts/tests` and `tests`. With `pwsh` installed:

```bash
pwsh -c 'Invoke-ScriptAnalyzer -Path . -Recurse -Severity ParseError,Error,Warning'
pwsh -c 'Invoke-Pester -Path scripts/tests,tests -CI'
```

Keep `ParseError` in that list: without it a script that cannot even load counts as clean.

## 4. Show that the test catches the fault

Put the old fault back in a throwaway copy and watch your new test fail, for the reason you expect
(L47). The recipe, with its traps, is in the `review-evidence` skill under "Mutation testing". A
test that expects a failure must also check the message, because a harness that cannot start exits
non-zero too (L540).

If a harness is broken on your machine, test the module it wraps: `node` can `require` a file under
`scripts/` directly, by absolute path.

## 5. Run the real thing once

| What you changed                | How to run it                                                                                                                    | What to read back                                                |
| ------------------------------- | -------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------- |
| A script that only reads        | Run it against live data. It shows what no fixture can (L83).                                                                    | Its output, compared with one item you check by hand             |
| A read-only workflow, no gate   | Dispatch it from your branch with `ref=<branch>`                                                                                 | The job log or artifact, and the run's `head_sha`                |
| A workflow that writes          | Dispatch it from your branch with `dry_run=true`. If even the dry run stops at a gate, ask Clarke. A live run is always his yes. | The plan it prints, and that it wrote nothing                    |
| A new workflow file             | It cannot be dispatched until it is on `main`. Rely on the logic tests and say so; offer the dry run as the first step after.    |                                                                  |
| Something that publishes a page | Load the published address                                                                                                       | The page or data file itself; "merged" does not mean live (L162) |
| A hook                          | Pipe a sample tool call into it on stdin, one that must be blocked and one that must pass                                        | Both exit codes and the message                                  |
| Agent docs or a skill           | Follow it from the start as a new reader, and run each command in it                                                             | Each command's real output                                       |

How to dispatch from a cloud session, and what happens at a gate, is in the `run-workflows` skill.

## 6. After the push

Wait for CI on the pull request (`722`, and `728` if you touched `.claude/`), and read which step
failed before you read your diff (L159). If your change edits the ledger, compose it with the other
open ledger pull requests, as the ledger's own instructions say.
