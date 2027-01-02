"""Shared helpers: extract embedded step scripts from workflow YAML, and the
shell-shape rules that more than one module checks them against.

Tests run against the *actual* script text inside the workflow files, so
they can never drift from what ships — editing a workflow's embedded
logic without updating the tests fails CI, not production.
"""

from __future__ import annotations

import atexit
import os
import pathlib
import re
import shutil
import tempfile

import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
WORKFLOWS = REPO_ROOT / ".github" / "workflows"


# --- child process environments ---------------------------------------------
#
# A child environment is INHERITED and then layered on, never built from
# nothing. Handed a dict containing only the variables a test cares about,
# node aborts during startup on Windows — it cannot initialize without the
# platform's own variables (SYSTEMROOT above all) and dies before any test
# logic runs, so the module reports `harness crashed:` rather than a result
# (#943). 26 modules were unrunnable on a Windows host for this reason while
# staying green on Linux and in CI, which is why nothing reported it.
#
# The cause is the *minimal dict*, not the POSIX-looking `/usr/bin:/bin` that
# used to be written into it: #943 measured both, and rewriting PATH alone
# changed nothing while inheriting fixed every crash.
#
# PATH is assembled with os.pathsep and keeps the inherited PATH as its tail,
# so a harness directory still shadows the real `gh`/`curl`/`sleep` while the
# platform's own directories stay reachable. The hardcoded `/usr/bin:/bin`
# tails are dropped rather than translated: on POSIX they are already in the
# inherited PATH, and on Windows they were never anything but noise.
# --- RUNNER_TEMP: one scratch directory per test PROCESS (#1247) -------------
#
# Seven workflows wrote to fixed `/tmp/<name>` paths in their `run:` bodies, and
# the harness executes those bodies verbatim. On a GitHub-hosted runner that is
# invisible — one job per VM, so the paths cannot collide. Locally two copies of
# the same module clobber each other's state, and the failure never names
# concurrency: `/tmp/entries.json` is rewritten between a write and a read
# (`KeyError`) or read mid-truncation (`JSONDecodeError`).
#
# That matters beyond a flaky test because the L191 treatment/control comparison
# in AGENTS.md runs the composed suite and the control suite AT THE SAME TIME.
# The contamination is nondeterministic about which side it lands on, so it
# manufactures a difference where none exists — and that difference reads as a
# regression introduced by the PR under review. Measured on 2026-09-07 composing
# #1238 + #1245 + #1246: `test_738` failed on the composed side alone, three
# clean PRs looked like one broken audit, and a serial re-run showed identical
# failure sets on both sides.
#
# The bodies now write under `"${RUNNER_TEMP:-/tmp}"`, so isolation is this
# variable. It is set per process rather than per test: a step body writes a
# file that the assertions read AFTER the step returns (120's dispatch TSV,
# 738's entries.json), so a directory torn down with each invocation would take
# the evidence with it.
#
# It is set UNCONDITIONALLY, not with setdefault. A real runner exports
# RUNNER_TEMP job-wide, so inheriting it would put every module in one job back
# in a shared directory — the exact state this removes.
_RUNNER_TEMP: str | None = None


def forward_slashes(path: str) -> str:
    """`C:\\Users\\x\\Temp\\y` -> `C:/Users/x/Temp/y`; unchanged on POSIX.

    Split out so the rule is testable from any host. On Linux `mkdtemp` never
    returns a backslash, so a test that only inspects the live value asserts
    nothing here and would go green against no normalization at all -- which is
    exactly how a Windows-only defect stays invisible to a Linux CI (#943).
    """
    return path.replace("\\", "/")


def runner_temp() -> str:
    """This process's RUNNER_TEMP, created on first use and removed at exit.

    Test modules that need to read a file a step body wrote should build the
    path from this rather than hardcoding `/tmp/<name>`, which reintroduces the
    collision on the test side even once the workflow is fixed.
    """
    global _RUNNER_TEMP
    if _RUNNER_TEMP is None:
        created = tempfile.mkdtemp(prefix="wf-logic-runner-temp-")
        # Remove the real directory by its NATIVE path; hand out the
        # forward-slash spelling. On Windows `mkdtemp` returns
        # `C:\Users\...\Temp\wf-logic-runner-temp-x`, and this value is
        # exported as RUNNER_TEMP into `bash` step bodies that use it as
        # `"$tmpd/smoke-body"`. MSYS bash eats a backslash as an escape, so
        # `C:\Users\...` arrives as `C:Users...` and the redirect writes
        # somewhere nobody looks -- the same mangling CLAUDE.md records for a
        # Windows-style path handed to git-bash. `C:/Users/...` is the spelling
        # both native Python and MSYS bash read the same way, and it is what
        # this repo already prescribes for any path crossing that boundary.
        # No-op on POSIX, where `mkdtemp` never returns a backslash.
        atexit.register(shutil.rmtree, created, ignore_errors=True)
        _RUNNER_TEMP = forward_slashes(created)
    return _RUNNER_TEMP


def child_env(*prepend_path: str | pathlib.Path, **overrides: str) -> dict[str, str]:
    """The parent environment, with `prepend_path` entries put in front of PATH
    and `overrides` applied on top.

    Callers that need a child NOT to see something (the harness shims, the
    developer's git config) must override the relevant variable explicitly —
    inheriting means an omission is no longer a guarantee. HARNESS_DIR is a
    test-local directory that is never on a real PATH, so simply not
    prepending it keeps it unreachable.
    """
    env = dict(os.environ)
    if prepend_path:
        parts = [str(p) for p in prepend_path]
        # Append the inherited PATH only when it is non-empty. Joining an empty
        # tail would leave a trailing separator, and an EMPTY PATH ENTRY means
        # "the current directory" on both POSIX and Windows — which would let a
        # binary sitting in the child's cwd shadow a real tool. These tests run
        # with cwd set to the repo root or a temp fixture dir, so that is not a
        # theoretical concern.
        inherited = env.get("PATH", "")
        if inherited:
            parts.append(inherited)
        env["PATH"] = os.pathsep.join(parts)
    # Before `overrides`, so a caller that wants its own scratch directory can
    # still say so explicitly.
    env["RUNNER_TEMP"] = runner_temp()
    env.update(overrides)
    return env


# --- ledger L27: hashing a shell value is not hashing the file --------------
#
# `out=$(cmd)` strips every trailing newline, so a digest taken from the value is
# the content minus its final byte(s). 738 published a canonical hash nobody could
# reproduce with `sha256sum`, and its byte-identity audit reported a
# trailing-newline-only difference as MATCHING (#893).
#
# It lives HERE, not in a test module, because two modules check it — the
# tree-wide scan in `test_lessons_ledger.py` and the step-local guard in
# `test_738_fleet_smoke_drift.py`. They started as two regexes for one rule, and
# they promptly drifted: round 2 of #895 anchored the ledger copy and left 738's
# flagging `cat "$file" | sha256sum`, a false positive on correct code that was
# found only by a later review round. One rule, one implementation.
#
# Anchored on the EMITTING command, which is what separates the defect from code
# that looks like it. `cat "$file" | sha256sum` and `(cd d && cat f) | sha256sum`
# stream the file's real bytes and strip nothing; `printf '%s' "$out" | sha256sum`
# hashes a string that has already lost its trailing newlines. Only echo/printf
# turn a shell value into the bytes being hashed.
_HASH_CMDS = r"(?:sha256sum|sha1sum|md5sum|shasum|cksum)"

# Command substitutions are MASKED before matching: both halves of the pattern
# need "up to the pipe that feeds the hash" (`[^|]*`), and a substitution may hold
# pipes of its own — `echo "$(cat f | tr -d ' ')" | sha256sum` is the defect with
# an internal pipe. On a raw line `[^|]*` stops at that inner pipe and the whole
# spelling goes unseen.
#
# `(?!\()` excludes `$((…))`, which is ARITHMETIC expansion: it yields a number
# with no trailing newlines to strip, so masking it would flag
# `echo "$((n + 1))" | sha256sum` as a defect it is not. That is also exactly how
# bash disambiguates the two — a command substitution wrapping a subshell has to
# be written `$( (…) )`.
_SUBST_SPAN = re.compile(r"\$\((?!\()(?:[^()]|\([^()]*\))*\)")
_SUBST_MARK = "\x00SUBST\x00"  # cannot occur in a workflow line
_MARK_RE = re.escape(_SUBST_MARK)

# What "a shell value" is, defined ONCE and shared by both forms below. Spelling
# it separately in each was how the arithmetic carve-out ended up applying to the
# pipe form and not the here-string form — `echo "$((n + 1))" | sha256sum` passed
# while `sha256sum <<<"$((n + 1))"` was flagged, from one rule with two spellings
# of its central term (#895 round 6, reported openly and in the low-confidence
# block). Requiring a variable NAME (or the substitution marker) rather than a
# bare `$` is what excludes `$((…))` here, matching what masking does for the
# pipe form.
_VALUE = r"(?:\$\{?\w+\}?|" + _MARK_RE + r")"

# One pattern, not two: a variable and a masked substitution are the same defect
# in the same position.
_HASHED_EMIT = re.compile(r"(?:echo|printf)\b[^|]*" + _VALUE + r"\"?\s*\|\s*" + _HASH_CMDS)
# `sha256sum <<<"$out"` is the same defect wearing a here-string: the stripped
# value gets exactly one newline appended, which is right only by coincidence.
# The marker is in _VALUE, so masking cannot hide `sha256sum <<<"$(cmd)"`.
_HASHED_HERESTRING = re.compile(
    _HASH_CMDS + r"\s*(?:-\S+\s+)*<<<\s*\"?" + _VALUE
)
HASH_PATTERNS = (_HASHED_EMIT, _HASHED_HERESTRING)


def hashes_a_shell_value(line: str) -> re.Pattern | None:
    """The pattern flagging this line as ledger-L27 defective, or None.

    Substitutions are masked first, so pipes inside `$( )` cannot hide the pipe
    that feeds the hash.
    """
    masked = _SUBST_SPAN.sub(_SUBST_MARK, line)
    return next((p for p in HASH_PATTERNS if p.search(masked)), None)


def load_workflow(filename: str) -> dict:
    # encoding="utf-8" is required, not cosmetic. Workflow files contain ✓/❌/⚠️ and
    # em-dashes; without it Python on Windows decodes as cp1252 and raises
    # UnicodeDecodeError, which crashes the whole module before any test runs. The
    # crash prints a traceback rather than FAIL lines, so a harness that greps for
    # "FAIL" reports zero failures — a crashed suite looks exactly like a passing one.
    return yaml.safe_load((WORKFLOWS / filename).read_text(encoding="utf-8"))


def find_step(workflow: dict, job_id: str, name_substring: str) -> dict:
    jobs = workflow.get("jobs", {})
    if job_id not in jobs:
        raise KeyError(f"job '{job_id}' not found (have: {list(jobs)})")
    for step in jobs[job_id].get("steps", []):
        if name_substring.lower() in str(step.get("name", "")).lower():
            return step
    raise KeyError(f"no step matching '{name_substring}' in job '{job_id}'")


def step_run(workflow_file: str, job_id: str, name_substring: str) -> str:
    """The shell script body of a run: step."""
    step = find_step(load_workflow(workflow_file), job_id, name_substring)
    return step["run"]


def step_github_script(workflow_file: str, job_id: str, name_substring: str) -> str:
    """The JS body of an actions/github-script step."""
    step = find_step(load_workflow(workflow_file), job_id, name_substring)
    uses = step.get("uses", "")
    if "github-script" not in uses:
        raise ValueError(f"step is not a github-script step (uses: {uses})")
    return step["with"]["script"]


# --- locating the CALL SITE inside a pwsh step body (#1306, ledger L294) -----
#
# Every #1080 lane asserts its wiring as `f"$env:{var}" in body`, and the
# message it fails with says "maps {var} but never reads $env:{var} — the env:
# block is decoration and the value reaches nothing". The message states the
# property; the assertion does not check it. The #1080 remedy has two parts —
# a guard that fills or refuses the variable, and a call site that passes it to
# the callee — and THE GUARD IS A READ. So a body that reads the variable in
# its guard and then hard-codes a literal at the call site satisfies the
# assertion while the dispatcher's value reaches nothing, which is precisely
# the failure the message is worded to catch. Found by mutation review on #1305
# (lane 23), where replacing `-GithubPagesProductPid $env:IN_GITHUB_PAGES_PID`
# with `'40'` left the wiring test green.
#
# A module cannot fix that with a narrower substring search over the body — the
# guard's text is in the body too. It has to assert against the STATEMENT that
# performs the call, which is what this returns.

_PWSH_COMMENT = re.compile(r"^\s*#")


def _pwsh_quoted_at(line: str, index: int) -> bool:
    """Is `index` inside a quoted span of this pwsh line?

    Needed because every fail-closed guard names its own callee in prose —
    `'::error::… Refusing to call whmcs-domain-lock.ps1 with an empty -Domain.'`
    — so a plain substring search finds the error message as well as the call
    and cannot tell them apart. That is the same root as #1019, where a control
    asserting `"IsNullOrWhiteSpace" not in body` failed on the prose describing
    the guard it was looking for.
    """
    single = double = False
    for char in line[:index]:
        if char == "'" and not double:
            single = not single
        elif char == '"' and not single:
            double = not double
    return single or double


def pwsh_invocation(body: str, callee: str) -> str:
    """The one logical pwsh statement in `body` that invokes `callee`.

    Backtick continuations are joined, because a call a reader sees as one
    statement is several lines in the file (115 spells six parameters that way,
    306 four), and a line-at-a-time locator would find only the fragment
    carrying the script name — which is never the fragment carrying the
    arguments.

    Raises if the callee is not invoked exactly once. That is deliberate rather
    than defensive: a body that grows a second call site is a body where "the
    invocation" no longer identifies anything, and silently asserting against
    whichever one came first would weaken the check in exactly the direction
    #1306 is about.
    """
    lines = body.splitlines()
    starts = [
        i
        for i, line in enumerate(lines)
        if not _PWSH_COMMENT.match(line)
        and callee in line
        and not _pwsh_quoted_at(line, line.index(callee))
    ]
    if len(starts) != 1:
        raise AssertionError(
            f"expected exactly one unquoted invocation of {callee!r}; found "
            f"{len(starts)}: {[lines[i].strip() for i in starts]!r}"
        )
    index = starts[0]
    statement = [lines[index]]
    while statement[-1].rstrip().endswith("`"):
        index += 1
        if index >= len(lines):
            raise AssertionError(
                f"the invocation of {callee!r} ends with a continuation "
                f"backtick but the body ends: {statement!r}"
            )
        statement.append(lines[index])
    return " ".join(part.strip().rstrip("`").strip() for part in statement)


# --- encrypted uploads (#1919 follow-up) ---------------------------------------
#
# Client-data artifacts are encrypted before upload because the repository is
# public. The free-text path inputs that used to reach `actions/upload-artifact`
# `path:` directly now reach the `encrypt-artifact` action's `paths:` input,
# which takes the same newline-delimited glob grammar; the upload itself only
# sees the single `.ffcenc` file. Guards that check "the raw input still reaches
# an artifact path" must follow the value to where it actually lands.

ENCRYPT_ACTION = "./.github/actions/encrypt-artifact"


def encrypt_step_for(steps: list, upload_step: dict) -> dict | None:
    """The encrypt-artifact step whose `output` is this upload's `path:`, if any."""
    path = str((upload_step.get("with") or {}).get("path", "")).strip()
    if not path.endswith(".ffcenc"):
        return None
    for step in steps:
        if not isinstance(step, dict) or step.get("uses") != ENCRYPT_ACTION:
            continue
        if str((step.get("with") or {}).get("output", "")).strip() == path:
            return step
    return None


def upload_source_paths(steps: list, upload_step: dict) -> str:
    """The glob list an upload really ships: the encrypt step's `paths:` when the
    upload is an encrypted bundle, otherwise the upload's own `path:`."""
    enc = encrypt_step_for(steps, upload_step)
    if enc is not None:
        return str((enc.get("with") or {}).get("paths", ""))
    return str((upload_step.get("with") or {}).get("path", ""))
