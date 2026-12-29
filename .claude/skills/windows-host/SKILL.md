---
name: windows-host
description: >-
  Traps on Clarke's Windows PC, where the shell is git-bash and Python, Node and gh are native
  Windows programs. Use before running commands from this repo on Windows (a Remote Control or
  desktop session, a path like C:\ or /c/), and when you see UnicodeEncodeError or 'charmap',
  FileNotFoundError on a file you just wrote, "origin\main;.github", "invalid API endpoint",
  WinError, CRLF or line-ending trouble, a halved backslash, or a grep that finds nothing. Not
  needed on Linux or in a cloud session.
---

# Working on the Windows host

CI runs on Linux, so none of these can turn CI red. Most of them give a confident wrong answer
instead of an error. Where clones and worktrees go on this PC:
`docs/runbooks/working-from-a-project-thread.md`, section 6.

## Paths

- **Use `C:/…` for anything Python, node or another native program opens.** `/c/Users/…` and `/tmp`
  are git-bash's own names. `cat /c/…` works and `open('/c/…')` raises `FileNotFoundError` on the
  same file (L333). `/tmp` is a different folder for each side, so never pass a `/tmp` path from
  bash to Python; use an absolute `C:/…` path in the session's scratch folder (L227).
- **Prefix `MSYS_NO_PATHCONV=1` when a `rev:path` argument starts with a dot:**
  `MSYS_NO_PATHCONV=1 git show origin/main:.github/workflows/722-ci.yml`. Without it git receives
  `origin\main;.github\workflows\…`. `origin/main:docs/foo.md` needs no prefix: only the leading dot
  triggers it (L59).
- **The prefix switches off every conversion on that command line**, the `/c/` to `C:/` one
  included. With it set, write every path as `C:/…`, the one after `git -C` too (L548).
- **A `--jq` filter containing `//` is rewritten as a path**, and jq then reports a type error. Use
  `\(.field)` interpolation, or the prefix above (L51).
- **No leading slash on a `gh api` endpoint.** `gh api /markdown` becomes
  `C:/Program Files/Git/markdown`. Write `gh api markdown`. `guard_bash.py` rule 8 blocks it (L561).

## Text encoding

- **Read and write with `encoding="utf-8"`, and set `PYTHONIOENCODING=utf-8` for anything that
  prints.** The default codepage is cp1252. A decode error means "reopen the file as UTF-8"; an
  encode error means "the file was fine, your output is cp1252". For `subprocess`, pass
  `encoding="utf-8"` with `text=True`; CI checks committed files for that (L41).
- **A `?` in the console does not prove a damaged file.** Decode it with `errors='strict'` and look
  for `'\ufffd'` before you "fix" anything (L570).

## Line endings

- **Count carriage returns with `tr -cd '\r' < file | wc -c`, or in Python with `'rb'`.** Every
  other probe is a constant here: `grep -c $'\r'` prints 0 for every file, the same call inside
  `$(…)` prints the total line count for every file (L185, L175), and Python's text mode strips the
  `\r` before you count (L84).
- **`write_text()` turns each `\n` into `\r\n`** (L448). Pass `newline=""` to restore a file as it
  was, or `newline="\n"` to force LF.

## Commands that mislead

- **`grep -P` matches nothing and exits non-zero**, so `if grep -qP …` takes the else branch. Use
  `grep -E`. `guard_bash.py` rule 7 blocks it (L561).
- **Do not build a script or a file through a command string.** The Bash tool here halves every
  doubled backslash before the shell sees it, even inside single quotes and quoted heredocs. Write
  the file with the editing tool, then run it by path (L88, L135).
- **A bare `bash` started from Python may be the WSL shim or the MSYS binary**, and both strip the
  separators out of `C:\…` arguments and exit 127. Call `C:\Program Files\Git\bin\bash.exe`, and
  never pass a scrubbed `env=`: Windows programs need `SYSTEMROOT` (L35, L540).

## The workflow-logic suite here

It needs 20 minutes or more, so run it in the background. Many modules fail on Windows for host
reasons: `WinError 32` or `5` while deleting a temp folder, `WinError 2` for a missing POSIX tool,
`WinError 1314` because this account cannot create symlinks, or a stub file that was never written.
`run_all.py` sorts these into an environmental group. How to read the result, and why you compare
with `main` first, is in the `run-checks` skill (L08, L61).

`test_729_add_collaborator.py` leaves a zero-byte file named `U+F022 U+F022` in the repo root
(#1023). Delete it; never commit it (L265).

When a pull request from a Linux session leaves a Windows-only criterion open, this is the only
machine that can measure it. Run that criterion here and post the numbers on the pull request.
