#!/usr/bin/env python3
"""PostToolUse hook for Bash: the secret backstop on the path the agent uses (#1292).

WHAT THIS CLOSES
    `post_edit.py` re-scans a file after Edit / Write / MultiEdit. It reads
    `tool_input.file_path`, and a Bash tool call has no such field, so for every
    file a shell command writes that hook exits 0 having scanned nothing. The
    standing operating instruction for these sessions is to prefer Bash for file
    work -- `sed`, heredocs, short scripts -- which makes the UNCOVERED path the
    normal one and the Edit path the exception.

    `guard_bash.py` scans the COMMAND TEXT before execution, so a secret typed
    into a heredoc is already blocked there, and this hook does not claim
    otherwise. Where that coverage stops is content which is not literal in the
    command:

      * a redirect that captures output -- `az keyvault secret show ... > f`,
        `curl ... -o f`, `gh api ... > f`;
      * a script the command invokes, which writes content the command string
        never contains;
      * a generated or templated file whose secret-shaped value is assembled at
        run time.

    In each of those the pre-execution scan sees a clean command and no
    post-write scan runs at all. This hook runs one.

WHAT IT SCANS, AND WHY NOT MORE
    A Bash tool call names no path, so the written set has to be recovered. The
    tractable recovery is `git status --porcelain`: modified + added +
    untracked, in the clone this hook lives in AND in the repository the command
    ran in. Those two differ for a Conductor that `cd`s into a clone, and for a
    multi-repo worker whose five clones sit side by side, so reading only the
    first would miss the sibling a command just wrote to.

    `--untracked-files=all` is NOT optional (review of #1818). git's default
    collapses a wholly untracked directory to one entry -- `?? captured/` --
    and a directory is not a file, so `captured/token.json` was reported by
    nothing, scanned by nothing, and produced no advisory either. Measured
    before the flag: a secret written into a new directory exited 0. Any
    directory-shaped entry that still arrives (a submodule, say) is REPORTED
    rather than quietly dropped, because quietly dropping one is the defect.

    Deleted entries are skipped -- there is nothing left to read, and counting
    them against the caps would spend budget on nothing.

    A file written outside every repository read above is NOT scanned. That is a
    real gap, and the hook names it rather than staying quiet: write targets the
    command states explicitly (`>`, `>>`, `-o`, `--output`) which resolve
    outside those roots are reported once per session per path.

COST
    This runs after every Bash command, so the budget is stated and enforced,
    and whatever the caps exclude is reported rather than dropped:

      * MAX_FILES       files scanned per invocation
      * MAX_FILE_BYTES  bytes read per file
      * MAX_TOTAL_BYTES bytes read per invocation

    The caps alone would not make this cheap. `docs/lessons-ledger.md` is
    ~1.8 MiB and a full `find_secrets` pass over it costs ~480 ms measured on
    this repo -- and it is dirty for most of the life of a typical branch, so a
    cap-only design charges half a second to every command in the session.

    So a per-session cache records, for each path scanned, its (mtime, size),
    and a path is re-scanned only when that pair has changed. The ledger is
    therefore scanned when it is written and not on each of the next fifty
    commands.

    An UNSEEN path is always scanned, whatever its mtime. This is the point of
    caching per path rather than against one session-wide timestamp: `cp -p`,
    or a move within a filesystem, introduces a file whose mtime predates the
    session, and a timestamp watermark skipped it forever. Measured before this
    change: a `cp -p` of a secret-bearing file into the clone exited 0.

    Residual, stated rather than discovered: the cache is keyed on (mtime,
    size), so a rewrite that preserves BOTH -- same length, mtime restored --
    is not re-scanned. Closing that needs a content hash, which is the whole
    read this cache exists to avoid; `guard_bash.py` still sees such a
    command's text, and any NEW path is scanned regardless.

    Consequence worth knowing rather than discovering: a finding is reported
    once per write, exactly as `post_edit.py` reports once per edit -- not once
    per command for the rest of the session.

CONTRACT
    A finding names the file and the pattern on stderr and exits 2, the
    convention `post_edit.py` already uses; this does not invent a second
    severity. Everything else exits 0, advisories on stdout. Like every hook
    here it fails OPEN: any unexpected error exits 0 rather than blocking work,
    because a bug in a backstop must not be able to stop the session.
"""

import json
import os
import re
import stat as stat_mod
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

HOOK_DIR = os.path.dirname(os.path.abspath(__file__))
# .claude/hooks/post_bash.py -> .claude/hooks -> .claude -> repo root
OWN_REPO = os.path.dirname(os.path.dirname(HOOK_DIR))

# Declared so `scripts/verify-conductor-hooks.py` can tell this hook from any
# other Python file that merely EXISTS at the configured path. Presence alone
# was not enough and the gap was not hypothetical: pointing the PostToolUse
# Bash slot at `post_edit.py` passed a presence check and scanned nothing,
# because that hook reads `tool_input.file_path` and a Bash payload has none.
# Measured, rc=0 and `HOOKS: wired` -- an L218-shaped false green inside the
# script written to make L218 false greens impossible (review of #1818).
#
# A marker rather than a filename, so a renamed or wrapped equivalent can opt
# in while a stub that merely borrows the name cannot.
FFC_POST_BASH_CONTRACT = "ffc-post-bash-v1"

# --- Caps. Stated here because the hook runs after every Bash command. -------
MAX_FILES = 64
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_TOTAL_BYTES = 8 * 1024 * 1024
# How many out-of-clone paths one session's state file remembers, so the
# advisory is not repeated and the file cannot grow without bound.
MAX_NOTED_PATHS = 200
# How many (path -> mtime, size) entries the scan cache keeps. Eviction costs a
# re-scan, which is the safe direction.
MAX_SCANNED_PATHS = 2000
# How many entries of each advisory kind to name before summarising.
MAX_LISTED = 5

_RENAME_ARROW = " -> "


def _unquote(path):
    """Undo git's C-style quoting of an unusual path name.

    git quotes a path containing a space, a quote or a non-ASCII byte:
    `?? "a b.txt"`, `?? "caf\\303\\251.md"`. The octal escapes are UTF-8 bytes,
    so the round trip is unicode_escape (which yields one char per byte) and
    then latin-1 -> utf-8. Fails open to the raw inner text: a mangled name
    costs one unreadable file, while raising here would retire the whole scan.
    """
    if len(path) >= 2 and path.startswith('"') and path.endswith('"'):
        inner = path[1:-1]
        try:
            return inner.encode("ascii", "backslashreplace").decode(
                "unicode_escape"
            ).encode("latin-1").decode("utf-8")
        except Exception:
            return inner
    return path


def parse_status(porcelain):
    """Repo-relative paths with content to re-scan, from `git status --porcelain`.

    Pure over the text, so the parse is testable without building a repository
    -- the same reason `post_edit.ledger_citing_rows` is pure over the ledger.

    The format is `XY<space>path`, X the index status and Y the work-tree one.
    Three things a split on whitespace gets wrong:

      * a rename or copy prints `R  old -> new`, and the file to scan is `new`;
      * an unusual path is C-quoted (see `_unquote`);
      * `D` on either side means the file is gone, and `!!` is an ignored entry
        nobody asked about.

    A directory-shaped entry (trailing `/`) is RETAINED and left for the caller
    to report. Dropping it here is what let `?? captured/` pass as nothing at
    all; `changed_paths` asks for `--untracked-files=all` so it should not
    arise, and if it does the honest answer is an advisory, not silence.
    """
    paths = []
    for line in (porcelain or "").splitlines():
        if len(line) < 4 or line[2] != " ":
            continue
        x, y, rest = line[0], line[1], line[3:]
        if x == "D" or y == "D" or (x == "!" and y == "!"):
            continue
        if _RENAME_ARROW in rest and (x in "RC" or y in "RC"):
            rest = rest.split(_RENAME_ARROW, 1)[1]
        rest = _unquote(rest.strip())
        if rest and rest not in paths:
            paths.append(rest)
    return paths


def _git(args, cwd):
    """Run git with an explicit codec (#962) and a bounded wait."""
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
    )


def toplevel(cwd):
    """The work-tree root containing `cwd`, or None."""
    if not cwd or not os.path.isdir(cwd):
        return None
    try:
        proc = _git(["rev-parse", "--show-toplevel"], cwd)
    except Exception:
        return None
    if proc.returncode != 0:
        return None
    out = (proc.stdout or "").strip()
    return os.path.abspath(out) if out else None


def scan_roots(cwd, own_repo=None):
    """The repositories to scan: this clone, plus the one the command ran in."""
    roots = []
    for candidate in (own_repo if own_repo is not None else OWN_REPO, toplevel(cwd)):
        if not candidate:
            continue
        norm = os.path.abspath(candidate)
        if norm not in roots:
            roots.append(norm)
    return roots


def changed_paths(root):
    """Repo-relative changed paths in `root`. Fails open to an empty list.

    `--untracked-files=all` lists each untracked FILE. Without it git collapses
    a wholly untracked directory into a single `?? dir/` entry, which is not a
    file and so was scanned by nothing and reported by nothing.
    """
    try:
        proc = _git(["status", "--porcelain", "--untracked-files=all"], root)
    except Exception:
        return []
    if proc.returncode != 0:
        return []
    return parse_status(proc.stdout)


# --- Per-session scan cache -------------------------------------------------


def state_file(session_id, tmpdir=None):
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", str(session_id or "nosession"))[:80]
    return os.path.join(tmpdir or tempfile.gettempdir(), "ffc-post-bash-" + safe + ".json")


def load_state(path):
    """(scanned, noted). Any problem reads as "no state".

    `scanned` maps an absolute path to its [mtime, size] as of the scan that
    cleared it. Fails toward MORE scanning on purpose: the opposite default
    would let an unreadable or truncated temp file silently retire the
    backstop, which is the failure shape this whole issue is about.
    """
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            return {}, []
        raw = data.get("scanned")
        scanned = {}
        if isinstance(raw, dict):
            for key, val in raw.items():
                if (isinstance(key, str) and isinstance(val, list) and len(val) == 2):
                    try:
                        scanned[key] = (float(val[0]), int(val[1]))
                    except Exception:
                        continue
        noted = [p for p in (data.get("noted") or []) if isinstance(p, str)]
        return scanned, noted
    except Exception:
        return {}, []


def save_state(path, scanned, noted, keep=()):
    """Persist the cache. Entries for paths in `keep` are never evicted.

    `keep` is the set of paths this command saw. Evicting by age alone dropped
    the entries git lists FIRST, so with more dirty files than the cap holds
    every command re-scanned the same head of the list and never reached the
    tail -- a secret in the 2001st file was never scanned (review of #1830).
    """
    try:
        keep = set(keep)
        kept = [(k, v) for k, v in scanned.items() if k in keep]
        rest = [(k, v) for k, v in scanned.items() if k not in keep]
        room = max(0, MAX_SCANNED_PATHS - len(kept))
        trimmed = (rest[-room:] if room else []) + kept
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(
                {
                    "scanned": {k: [v[0], v[1]] for k, v in trimmed},
                    "noted": noted[-MAX_NOTED_PATHS:],
                },
                fh,
            )
    except Exception:
        pass


def stamp(abs_path, stat=os.stat):
    """(mtime, size) for `abs_path`, or None when it cannot be read."""
    try:
        st = stat(abs_path)
        return (st.st_mtime, st.st_size)
    except Exception:
        return None


def needs_scan(abs_path, scanned, stat=os.stat):
    """Whether `abs_path` must be read again.

    An unseen path ALWAYS scans, whatever its mtime: `cp -p` and a move within
    a filesystem both introduce a file older than the session, and a
    session-wide timestamp watermark skipped those forever. A seen path scans
    when its (mtime, size) differs from the pair recorded when it was cleared.
    An unreadable stat scans -- a path that cannot be measured is the one to
    look at, not the one to assume is unchanged.
    """
    now = stamp(abs_path, stat)
    if now is None:
        return True
    previous = scanned.get(abs_path)
    return previous is None or previous != now


# --- Scanning ---------------------------------------------------------------

SKIP_BINARY = "binary"
READ_PARTIAL = "truncated"
SKIP_SPECIAL = "special"
READ_FAILED = "unreadable"


def scan_file(abs_path, max_bytes=MAX_FILE_BYTES):
    """(findings, bytes_read, note) for one file. Never raises.

    Read in BINARY and decode here rather than opening in text mode: a file a
    shell command produced can hold any bytes, and the point is to look at what
    landed on disk rather than at what a codec was willing to return. A file
    with NUL bytes in its head is treated as binary and skipped -- the repo
    tracks ~6 MiB of webfonts and minified bundles, and spending the byte budget
    on them would starve the text file that actually changed.

    Only a REGULAR file is opened. A path git reports can be a FIFO, a socket,
    a device, or a symlink to one, and `open()` on a FIFO with no writer blocks
    forever -- after every Bash command, until the hook runner times out
    (review of #1818: `mkfifo pipe` in the clone hung the hook). Such a path
    returns SKIP_SPECIAL and is reported, never read. `os.stat` follows a
    symlink, so a link to `/dev/zero` is judged by its target.
    """
    try:
        if not stat_mod.S_ISREG(os.stat(abs_path).st_mode):
            return [], 0, SKIP_SPECIAL
    except FileNotFoundError:
        return [], 0, None  # gone since `git status` ran: nothing to read
    except Exception:
        return [], 0, READ_FAILED
    try:
        with open(abs_path, "rb") as fh:
            chunk = fh.read(max_bytes + 1)
    except Exception:
        # Reported and NOT cached, so it is tried again on the next command
        # (review of #1830: a file unreadable once was cleared for good).
        return [], 0, READ_FAILED
    note = READ_PARTIAL if len(chunk) > max_bytes else None
    chunk = chunk[:max_bytes]
    # A UTF-16 file (Windows PowerShell's `>` default) is full of NULs and
    # would read as binary; decode it by its BOM instead (review of #1830).
    if chunk[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = chunk.decode("utf-16", "replace")
        return common.find_secrets(text), len(chunk), note
    if b"\0" in chunk[:8192]:
        return [], len(chunk), SKIP_BINARY
    return common.find_secrets(chunk.decode("utf-8", "replace")), len(chunk), note


# --- Writes this hook cannot see --------------------------------------------

# Write targets a command states explicitly: `>` / `>>` redirects, `-o` (also
# bundled, as in `curl -sLo`), wget's `-O` (also `-qO`) / `--output-document`, `--output`,
# and `tee`. A named target that EXISTS is scanned directly, wherever it is and
# whether or not git lists it, so an over-eager parse costs only a read of a
# file that is there anyway -- `grep -o foo` names `foo`, which is scanned if
# it exists and ignored if not. Nothing is reported for a target that does not
# exist, which is what made the old out-of-repo advisory cry wolf
# (`print(1 > 0)` named a file `0`). Writes by an invoked script, or after a
# `cd` inside the command, are still not recovered.
_WRITE_TARGET = re.compile(
    r"""(?:
          \d?>>?
        | (?<![\w-])-[A-Za-z]*o\s
        | (?<![\w-])-[A-Za-z]*O\s
        | (?<![\w-])--output(?:-document)?[\s=]
        | (?<![\w-])tee(?:\s+-[a-z]+)*\s
    )
    \s*
    (?P<t> "[^"]+" | '[^']+' | [^\s;&|<>()]+ )
    """,
    re.VERBOSE,
)


def within(path, root):
    p = os.path.abspath(path).replace("\\", "/")
    r = os.path.abspath(root).replace("\\", "/").rstrip("/")
    return p == r or p.startswith(r + "/")


def stated_targets(command, cwd, roots):
    """Absolute paths of the write targets a command states explicitly."""
    base = cwd if cwd and os.path.isdir(cwd) else (roots[0] if roots else os.getcwd())
    out = []
    for match in _WRITE_TARGET.finditer(command or ""):
        raw = match.group("t").strip().strip("\"'")
        if not raw or raw.startswith("&"):
            continue
        # A value the shell will expand or glob cannot be resolved from the
        # text, and guessing produces a confident wrong path.
        if any(ch in raw for ch in ("$", "`", "*", "?")):
            continue
        if raw.startswith("/dev/") or raw.startswith("/proc/"):
            continue
        abs_t = os.path.abspath(os.path.join(base, os.path.expanduser(raw)))
        if abs_t not in out:
            out.append(abs_t)
    return out


def uncovered_targets(command, cwd, roots):
    """Stated write targets that land outside every scanned root."""
    return [
        t for t in stated_targets(command, cwd, roots)
        if not any(within(t, root) for root in roots)
    ]


def named_targets(command, cwd, roots, listed):
    """Stated write targets that exist and `git status` did not list.

    `git status --porcelain` omits git-ignored files, so `... > .env` or
    `... -o build/token.json` landed inside the clone and was scanned by
    nothing (review of #1818). A target the command names is scanned directly
    whether or not git would show it -- and so is one OUTSIDE every scanned
    repository, such as a sibling clone or `~/x` (second review of #1830: a
    named sibling target used to be reported as NOT COVERED and never read).
    Files an invoked script writes are still not seen; only a stated target is
    recoverable.
    """
    return [
        t for t in stated_targets(command, cwd, roots)
        if t not in listed and os.path.lexists(t)
    ]


def advisories(capped, partial, uncovered, unscannable=(), unreadable=(), binary=()):
    """The lines naming everything the scan did not fully cover."""
    notes = []
    for path in list(unreadable)[:MAX_LISTED]:
        notes.append(f"NOT SCANNED (could not be read; will retry): {path}")
    if len(list(unreadable)) > MAX_LISTED:
        notes.append(f"NOT SCANNED: {len(list(unreadable)) - MAX_LISTED} further unreadable file(s)")
    for path in list(binary)[:MAX_LISTED]:
        notes.append(f"NOT SCANNED (binary -- NUL bytes in its first 8 KiB): {path}")
    if len(list(binary)) > MAX_LISTED:
        notes.append(f"NOT SCANNED: {len(list(binary)) - MAX_LISTED} further binary file(s)")
    for path in capped[:MAX_LISTED]:
        notes.append(
            f"NOT SCANNED (cap: {MAX_FILES} files / "
            f"{MAX_TOTAL_BYTES // (1024 * 1024)} MiB per command): {path}"
        )
    if len(capped) > MAX_LISTED:
        notes.append(f"NOT SCANNED: {len(capped) - MAX_LISTED} further changed file(s)")
    for path in partial[:MAX_LISTED]:
        notes.append(
            f"SCANNED ONLY THE FIRST {MAX_FILE_BYTES // (1024 * 1024)} MiB of: {path}"
        )
    if len(partial) > MAX_LISTED:
        notes.append(f"SCANNED ONLY IN PART: {len(partial) - MAX_LISTED} further file(s)")
    for path in list(unscannable)[:MAX_LISTED]:
        notes.append(
            "NOT SCANNED (not a regular file -- directory, submodule, FIFO "
            f"or device): {path}"
        )
    if len(list(unscannable)) > MAX_LISTED:
        notes.append(
            f"NOT SCANNED: {len(list(unscannable)) - MAX_LISTED} further non-file entr(ies)"
        )
    for path in uncovered[:MAX_LISTED]:
        notes.append(
            f"NOT COVERED (outside every repository this hook scans): {path}"
        )
    if len(uncovered) > MAX_LISTED:
        notes.append(f"NOT COVERED: {len(uncovered) - MAX_LISTED} further target(s)")
    return notes


def main():
    raw = sys.stdin.read()
    try:
        data = json.loads(raw) if raw.strip() else {}
    except Exception:
        sys.exit(0)

    # Wired with the `Bash` matcher, so this is belt-and-braces: a settings file
    # that widened the matcher should not have this hook scanning after an Edit,
    # which `post_edit.py` already covers precisely.
    tool = data.get("tool_name") or ""
    if tool and tool != "Bash":
        sys.exit(0)

    cwd = data.get("cwd") or ""
    command = (data.get("tool_input") or {}).get("command") or ""
    roots = scan_roots(cwd)
    if not roots:
        sys.exit(0)

    state = state_file(data.get("session_id"))
    scanned, noted = load_state(state)

    findings = []
    capped = []
    partial = []
    unscannable = []
    files_scanned = 0
    bytes_read = 0

    candidates = []
    for root in roots:
        for rel in changed_paths(root):
            candidates.append((rel, os.path.abspath(os.path.join(root, rel))))
    listed = {abs_path for _, abs_path in candidates}
    for target in named_targets(command, cwd, roots, listed):
        candidates.append((os.path.basename(target), target))

    unreadable = []
    binary = []
    once = []
    for rel, abs_path in candidates:
        display = abs_path.replace("\\", "/")
        if rel.endswith("/") or os.path.isdir(abs_path):
            # Named once per session, not on every command (review of #1830:
            # an untracked symlink to a directory repeated forever).
            if display not in noted:
                unscannable.append(display)
                once.append(display)
            continue
        if not needs_scan(abs_path, scanned):
            continue
        if files_scanned >= MAX_FILES or bytes_read >= MAX_TOTAL_BYTES:
            capped.append(display)
            continue
        hits, read, note = scan_file(abs_path)
        if note == SKIP_SPECIAL:
            if display not in noted:
                unscannable.append(display)
                once.append(display)
            continue
        if note == READ_FAILED:
            unreadable.append(display)
            continue
        files_scanned += 1
        if note == SKIP_BINARY:
            binary.append(display)
        bytes_read += read
        if note == READ_PARTIAL:
            partial.append(display)
        if hits:
            findings.append((display, hits))
        # Record the stamp AFTER reading, so a file still being written
        # when this ran is re-scanned next time rather than cleared on a
        # half-written copy.
        now = stamp(abs_path)
        if now is not None:
            scanned.pop(abs_path, None)
            scanned[abs_path] = now

    # Every named target that exists was scanned above, so nothing is left to
    # report as uncovered; `uncovered_targets` stays as the scope helper.
    uncovered = []
    save_state(state, scanned, noted + once,
               keep={abs_path for _, abs_path in candidates})

    notes = advisories(capped, partial, uncovered, unscannable, unreadable, binary)

    if findings:
        lines = [
            "SECURITY: a file changed by this command appears to contain a secret. "
            "Remove it now and rotate the credential if it was real. "
            "See .github/agents/AI_AGENT_INSTRUCTIONS.md."
        ]
        for path, hits in findings[:MAX_LISTED * 2]:
            lines.append(f"  {path}: {', '.join(hits)}")
        if len(findings) > MAX_LISTED * 2:
            lines.append(f"  ... and {len(findings) - MAX_LISTED * 2} further file(s)")
        # The scope limits belong IN the finding: an agent told about one file
        # must not read that as "and nothing else was written".
        lines.extend("  " + note for note in notes)
        sys.stderr.write("\n".join(lines) + "\n")
        sys.exit(2)

    for note in notes:
        print(f"[security] {note}")
    sys.exit(0)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        sys.exit(0)
