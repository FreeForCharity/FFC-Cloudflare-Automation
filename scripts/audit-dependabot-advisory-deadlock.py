#!/usr/bin/env python3
"""Detect the Dependabot advisory DEADLOCK: PRs that can only go green together.

THE FAILURE THIS EXISTS FOR (#1100)
    `Security Audit` on `FFC-IN-freeforcharity.org` failed 8 consecutive runs
    over 4 days (2026-08-04 -> 2026-08-07) while the fix for every advisory it
    reported was already open the whole time, as two Dependabot PRs:

        #522  bumps brace-expansion   its own audit still reports  fast-uri
        #523  bumps fast-uri          its own audit still reports  brace-expansion

    The gate is `npm audit --omit=dev --audit-level=high`, which evaluates the
    WHOLE dependency tree rather than the PR's diff. So each PR is held red by
    the advisory the other one fixes, and **neither can ever go green alone**.
    Waiting does not help; the reviewer heuristic that normally protects us --
    do not merge a PR with a failing required check -- is precisely what makes
    the state permanent. The remedy is one combined PR carrying the union.

    This is a deadlock, not a backlog, and the difference is the whole point of
    this script: a backlog clears itself when somebody gets to it, and a
    deadlock does not clear at all. Nothing in the fleet distinguished them.

WHY THIS IS NOT "LIST THE RED DEPENDABOT PRs"
    #1057 measured 793 open Dependabot PRs across 62 fleet repos. A monitor that
    reports red Dependabot PRs reports hundreds of rows, most of them ordinary
    unfixed advisories, and the deadlock -- the one state that cannot resolve
    itself -- is indistinguishable inside that list. AC3 of #1100 says so in
    terms: a single failing PR whose residual advisory NO sibling fixes is not
    reported here. Conflating the two makes the signal useless.

THE RULE, STATED PRECISELY
    For each repo, over open Dependabot PRs whose dependency-audit check is
    failing:

      residual(A) = the advisories A's OWN audit run still reports
      bumps(A)    = package -> target version, from A's title and body
      fixes(B, r) = r's package is in bumps(B) AND the target version clears
                    r (satisfies r's `Patched versions`, or failing that falls
                    outside r's vulnerable range)

    A set G (|G| >= 2) is a deadlock when, for every A in G, every r in
    residual(A) is fixed by some other member of G. Computed as a fixpoint:
    drop any PR whose residual is not fully covered by the others and repeat,
    which is what makes the condition symmetric rather than merely pairwise.
    Then split what survives into connected components, so two unrelated
    deadlocks in one repo are reported as two groups.

    By construction the union of a reported group's bumps clears every residual
    in it -- that is the remedy, and it is why the group can be reported with a
    concrete instruction rather than a shrug.

EVERY UNCERTAINTY FAILS CLOSED, AND IS STILL REPORTED
    A version range this script cannot parse, an audit log it cannot read, a
    check whose logs have expired: none of them credit a PR with fixing
    anything, so none of them can manufacture a deadlock. They are collected
    into `unreadable` and printed, because a monitor that silently drops what it
    could not parse reports a clean fleet for a reason that has nothing to do
    with the fleet (#966). `unreadable` is not a deadlock finding and does not
    change the exit code: a log that aged out is not a defect, and failing the
    run on it would reproduce #992's alert loop. It is evidence about coverage,
    which is what the report is for.

EXIT CODES, AND WHY FINDINGS DO NOT FAIL THE RUN
    0  clean       -- enumeration completed, no deadlock
    2  findings    -- at least one deadlock group
    1  incomplete  -- the enumeration itself could not be completed

    AC4 of #1100 says to read #992 before choosing the failure condition. 745
    exits 1 on any board drift; 740 watches 745; so an ordinary morning's
    latency opened a rolling "scheduled workflow failing" alert, daily, and the
    loop needed a human to break it -- twice. The distinct code 2 is what lets
    755 report a deadlock through a rolling issue while the JOB stays green, so
    this monitor can never become the thing 740 alerts about. Code 1 is
    reserved for "this audit has gone blind", which is a real failure and
    should alert.

Usage
-----
    GH_TOKEN=... python3 scripts/audit-dependabot-advisory-deadlock.py \
        --repo FreeForCharity/FFC-EX-canary
    GH_TOKEN=... python3 scripts/audit-dependabot-advisory-deadlock.py \
        --org FreeForCharity --name-prefix FFC-EX- --name-prefix FFC-IN-
    ... --json          machine-readable
    ... --report-issue  upsert/close the rolling issue in the hub (the only write)

Read-only by default: nothing is merged, bumped, commented or labelled, and no
fleet repository is written to under any flag. `--report-issue` adds exactly one
write, the rolling issue in this repository, which is how 741/743/744/747 report.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.github.com"
HUB_OWNER = "FreeForCharity"
HUB_REPO = "FFC-Cloudflare-Automation"

DEPENDABOT_LOGINS = ("dependabot[bot]", "dependabot-preview[bot]")

# The check-run names the fleet's dependency gates actually use. Measured on
# 2026-12-04: `pnpm audit (production)` on FFC-EX-canary and
# FFC-IN-Footer_Only_Template, `npm audit (production)` on canary's older heads.
# Matched case-insensitively on the word `audit` so a repo that renames its job
# is still seen -- an over-broad match here costs a log read, while a too-narrow
# one silently reports the repo as having no gate.
AUDIT_CHECK_RE = re.compile(r"audit", re.I)

# Conclusions that mean "the gate is red right now". `cancelled`/`skipped`/
# `neutral` are deliberately absent: a gate that did not run has reported no
# residual set, and inventing an empty one for it would let a PR look like it
# has nothing left to fix.
FAILING = ("failure", "timed_out", "action_required")

ROLLING_MARKER = "<!-- dependabot-advisory-deadlock -->"
ROLLING_TITLE = "Dependabot advisory deadlock: PRs that can only go green together"
ROLLING_LABELS = ("security", "agentic-os", "priority: high")


class Incomplete(Exception):
    """An enumeration that could not be completed.

    Raised rather than returned so no caller can treat a missing answer as a
    clean one -- the failure mode #966 exists to prevent.
    """


# --------------------------------------------------------------------------
# Versions and ranges -- pure
# --------------------------------------------------------------------------


def parse_version(text):
    """`"16.4.1"` -> a comparable key, or None if it is not a version.

    Prereleases compare BELOW their release, as semver requires: `1.2.3-rc.1`
    is not `1.2.3`, and treating it as equal would credit a Dependabot bump to
    a release candidate with fixing an advisory patched in the release.
    """
    if not isinstance(text, str):
        return None
    cleaned = text.strip().lstrip("v=").strip()
    if not cleaned:
        return None
    release, _, pre = cleaned.partition("-")
    parts = release.split(".")
    nums = []
    for part in parts:
        if not part.isdigit():
            return None
        nums.append(int(part))
    if not nums:
        return None
    # Pad so 16.4 and 16.4.0 compare equal rather than by length.
    while len(nums) < 3:
        nums.append(0)
    # 1 for a release, 0 for a prerelease: a release sorts above its own
    # prereleases and below the next version, which is what semver says.
    return (tuple(nums), 1 if not pre else 0, pre)


_OP_RE = re.compile(r"^(>=|<=|>|<|=|\^|~)?\s*(.+)$")


def parse_range(text):
    """A printed version range -> a list of alternative constraint lists.

    Returns `[[(op, key), ...], ...]` -- an OR of ANDs, which is the shape npm
    and pnpm both print. Returns None for anything this cannot read, and None
    is never treated as a match in either direction: see `satisfies`.

    The spellings it covers are the ones the two audit tools emit, and they were
    taken from captured output rather than from the semver grammar:

        pnpm  `>=16.0.0 <=16.4.0`   `>=16.4.1`
        npm   `3.0.0 - 5.0.11`      `<1.2.3`     `*`     `>=1.0.0 <2.0.0`

    `^` and `~` are accepted and treated as `>=`, which is deliberate and
    lossy: they appear in a `package.json` dependency range, never in an
    advisory's own range, and an advisory is the only thing whose range decides
    coverage here. Reading them as `>=` can only ever make this script LESS
    willing to credit a fix, which is the safe direction.
    """
    if not isinstance(text, str):
        return None
    raw = text.strip()
    if not raw:
        return None
    if raw in ("*", "all", "All versions", "any"):
        return [[("*", None)]]
    groups = []
    for alt in raw.split("||"):
        alt = alt.strip()
        if not alt:
            return None
        # npm's hyphen range: `3.0.0 - 5.0.11`. Checked before the token split
        # because the hyphen is surrounded by spaces and would otherwise read
        # as two bare versions, which means something else entirely.
        hyphen = re.match(r"^([0-9][^\s]*)\s+-\s+([0-9][^\s]*)$", alt)
        if hyphen:
            low = parse_version(hyphen.group(1))
            high = parse_version(hyphen.group(2))
            if low is None or high is None:
                return None
            groups.append([(">=", low), ("<=", high)])
            continue
        constraints = []
        for token in re.split(r"[\s,]+", alt):
            if not token:
                continue
            m = _OP_RE.match(token)
            if not m:
                return None
            op = m.group(1) or "="
            if op in ("^", "~"):
                op = ">="
            key = parse_version(m.group(2))
            if key is None:
                return None
            constraints.append((op, key))
        if not constraints:
            return None
        groups.append(constraints)
    return groups or None


def satisfies(version_text, groups):
    """Does `version_text` fall inside the parsed range?

    Returns True/False, or None when either side could not be parsed. None is
    "cannot say" and every caller treats it as "no credit" -- an unparseable
    range must never be the reason a deadlock is reported.
    """
    if groups is None:
        return None
    key = parse_version(version_text)
    if key is None:
        return None
    for constraints in groups:
        ok = True
        for op, bound in constraints:
            if op == "*":
                continue
            if op == ">=":
                ok = key >= bound
            elif op == ">":
                ok = key > bound
            elif op == "<=":
                ok = key <= bound
            elif op == "<":
                ok = key < bound
            elif op == "=":
                ok = key == bound
            else:  # pragma: no cover - parse_range emits no other op
                return None
            if not ok:
                break
        if ok:
            return True
    return False


# --------------------------------------------------------------------------
# Audit-report parsing -- pure
# --------------------------------------------------------------------------

GHSA_RE = re.compile(r"GHSA-[0-9a-z]{4}-[0-9a-z]{4}-[0-9a-z]{4}", re.I)

# An Actions job log prefixes every line with an ISO timestamp. Stripping it is
# what lets the same parser read a captured job log and a local `pnpm audit`.
_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d+Z\s?")
# Workflow-command and ANSI noise that would otherwise end up inside a value.
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _delog(text):
    out = []
    for line in text.splitlines():
        out.append(_ANSI_RE.sub("", _TS_RE.sub("", line)).rstrip())
    return out


def _advisory(package, ghsas, vulnerable, patched, severity, key=None):
    """One residual finding: a package, a range, and the advisories behind it.

    `ghsas` is a LIST, and that is not cosmetic -- the two tools report at
    different granularities and the range is only meaningful at the granularity
    the tool printed it:

      pnpm  one table block per ADVISORY, each with that advisory's own
            `Vulnerable versions` and `Patched versions`. One GHSA per entry.
      npm   one block per vulnerable package NODE, whose single printed range is
            the UNION of every advisory on that node. In the captured fixture
            `brace-expansion  3.0.0 - 5.0.11` covers EIGHT advisories.

    So an npm block must stay one entry. Splitting it per GHSA and then testing
    each one against the union range is wrong in the dangerous direction: it was
    the first draft here, and it asked whether a bump escapes the union eight
    separate times, which is the same question eight times and none of them the
    one that decides whether the gate goes green. `npm audit` reports the node
    until the installed version leaves the whole union, so the union is exactly
    the right test -- and it is a per-node test.

    `key` is the identity used for set coverage: the GHSA id when there is
    exactly one, else package+range.
    """
    ids = [g for g in (ghsas or []) if g]
    return {
        "package": package,
        "ghsas": ids,
        "ghsa": ids[0] if len(ids) == 1 else None,
        "vulnerable": vulnerable,
        "patched": patched,
        "severity": severity,
        "key": key
        or (ids[0] if len(ids) == 1 else "%s@%s" % (package, vulnerable or "?")),
    }


_PNPM_ROW_RE = re.compile(r"^│\s*(.*?)\s*│\s*(.*?)\s*│$")


def parse_pnpm_audit(lines):
    """`(advisories, block_count)` from `pnpm audit`'s box-drawing table.

    `block_count` is returned alongside because it is the denominator pnpm's own
    `N vulnerabilities found` line counts, and the two tools count DIFFERENT
    things -- see `parse_audit_report`.

    Grounded on a real captured log: FFC-EX-canary security-audit run
    41176609020, job 124465359162 (2026-10-31), three `next` advisories.

    A continuation row carries an empty label and more of the previous value, so
    values are accumulated rather than overwritten -- a title or a URL that
    wrapped would otherwise be truncated silently.
    """
    out = []
    blocks = 0
    cur = {}
    last_label = None
    for line in lines:
        if line.startswith("┌"):  # new block
            cur, last_label = {}, None
            continue
        if line.startswith("└"):  # block end
            pkg = cur.get("Package")
            if pkg:
                blocks += 1
                out.append(
                    _advisory(
                        pkg,
                        [_match0(GHSA_RE.search(cur.get("More info", "")))],
                        cur.get("Vulnerable versions"),
                        cur.get("Patched versions"),
                        cur.get("_severity"),
                    )
                )
            cur, last_label = {}, None
            continue
        m = _PNPM_ROW_RE.match(line)
        if not m:
            continue
        label, value = m.group(1), m.group(2)
        if label:
            # The first labelled row of a block is `<severity> | <title>`.
            if not cur and label.lower() in (
                "critical",
                "high",
                "moderate",
                "low",
                "info",
            ):
                cur["_severity"] = label.lower()
                cur["_title"] = value
                last_label = "_title"
                continue
            cur[label] = value
            last_label = label
        elif last_label:
            cur[last_label] = (cur.get(last_label, "") + " " + value).strip()
    return out, blocks


def _match0(match):
    """The whole match, or None. A missing GHSA id is a value, not a crash."""
    return match.group(0) if match else None


_NPM_HEAD_RE = re.compile(r"^(\S+)\s\s+(\S.*)$")


def parse_npm_audit(lines):
    """`(advisories, block_count)` from `npm audit`'s text report.

    Grounded on real output rather than on npm's docs: a two-package probe
    (`brace-expansion@4.0.0` + `fast-uri@3.0.0`) reproduced in this sandbox on
    2026-12-04, which is structurally the exact #522/#523 pair this script
    exists for -- same two packages, same `<pkg>  <range>` header, same
    `... - https://github.com/advisories/GHSA-...` lines.

    One entry per block, never per GHSA -- see `_advisory` for why the union
    range makes that the only sound granularity. A block with no GHSA line is
    npm's transitive shape (`Depends on vulnerable versions of <pkg>`); it is
    kept, because it is still a residual the PR has to clear.
    """
    out = []
    counted = []
    started = False
    block = []

    def flush(block):
        if not block:
            return
        head = _NPM_HEAD_RE.match(block[0])
        if not head:
            return
        package, vulnerable = head.group(1), head.group(2).strip()
        counted.append(package)
        severity = None
        ghsas = []
        for line in block[1:]:
            if line.lower().startswith("severity:"):
                severity = line.split(":", 1)[1].strip().lower() or None
            ghsas.extend(m.group(0) for m in GHSA_RE.finditer(line))
        out.append(
            _advisory(
                package,
                list(dict.fromkeys(ghsas)),
                vulnerable,
                None,
                severity,
                # Keyed by node even when exactly one advisory was printed, so
                # a node's identity cannot change under this script when an
                # advisory is added to or removed from it.
                key="%s@%s" % (package, vulnerable or "?"),
            )
        )

    for line in lines:
        if line.strip().startswith("# npm audit report"):
            started = True
            continue
        if not started:
            continue
        stripped = line.strip()
        if not stripped:
            flush(block)
            block = []
            continue
        # The trailing summary (`2 high severity vulnerabilities`, `To address
        # all issues, run:`) is not a block header; stop before it rather than
        # letting `<N> high severity vulnerabilities` parse as a package.
        if re.match(r"^\d+\s+\S+\s+severity\s+vulnerabilit", stripped) or stripped.startswith(
            "To address"
        ):
            flush(block)
            block = []
            started = False
            continue
        block.append(stripped)
    flush(block)
    return out, len(counted)


def parse_audit_report(text):
    """Residual advisories from either tool's output, plus what was unreadable.

    Returns `(advisories, notes)`. `notes` is non-empty when the tool's own
    vulnerability count does not reconcile with what this parser read -- the one
    cheap self-check available here, and the one that catches the parser going
    stale against a reformatted report. A count that does not reconcile is
    reported; it never silently becomes a shorter list.

    THE TWO TOOLS COUNT DIFFERENT THINGS, and reconciling against the wrong
    denominator makes the self-check fire on every healthy npm report. Measured
    on the two captured fixtures:

        pnpm  `3 vulnerabilities found`          == 3 table blocks   == 3 GHSAs
        npm   `2 high severity vulnerabilities`  == 2 package blocks != 20 GHSAs

    npm's count is of vulnerable package NODES (the keys of `npm audit --json`'s
    `vulnerabilities` map), and one node routinely carries a dozen advisories --
    `brace-expansion` alone carries 8 in the fixture. So each format is
    reconciled against its own block count, never against the advisory total.
    The first draft of this function compared both against the advisory total
    and declared the npm fixture incomplete, which would have suppressed the
    exact deadlock this script exists to find.
    """
    lines = _delog(text)
    pnpm_advisories, pnpm_blocks = parse_pnpm_audit(lines)
    npm_advisories, npm_blocks = parse_npm_audit(lines)
    advisories = list(pnpm_advisories) + list(npm_advisories)
    # Dedupe on key, keeping the first (pnpm's entry, which carries a patched
    # range, over npm's, which does not).
    seen, unique = set(), []
    for adv in advisories:
        if adv["key"] in seen:
            continue
        seen.add(adv["key"])
        unique.append(adv)

    notes = []
    pnpm_declared = None
    npm_declared = None
    for raw in lines:
        line = raw.strip()
        m = re.match(r"^(\d+)\s+vulnerabilit(?:y|ies)\s+found", line)
        if m:
            pnpm_declared = int(m.group(1))
            continue
        # `2 high severity vulnerabilities` (single severity) or
        # `7 vulnerabilities (3 moderate, 4 high)` (mixed).
        m = re.match(r"^(\d+)\s+\S+\s+severity\s+vulnerabilit", line)
        if m:
            npm_declared = int(m.group(1))
            continue
        m = re.match(r"^(\d+)\s+vulnerabilit(?:y|ies)\s+\(", line)
        if m:
            npm_declared = int(m.group(1))

    for label, declared, got in (
        ("pnpm", pnpm_declared, pnpm_blocks),
        ("npm", npm_declared, npm_blocks),
    ):
        if declared is not None and declared != got:
            notes.append(
                "the %s report declares %d vulnerable package(s) and this parser "
                "read %d block(s); the residual set is incomplete, so no coverage "
                "claim is made from it" % (label, declared, got)
            )
    if pnpm_declared is None and npm_declared is None and not unique:
        notes.append(
            "no advisory block and no vulnerability count found in the log; "
            "the gate may have failed for a reason other than the audit"
        )
    return unique, notes


# --------------------------------------------------------------------------
# Dependabot bump parsing -- pure
# --------------------------------------------------------------------------

_BUMP_PATTERNS = (
    # Body, grouped PR: Updates `postcss` from 8.5.28 to 8.5.29
    re.compile(r"Updates\s+`([^`]+)`\s+from\s+(\S+)\s+to\s+(\S+)", re.I),
    # Body, single PR: Bumps [postcss](https://...) from 8.5.15 to 8.5.22.
    re.compile(r"Bumps\s+\[([^\]]+)\]\([^)]*\)\s+from\s+(\S+?)\.?\s+to\s+(\S+?)\.?\s*$", re.I | re.M),
    # Body, single PR without a link: Bumps `pkg` from A to B
    re.compile(r"Bumps\s+`([^`]+)`\s+from\s+(\S+?)\.?\s+to\s+(\S+?)\.?\s*$", re.I | re.M),
    # Title: npm(deps): Bump postcss from 8.5.15 to 8.5.22
    re.compile(r"\bbump\s+(\S+)\s+from\s+(\S+)\s+to\s+(\S+)", re.I),
)

# The grouped PR's summary table: | [pkg](url) | `4.12.1` | `4.13.0` |
_TABLE_RE = re.compile(
    r"^\|\s*\[?([^\]|]+?)\]?(?:\([^)]*\))?\s*\|\s*`([^`]+)`\s*\|\s*`([^`]+)`\s*\|",
    re.M,
)


def parse_dependabot_bumps(title, body):
    """package -> the highest target version this PR moves it to.

    Grounded on live bodies read from FFC-EX-canary #60/#49/#20 on 2026-12-04:
    the grouped form emits a `| pkg | from | to |` table AND one
    ``Updates `pkg` from A to B`` line per package, and the single form emits
    `Bumps [pkg](url) from A to B`. Both are parsed, because a group's table
    can be truncated by Dependabot while the per-package lines are not.

    HIGHEST, not last: a grouped body mentions a package once in its table and
    again in its `Updates` line, and a release-notes blockquote can quote an
    older bump of the same package. Taking the maximum means quoted history
    cannot lower the version this PR is credited with -- and lowering it is the
    direction that would hide a real fix.
    """
    found = {}

    def offer(pkg, target):
        pkg = (pkg or "").strip().strip("`").strip()
        if not pkg or "/" in pkg and pkg.startswith("http"):
            return
        key = parse_version(target)
        if key is None:
            return
        prev = found.get(pkg)
        if prev is None or key > parse_version(prev):
            found[pkg] = target.strip()

    for m in _TABLE_RE.finditer(body or ""):
        label = m.group(1).strip()
        # The table's own header row (`| Package | From | To |`) has no
        # backticks in its cells, so it never reaches here; a separator row
        # (`| --- | --- | --- |`) fails parse_version. Guard anyway: a header
        # admitted as a package would be a package nothing ever bumps.
        if label.lower() in ("package", "from", "to"):
            continue
        offer(label, m.group(3))

    for pattern in _BUMP_PATTERNS:
        for m in pattern.finditer(body or ""):
            offer(m.group(1), m.group(3))
    for m in _BUMP_PATTERNS[-1].finditer(title or ""):
        offer(m.group(1), m.group(3))
    return found


def fixes(advisory, bumps):
    """Does a PR bumping `bumps` clear `advisory`? True / False / None.

    None means "cannot say" -- the advisory states no range this script can
    read. Callers treat None as no credit, so an unparseable range can only
    ever suppress a finding, never create one.
    """
    pkg = advisory.get("package")
    if not pkg or pkg not in bumps:
        return False
    target = bumps[pkg]
    patched = parse_range(advisory.get("patched"))
    if patched is not None:
        return satisfies(target, patched)
    vulnerable = parse_range(advisory.get("vulnerable"))
    if vulnerable is not None:
        inside = satisfies(target, vulnerable)
        return None if inside is None else (not inside)
    return None


# --------------------------------------------------------------------------
# Deadlock detection -- pure
# --------------------------------------------------------------------------


def find_deadlocks(prs):
    """Groups of PRs that can only go green together.

    `prs` is a list of dicts with `number`, `title`, `url`, `residual` (a list
    of advisories) and `bumps` (package -> target). Returns a list of groups,
    each `{"prs": [...], "advisories": [...], "remedy": "..."}`.

    Fixpoint, not a pairwise scan. A PR whose residual is not fully covered by
    the OTHERS is dropped and the test is re-run, because dropping it can
    uncover a PR that was only covered through it. That is what makes the
    condition the symmetric one #1100 states rather than "A mentions B".
    """
    alive = {pr["number"]: pr for pr in prs if pr.get("residual")}
    while True:
        drop = None
        for num, pr in alive.items():
            others = [o for n, o in alive.items() if n != num]
            covered = all(
                any(fixes(adv, o["bumps"]) is True for o in others)
                for adv in pr["residual"]
            )
            if not covered:
                drop = num
                break
        if drop is None:
            break
        del alive[drop]

    # Connected components over "A's residual is fixed by B".
    adjacency = {n: set() for n in alive}
    for num, pr in alive.items():
        for other_num, other in alive.items():
            if other_num == num:
                continue
            if any(fixes(adv, other["bumps"]) is True for adv in pr["residual"]):
                adjacency[num].add(other_num)
                adjacency[other_num].add(num)

    groups, unvisited = [], set(alive)
    while unvisited:
        start = min(unvisited)
        stack, component = [start], set()
        while stack:
            cur = stack.pop()
            if cur in component:
                continue
            component.add(cur)
            unvisited.discard(cur)
            stack.extend(adjacency[cur] - component)
        if len(component) < 2:
            continue
        members = [alive[n] for n in sorted(component)]
        advisories = []
        seen = set()
        for pr in members:
            for adv in pr["residual"]:
                if adv["key"] in seen:
                    continue
                seen.add(adv["key"])
                advisories.append(adv)
        union = {}
        for pr in members:
            for pkg, target in pr["bumps"].items():
                prev = union.get(pkg)
                if prev is None or parse_version(target) > parse_version(prev):
                    union[pkg] = target
        groups.append(
            {
                "prs": [
                    {"number": p["number"], "title": p["title"], "url": p.get("url")}
                    for p in members
                ],
                "advisories": advisories,
                "union_bumps": union,
                "remedy": (
                    "Open ONE PR carrying the union of these bumps (%s) and close "
                    "the members as superseded. No member can go green alone: each "
                    "one's audit is held red by an advisory another member fixes, "
                    "and the gate audits the whole tree rather than the diff."
                    % ", ".join("%s@%s" % (k, v) for k, v in sorted(union.items()))
                ),
            }
        )
    return groups


# --------------------------------------------------------------------------
# Transport -- injected in tests, never exercised there
# --------------------------------------------------------------------------


def _request(url, token, accept="application/vnd.github+json", raw=False):
    req = urllib.request.Request(url)
    req.add_header("Authorization", "Bearer %s" % token)
    req.add_header("Accept", accept)
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    with urllib.request.urlopen(req) as resp:
        payload = resp.read()
    if raw:
        return payload.decode("utf-8", "replace")
    return json.loads(payload.decode("utf-8"))


def fetch_repos(org, prefixes, token, request=_request):
    """Public, non-archived org repos whose name starts with one of `prefixes`.

    Paginated to the end and never truncated: a short list would make an empty
    finding mean "the page we read had nothing on it" (#966, run 61's board).
    """
    names, page = [], 1
    while True:
        url = "%s/orgs/%s/repos?type=public&per_page=100&page=%d" % (
            API,
            urllib.parse.quote(org, safe=""),
            page,
        )
        try:
            payload = request(url, token)
        except (urllib.error.URLError, ValueError) as exc:
            raise Incomplete("cannot list %s's repositories: %s" % (org, exc))
        if not isinstance(payload, list):
            raise Incomplete("the repository listing for %s was not a list" % org)
        for repo in payload:
            if repo.get("archived"):
                continue
            name = repo.get("name") or ""
            if not prefixes or any(name.startswith(p) for p in prefixes):
                names.append("%s/%s" % (org, name))
        if len(payload) < 100:
            return sorted(set(names))
        page += 1
        if page > 20:
            raise Incomplete(
                "the repository listing for %s did not terminate within 20 pages; "
                "refusing to report a partial fleet as complete" % org
            )


def fetch_open_dependabot_prs(repo, token, request=_request):
    """Open PRs authored by Dependabot, with title, body and head sha."""
    out, page = [], 1
    while True:
        url = "%s/repos/%s/pulls?state=open&per_page=100&page=%d" % (API, repo, page)
        try:
            payload = request(url, token)
        except (urllib.error.URLError, ValueError) as exc:
            raise Incomplete("cannot list open PRs in %s: %s" % (repo, exc))
        if not isinstance(payload, list):
            raise Incomplete("the PR listing for %s was not a list" % repo)
        for pr in payload:
            login = ((pr.get("user") or {}).get("login")) or ""
            if login not in DEPENDABOT_LOGINS:
                continue
            out.append(
                {
                    "number": pr.get("number"),
                    "title": pr.get("title") or "",
                    "body": pr.get("body") or "",
                    "url": pr.get("html_url"),
                    "head": ((pr.get("head") or {}).get("sha")) or "",
                }
            )
        if len(payload) < 100:
            return out
        page += 1
        if page > 20:
            raise Incomplete(
                "the PR listing for %s did not terminate within 20 pages" % repo
            )


def fetch_failing_audit_check(repo, sha, token, request=_request):
    """The failing dependency-audit check run on `sha`, or None.

    Returns `(check, note)`. `note` is set when the check runs could not be
    read, which is "cannot say" rather than "the gate is green".
    """
    url = "%s/repos/%s/commits/%s/check-runs?per_page=100" % (
        API,
        repo,
        urllib.parse.quote(sha, safe=""),
    )
    try:
        payload = request(url, token)
    except (urllib.error.URLError, ValueError) as exc:
        return None, "check runs for %s@%s could not be read: %s" % (repo, sha[:8], exc)
    runs = payload.get("check_runs") if isinstance(payload, dict) else None
    if not isinstance(runs, list):
        return None, "check runs for %s@%s were not a list" % (repo, sha[:8])
    for run in runs:
        name = run.get("name") or ""
        if not AUDIT_CHECK_RE.search(name):
            continue
        if run.get("status") != "completed":
            continue
        if run.get("conclusion") in FAILING:
            return run, None
    return None, None


_JOB_URL_RE = re.compile(r"/actions/runs/(\d+)/job/(\d+)")


def fetch_check_log(repo, check, token, request=_request):
    """The failing check's job log text, or `(None, note)`.

    The job id comes from the check run's own `details_url`, which is the only
    place it appears -- a check run's `id` is NOT an Actions job id, and using
    it returns somebody else's log or a 404.
    """
    details = check.get("details_url") or ""
    m = _JOB_URL_RE.search(details)
    if not m:
        return None, "check %r has no Actions job in its details_url (%s)" % (
            check.get("name"),
            details or "empty",
        )
    url = "%s/repos/%s/actions/jobs/%s/logs" % (API, repo, m.group(2))
    try:
        return request(url, token, raw=True), None
    except (urllib.error.URLError, ValueError) as exc:
        # An expired log is the common case, not a defect: Actions retention is
        # finite and a 90-day-old red PR has none. Reported, never a finding.
        return None, "the log for %s job %s is unavailable (%s); logs expire" % (
            repo,
            m.group(2),
            exc,
        )


# --------------------------------------------------------------------------
# Sweep
# --------------------------------------------------------------------------


def sweep_repo(repo, token, request=_request):
    """Everything this audit knows about one repository.

    Short-circuits hard, because the fleet is 62 repos and ~800 open Dependabot
    PRs on a shared 5,000/hr budget: a deadlock needs at least TWO failing
    Dependabot PRs in one repo, so a repo with fewer than two open Dependabot
    PRs costs exactly one call and nothing else.
    """
    result = {
        "repo": repo,
        "dependabot_prs": 0,
        "failing": 0,
        "groups": [],
        "unreadable": [],
        "candidates": [],
    }
    prs = fetch_open_dependabot_prs(repo, token, request=request)
    result["dependabot_prs"] = len(prs)
    if len(prs) < 2:
        return result

    candidates = []
    for pr in prs:
        if not pr["head"]:
            result["unreadable"].append("%s#%s has no head sha" % (repo, pr["number"]))
            continue
        check, note = fetch_failing_audit_check(repo, pr["head"], token, request=request)
        if note:
            result["unreadable"].append(note)
            continue
        if check is None:
            continue
        candidates.append((pr, check))
    result["failing"] = len(candidates)
    if len(candidates) < 2:
        return result

    enriched = []
    for pr, check in candidates:
        log, note = fetch_check_log(repo, check, token, request=request)
        if log is None:
            result["unreadable"].append(note)
            continue
        residual, notes = parse_audit_report(log)
        for n in notes:
            result["unreadable"].append("%s#%s: %s" % (repo, pr["number"], n))
        if not residual:
            continue
        enriched.append(
            {
                "number": pr["number"],
                "title": pr["title"],
                "url": pr["url"],
                "residual": residual,
                "bumps": parse_dependabot_bumps(pr["title"], pr["body"]),
            }
        )
        result["candidates"].append(
            {
                "number": pr["number"],
                "residual": [a["key"] for a in residual],
                "bumps": parse_dependabot_bumps(pr["title"], pr["body"]),
            }
        )
    result["groups"] = find_deadlocks(enriched)
    return result


# --------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------


def _advisory_ids(adv):
    """The advisory ids behind one residual entry, as text.

    An npm node carries many, and a transitive node carries none; both have to
    render as something a reader can act on rather than as `None`.
    """
    ids = adv.get("ghsas") or []
    if not ids:
        return "no GHSA id in the report (transitive)"
    if len(ids) <= 3:
        return ", ".join(ids)
    return "%s and %d more" % (", ".join(ids[:3]), len(ids) - 3)


def render(results):
    lines = ["Dependabot advisory deadlock audit", ""]
    total_groups = 0
    for r in results:
        total_groups += len(r["groups"])
    lines.append(
        "repos=%d dependabot_prs=%d failing_audit=%d deadlock_groups=%d unreadable=%d"
        % (
            len(results),
            sum(r["dependabot_prs"] for r in results),
            sum(r["failing"] for r in results),
            total_groups,
            sum(len(r["unreadable"]) for r in results),
        )
    )
    lines.append("")
    if not total_groups:
        lines.append("## deadlocks: 0  (no group of PRs can only go green together)")
    for r in results:
        for group in r["groups"]:
            lines.append("## DEADLOCK in %s" % r["repo"])
            for pr in group["prs"]:
                lines.append("  - #%s %s" % (pr["number"], pr["title"][:90]))
            lines.append("  advisories held open across the group:")
            for adv in group["advisories"]:
                # The label has to say WHICH range this is. npm prints no patch
                # floor, so a fallback rendered under the word "patched" states
                # the opposite of the truth -- `patched 3.0.0 - 3.1.8` reads as
                # "fixed in 3.1.8" when 3.1.8 is the last VULNERABLE version.
                cleared = (
                    "cleared by a version in %s" % adv["patched"]
                    if adv["patched"]
                    else "cleared by any version outside %s" % (adv["vulnerable"] or "?")
                )
                lines.append(
                    "    %s %s (%s) %s"
                    % (
                        adv["severity"] or "?",
                        adv["package"],
                        _advisory_ids(adv),
                        cleared,
                    )
                )
            lines.append("  remedy: %s" % group["remedy"])
            lines.append("")
    notes = [n for r in results for n in r["unreadable"]]
    lines.append("## unreadable: %d  (not a finding; it limits coverage)" % len(notes))
    for n in notes[:40]:
        lines.append("  - %s" % n)
    if len(notes) > 40:
        lines.append("  ... and %d more" % (len(notes) - 40))
    return "\n".join(lines)


def issue_body(results, generated_at):
    groups = [(r["repo"], g) for r in results for g in r["groups"]]
    lines = [
        ROLLING_MARKER,
        "",
        "## %d Dependabot advisory deadlock%s"
        % (len(groups), "" if len(groups) == 1 else "s"),
        "",
        "A **deadlock** is a set of open Dependabot PRs where every member's own "
        "dependency audit is held red by an advisory another member fixes. The gate "
        "audits the whole dependency tree, not the PR's diff, so **no member can ever "
        "go green alone** however long it waits. The remedy is one PR carrying the "
        "union. Background: "
        "[#1100](https://github.com/FreeForCharity/FFC-Cloudflare-Automation/issues/1100).",
        "",
        "An ordinary failing Dependabot PR -- one whose residual advisory no sibling "
        "fixes -- is deliberately **not** listed here. That is a backlog item, and "
        "mixing the two makes this signal useless.",
        "",
    ]
    for repo, group in groups:
        lines.append("### %s" % repo)
        lines.append("")
        for pr in group["prs"]:
            link = "[#%s](%s)" % (pr["number"], pr["url"]) if pr["url"] else "#%s" % pr["number"]
            lines.append("- %s %s" % (link, pr["title"]))
        lines.append("")
        lines.append("| advisories | package | severity | cleared by |")
        lines.append("| --- | --- | --- | --- |")
        for adv in group["advisories"]:
            cleared = (
                "a version in `%s`" % adv["patched"]
                if adv["patched"]
                else "any version outside `%s`" % (adv["vulnerable"] or "?")
            )
            lines.append(
                "| %s | `%s` | %s | %s |"
                % (
                    _advisory_ids(adv),
                    adv["package"],
                    adv["severity"] or "?",
                    cleared,
                )
            )
        lines.append("")
        lines.append("**Remedy.** %s" % group["remedy"])
        lines.append("")
    notes = [n for r in results for n in r["unreadable"]]
    if notes:
        lines.append("### Coverage limits on this sweep (%d)" % len(notes))
        lines.append("")
        lines.append(
            "Not findings. Each is something this sweep could not read, listed because "
            "a monitor that drops what it could not parse reports a clean fleet for a "
            "reason that has nothing to do with the fleet."
        )
        lines.append("")
        for n in notes[:40]:
            lines.append("- %s" % n)
        if len(notes) > 40:
            lines.append("- ... and %d more" % (len(notes) - 40))
        lines.append("")
    lines.append("---")
    lines.append("")
    lines.append(
        "Managed by 755. Repo - Dependabot Advisory Deadlock Audit. Updated %s."
        % generated_at
    )
    return "\n".join(lines)


def has_findings(results):
    return any(r["groups"] for r in results)


# --------------------------------------------------------------------------
# Rolling issue -- the only write, and only under --report-issue
# --------------------------------------------------------------------------


def find_rolling_issue(items):
    """The rolling issue, selected by this audit's own marker.

    Pull requests are filtered out: `issues` returns both, and an issue
    selected here can be CLOSED by the caller, so a loose match could close
    somebody's PR (#980).
    """
    for item in items or []:
        if item.get("pull_request"):
            continue
        if ROLLING_MARKER in (item.get("body") or ""):
            return item
    return None


def _api(method, path, token, payload=None):
    url = "%s/%s" % (API, path.lstrip("/"))
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer %s" % token)
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req) as resp:
        body = resp.read().decode("utf-8")
    return json.loads(body) if body.strip() else {}


def upsert_rolling_issue(results, generated_at, token, api=_api, owner=HUB_OWNER, repo=HUB_REPO):
    """Open/update the rolling issue, or close it when clean. Returns an action.

    Silent when clean, as AC4 of #1100 requires: a clean sweep with no open
    rolling issue writes nothing at all.
    """
    open_items = []
    page = 1
    while True:
        batch = api(
            "GET",
            "repos/%s/%s/issues?state=open&per_page=100&page=%d" % (owner, repo, page),
            token,
        )
        if not isinstance(batch, list):
            raise Incomplete("the hub issue listing was not a list")
        open_items.extend(batch)
        if len(batch) < 100:
            break
        page += 1
        if page > 20:
            raise Incomplete("the hub issue listing did not terminate within 20 pages")
    existing = find_rolling_issue(open_items)

    if not has_findings(results):
        if not existing:
            return "clean/no-issue"
        api(
            "POST",
            "repos/%s/%s/issues/%d/comments" % (owner, repo, existing["number"]),
            token,
            {
                "body": "No Dependabot advisory deadlock remains in the swept fleet "
                "(%s). Auto-closing." % generated_at
            },
        )
        api(
            "PATCH",
            "repos/%s/%s/issues/%d" % (owner, repo, existing["number"]),
            token,
            {"state": "closed", "state_reason": "completed"},
        )
        return "closed/#%d" % existing["number"]

    body = issue_body(results, generated_at)
    if existing:
        api(
            "PATCH",
            "repos/%s/%s/issues/%d" % (owner, repo, existing["number"]),
            token,
            {"body": body},
        )
        # Additive, so a human-added label survives and a stripped triage label
        # is restored -- an upsert has to converge the labels too, not only the
        # body.
        api(
            "POST",
            "repos/%s/%s/issues/%d/labels" % (owner, repo, existing["number"]),
            token,
            {"labels": list(ROLLING_LABELS)},
        )
        return "updated/#%d" % existing["number"]
    created = api(
        "POST",
        "repos/%s/%s/issues" % (owner, repo),
        token,
        {"title": ROLLING_TITLE, "body": body, "labels": list(ROLLING_LABELS)},
    )
    return "opened/#%s" % created.get("number")


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def main(argv=None):
    ap = argparse.ArgumentParser(description="Detect Dependabot advisory deadlocks.")
    ap.add_argument(
        "--repo",
        action="append",
        default=[],
        metavar="OWNER/NAME",
        help="a repository to sweep; repeatable. Overrides --org when given.",
    )
    ap.add_argument("--org", help="sweep every matching public repo in this org")
    ap.add_argument(
        "--name-prefix",
        action="append",
        default=[],
        help="with --org, only repos whose name starts with this; repeatable",
    )
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument(
        "--report-issue",
        action="store_true",
        help="upsert/close the rolling issue in the hub (the only write this makes)",
    )
    ap.add_argument(
        "--generated-at",
        default="",
        help="timestamp for the rolling issue footer (defaults to now, UTC)",
    )
    args = ap.parse_args(argv)

    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        print("GH_TOKEN (or GITHUB_TOKEN) is required", file=sys.stderr)
        return 1

    if not args.repo and not args.org:
        print("one of --repo or --org is required", file=sys.stderr)
        return 1

    generated_at = args.generated_at
    if not generated_at:
        import datetime

        generated_at = (
            datetime.datetime.now(datetime.timezone.utc)
            .replace(microsecond=0)
            .isoformat()
            .replace("+00:00", "Z")
        )

    try:
        repos = args.repo or fetch_repos(args.org, args.name_prefix, token)
        if not repos:
            raise Incomplete(
                "the repository set to sweep is empty; refusing to report an "
                "unswept fleet as free of deadlocks"
            )
        results = [sweep_repo(r, token) for r in repos]
    except Incomplete as exc:
        print("INCOMPLETE: %s" % exc, file=sys.stderr)
        return 1

    if args.json:
        print(
            json.dumps(
                {"generated_at": generated_at, "repos": results},
                indent=2,
                sort_keys=True,
            )
        )
    else:
        print(render(results))

    if args.report_issue:
        try:
            action = upsert_rolling_issue(results, generated_at, token)
        except (Incomplete, urllib.error.URLError, ValueError) as exc:
            print("INCOMPLETE: rolling issue upsert failed: %s" % exc, file=sys.stderr)
            return 1
        print("rolling issue: %s" % action)

    # 2, not 1: a deadlock is a finding to REPORT, and a non-zero-means-failure
    # exit would put this monitor into 740's watch list and reproduce #992's
    # self-referential alert loop. 1 is reserved for "this audit went blind".
    return 2 if has_findings(results) else 0


if __name__ == "__main__":
    sys.exit(main())
