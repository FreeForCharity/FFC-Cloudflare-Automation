#!/usr/bin/env python3
r"""Guard: a free-text dispatch input re-read raw by an artifact selector must be constrained (#1422).

THE SECOND CONSUMER THE #1080 FAMILY DOES NOT ASK ABOUT
    `scripts/check-workflow-input-interpolation.py` asks whether a free-text
    dispatch input is substituted into a `run:` body's TEXT, and the burn-down's
    completion test is that it no longer is. `scripts/check-workflow-empty-input-guard.py`
    asks whether the resulting `env:` mapping fails closed when empty.

    Neither asks the question this file exists for: the SAME input is very often
    re-read, RAW, by an `actions/upload-artifact` step's `path:` — and a `path:`
    is an `@actions/glob` SELECTOR, not a filename. The two consumers have
    different grammars (ledger L298), so moving the value into `env:` closes one
    of two doors and the burn-down scores the workflow finished.

    #1422 measured the consequence on `main`: `213` carried one of six guard
    conditions (a blank check per consuming step) and `218` one of six, while
    both were off the #1080 freeze. `801` and `802` carried four of six. All four
    were "done".

WHY THIS IS A SECURITY CHECK AND NOT A TIDINESS ONE
    `*` and `?` are illegal in a Windows filename, so those self-block at the
    export. `[` and `]` are legal filename characters AND character-class
    metacharacters to the globber, so `artifacts/whmcs/[m]sal_token_cache.json`
    writes a literal file, exits 0, and then makes the upload's glob match a
    DIFFERENT, REAL file. An absolute path or a `..` segment needs no glob at
    all. A newline turns one input into several `path:` patterns, because
    `upload-artifact` reads `path:` as a newline-delimited pattern list. And `~`
    is expanded by PowerShell but NOT by the globber, so the two consumers do
    not even agree which file is meant — and `~/.azure` is where the `az`
    session an OIDC login leaves behind actually lives (#1188/#1208).

    Most of these jobs enter a `*-prod-read` environment, so the runner holds a
    live credential that does not appear in the injecting step's own `env:`.

WHAT COUNTS AS CONSTRAINED — SIX HAZARD CLASSES, NOT ONE SPELLING
    This guard is deliberately permissive about the SHAPE of the test and strict
    about the HAZARDS covered, for the reason `check-workflow-empty-input-guard.py`
    states: a checker that fails on correct code is the one that gets switched
    off. Three genuinely different shapes ship in this tree today and all three
    are real guards:

      inline      `if ($env:IN_OUTPUT_FILE -match '[*?\[\]]') { throw … }`
                  (201, 203, 208, 218)
      loop        `foreach ($spec in @(@{ Input='x'; Value=$env:IN_X }, …)) { …
                  if ($value -match …) … }`  (202, 213)
      allowlist   `if ($env:IN_OUTPUT_FILE -notmatch '\A[A-Za-z0-9._-]+\z' …)`
                  (601)

    601's allowlist is STRICTER than the six conditions, not weaker: a character
    class of `[A-Za-z0-9._-]` admits no separator, no metacharacter, no `~`, no
    `:` and no newline. Reporting it would be a false finding, and the anchors
    matter — `\A`/`\z` rather than `^`/`$`, because in .NET `$` also matches
    before a trailing newline, so `^[A-Za-z0-9._-]+$` accepts "out.csv\n" (601's
    own comments record that measurement). So an allowlist is credited only when
    it is `\A`-anchored, and it is NOT credited for the `..` class: `..` is made
    only of characters the allowlist permits, so it needs its own test.

WHY THE GLOB CLASS STOPS AT `* ? [ ]` -- AND WHAT WOULD CHANGE IT (#1380 AC2)
    The GLOB class rejects exactly `*`, `?`, `[` and `]`. That set is correct
    because the globber reading `path:` has brace expansion and extglobs
    DISABLED -- a fact about a third-party package, which is why #1380 asked for
    it to be written beside the guard rather than left to be re-derived by every
    reviewer who sees `{a,b}` and `!(x)` missing from the list.

    #1380 AC1 wrote it down; AC2 recorded that the evidence was the standalone
    `@actions/glob@0.7.0`, NOT the compiled copy `actions/upload-artifact`
    actually ships, and asked for that gap to be closed. Measured in the shipped
    bytes of `actions/upload-artifact@v7` (package version 7.0.2,
    `dist/upload/index.js`, 4,452,820 bytes, sha256 `c0e58b24...`):

      * The whole 4.4 MB bundle contains EXACTLY ONE `nobrace: true` and ONE
        `noext: true`, both in the concatenated
        `@actions/glob/lib/internal-pattern.js` `minimatchOptions`, alongside
        `dot: true`, `nocomment: true` and `nonegate: true`.
      * The raw input reaches that globber unsplit and unvalidated:
        `getInput(Inputs.Path, {required: true})` -> `searchPath` ->
        `findFilesToUpload(searchPath, ...)` -> `create(searchPath, ...)`.
      * That bundle pins `@actions/glob` at `^0.6.1`, a DIFFERENT version line
        from the 0.7.0 both prior measurements used. Re-probed on 0.6.1 with
        upload-artifact v7's own `getDefaultGlobOptions()`: braces and extglobs
        expand to nothing (`{csv,secret}` 0 hits, `!(nope).csv` 0,
        `@(a|name).csv` 0) while both controls hit, and a character class
        (`[m]sal_token_cache.json`) and a newline-smuggled second pattern each
        return the planted file. So the guard set is right, and right for the
        version that runs.

    Two of v7's defaults differ from what those earlier probes assumed, and both
    point AGAINST the guard set being relaxed:

      * `implicitDescendants: true` (the probes used `false`). A payload naming
        a DIRECTORY uploads everything beneath it -- measured 2 hits where the
        earlier options gave 1 -- so the blast radius of a rooted or `..`
        payload is a subtree, not a file.
      * `excludeHiddenFiles: true` whenever `include-hidden-files` is left at
        its default. That does NOT protect the dot-path payload the guards cite:
        `.azure/msal_token_cache.json` is still returned, by name and through a
        character class, with the exclusion on.

    The guard set is therefore pinned to a MEASURED action ref, not to a
    character list: see `MEASURED_UPLOAD_ARTIFACT_REFS`. A bump of
    `actions/upload-artifact` at an artifact-selector site is a finding until the
    bundled glob's options have been re-measured, because that bump -- not an
    edit to any guard -- is the only way the set can silently stop being
    sufficient. Within a major tag the bytes can still move without any change
    in this tree, which this pin cannot see and which the re-measurement recipe
    at the foot of this docstring is for.

FAIL CLOSED
    A workflow whose YAML will not parse is a finding, never a skip. A site whose
    guard shape this checker does not recognise is a finding, not a pass —
    if a new shape is legitimate, teach it here in the same PR. Needs no
    PowerShell host: it is a textual/AST check, so tool absence cannot turn
    "could not run" into "everything passed".

RE-MEASURING THE BUNDLED GLOB (what to do when this check reports a ref)
    Needs network and npm; it is deliberately NOT a test, because this repo has
    no `@actions/glob` dependency and a test that reads `node_modules/` skips in
    CI -- which leaves the fact asserted nowhere while reading as pinned
    (#1380's own finding). Add the new ref to
    `MEASURED_UPLOAD_ARTIFACT_REFS` in the same PR as the bump, with the
    numbers, once this says what the text above says:

      curl -sSo index.js \
        https://raw.githubusercontent.com/actions/upload-artifact/<ref>/dist/upload/index.js
      grep -c 'nobrace: true' index.js   # expect 1, in @actions/glob's internal-pattern
      grep -c 'noext: true'  index.js    # expect 1, in the same options object
      # then read the `@actions/glob` range out of that ref's package.json and
      # probe THAT version with the action's own getDefaultGlobOptions(),
      # asserting both controls hit before reading any 0 as evidence.

Exit codes: 0 = the unguarded set is exactly the frozen one AND every
artifact-selector site pins a measured `actions/upload-artifact` ref, 1 = a new
instance, a stale freeze entry, an unmeasured ref, or an unreadable workflow.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys
from dataclasses import dataclass, field

try:
    import yaml
except ImportError:  # pragma: no cover - CI installs it
    print("::error::pyyaml is required: python3 -m pip install pyyaml")
    sys.exit(1)

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
WORKFLOW_DIR = REPO_ROOT / ".github" / "workflows"

_EXPRESSION = re.compile(r"\$\{\{(.*?)\}\}", re.DOTALL)
_INPUT_REF = re.compile(r"inputs\.([A-Za-z_][A-Za-z0-9_-]*)")

# The six hazard classes, in the order the shipped guards apply them. NEWLINE is
# second for a reason that is itself under test in the lane modules: the ROOTED
# and TILDE spellings anchor with `^`, which is start-of-STRING, so over a
# multi-line value they examine only the first line.
CLASSES = ("BLANK", "NEWLINE", "GLOB", "ROOTED", "TILDE", "DOTDOT")

# Accepted spellings per class, as regexes over the run body with the value
# reference already substituted in. `REF` is replaced by an alternation of every
# way this job can name the value (the env var and any local alias).
_SPELLINGS: dict[str, tuple[str, ...]] = {
    "BLANK": (
        r"IsNullOrWhiteSpace\(\s*REF\s*\)",
    ),
    "NEWLINE": (
        r"REF\s*-match\s*'\[\\r\\n\]'",
        r"REF\s*-match\s*'\[\\n\\r\]'",
    ),
    "GLOB": (
        r"REF\s*-match\s*'\[\*\?\\\[\\\]\]'",
    ),
    "ROOTED": (
        r"REF\s*-match\s*'\^\(\[A-Za-z\]\+:\|\[\\\\/\]\)'",
        # 801/802: a colon test AND IsPathRooted, paired because the latter is
        # platform-dependent. Both must be present to credit the class.
        r"REF\.Contains\('\:'\)(?=.*IsPathRooted\(\s*REF\s*\))",
    ),
    "TILDE": (
        r"REF\s*-match\s*'\^~'",
    ),
    "DOTDOT": (
        r"\(\s*REF\s*-split\s*'\[\\\\/\]'\s*\)\s*-contains\s*'\.\.'",
        r"REF\s*-match\s*'\\A\\\.\\\.\?\\z'",
    ),
}

# A `\A`-anchored allowlist over a character class that admits none of the
# hazardous characters. Credited for BLANK, NEWLINE, GLOB, ROOTED and TILDE --
# but never for DOTDOT, because `..` is spelled entirely in permitted
# characters. `^`/`$` is deliberately NOT accepted: in .NET `$` also matches
# before a trailing newline, so that anchoring admits "out.csv\n".
_ALLOWLIST = re.compile(
    r"REF\s*-notmatch\s*'\\A\[(?P<class>[^]]*)\]\+\\z'"
)
_ALLOWLIST_CREDITS = ("BLANK", "NEWLINE", "GLOB", "ROOTED", "TILDE")
# Characters that must NOT appear in an allowlist's class for it to be credited.
_FORBIDDEN_IN_ALLOWLIST = set("*?[]~:/\\ ")


# The `actions/upload-artifact` refs whose BUNDLED `@actions/glob` options have
# been read in the bytes the runner executes, not in the standalone package
# (#1380 AC2). The GLOB class's sufficiency is a fact about this dependency, so
# an unmeasured ref at an artifact-selector site is a finding: the remedy is the
# recipe in this file's docstring, run in the PR that does the bump.
#
# The value is the evidence, kept here rather than in a doc because this is the
# code the fact is load-bearing for. Deleting it is a test failure.
MEASURED_UPLOAD_ARTIFACT_REFS: dict = {
    "v7": (
        "upload-artifact 7.0.2, dist/upload/index.js sha256 c0e58b24 (4,452,820 "
        "bytes), measured 2026-12-01: exactly one `nobrace: true` and one "
        "`noext: true` in the whole bundle, both in the concatenated "
        "@actions/glob/lib/internal-pattern.js minimatchOptions. That bundle "
        "pins @actions/glob ^0.6.1; probed at 0.6.1 with v7's own "
        "getDefaultGlobOptions() (implicitDescendants: true, "
        "excludeHiddenFiles: true), braces and extglobs expand to nothing while "
        "both controls hit, and a `[m]`-class payload still returns a hidden "
        "dot-path file."
    ),
}


# The composite action that encrypts a client-data artifact before upload.
ENCRYPT_ARTIFACT_ACTION = "./.github/actions/encrypt-artifact"


class WorkflowUnreadable(Exception):
    pass


@dataclass(frozen=True)
class Site:
    """One (workflow, job, input) pair reachable raw from an artifact selector."""

    workflow: str
    job: str
    input_name: str
    upload_step: str
    missing: tuple = ()
    # The `actions/upload-artifact` ref this site pins, e.g. "v7". Empty means
    # the `uses:` carried no `@ref` at all, which is itself a finding.
    upload_ref: str = ""

    @property
    def key(self) -> str:
        return f"{self.job}:{self.input_name}"

    def describe(self) -> str:
        miss = ", ".join(self.missing) if self.missing else "none"
        return (
            f"{self.workflow}: job {self.job!r} input {self.input_name!r} is read "
            f"raw by {self.upload_step!r}'s path: — unguarded classes: {miss}"
        )


@dataclass
class Job:
    name: str
    env_map: dict = field(default_factory=dict)
    bodies: list = field(default_factory=list)
    uploads: list = field(default_factory=list)


def workflow_paths() -> list[pathlib.Path]:
    return sorted(WORKFLOW_DIR.glob("*.yml")) + sorted(WORKFLOW_DIR.glob("*.yaml"))


def _on_block(doc: dict) -> dict:
    """`on:` parses to the YAML 1.1 boolean True (the Norway problem)."""
    on = doc.get(True, doc.get("on"))
    return on if isinstance(on, dict) else {}


def dispatch_inputs(doc: dict) -> dict:
    dispatch = _on_block(doc).get("workflow_dispatch") or {}
    if not isinstance(dispatch, dict):
        return {}
    inputs = dispatch.get("inputs") or {}
    return inputs if isinstance(inputs, dict) else {}


def free_text_inputs(doc: dict) -> set:
    """Inputs GitHub does not constrain: `type: string`, or no type at all.

    A `choice` is limited to its options and a `boolean` to two literals, so
    neither can carry a payload. An input whose body is empty parses to None
    rather than to a mapping, which is why the type is read defensively.
    """
    found = set()
    for name, spec in dispatch_inputs(doc).items():
        if spec is None:
            found.add(name)
            continue
        if not isinstance(spec, dict):
            continue
        if spec.get("type", "string") == "string":
            found.add(name)
    return found


def inputs_in(text: str) -> set:
    names = set()
    for match in _EXPRESSION.finditer(text or ""):
        names.update(_INPUT_REF.findall(match.group(1)))
    return names


def collect_job(name: str, job: dict) -> Job:
    """Every `env:` mapping, `run:` body and upload step in one job.

    Job-level `env:` is merged first so a step-level mapping wins, matching how
    Actions resolves them.
    """
    out = Job(name=name)
    job_env = job.get("env")
    if isinstance(job_env, dict):
        out.env_map.update({k: v for k, v in job_env.items() if isinstance(v, str)})
    # Client-data artifacts are encrypted before upload (#1919): the
    # `encrypt-artifact` action reads the newline-delimited pattern list in its
    # `paths:` input and the upload ships only the single `.ffcenc` it writes.
    # So the selector a free-text input reaches is the encrypt step's `paths:`,
    # and it is judged exactly like an upload `path:`. Its glob grammar
    # (Python `glob`, recursive `**`) is a subset of the measured
    # `@actions/glob` options, so every guard class stays sufficient. The ref
    # recorded is the upload's that ships the bundle.
    encrypted: dict = {}
    for step in job.get("steps") or []:
        if not isinstance(step, dict):
            continue
        if step.get("uses") != ENCRYPT_ARTIFACT_ACTION:
            continue
        with_block = step.get("with")
        if isinstance(with_block, dict):
            output = with_block.get("output")
            paths = with_block.get("paths")
            if isinstance(output, str) and isinstance(paths, str):
                encrypted[output.strip()] = (step.get("name") or "encrypt", paths)
    for step in job.get("steps") or []:
        if not isinstance(step, dict):
            continue
        step_env = step.get("env")
        if isinstance(step_env, dict):
            out.env_map.update(
                {k: v for k, v in step_env.items() if isinstance(v, str)}
            )
        run = step.get("run")
        if isinstance(run, str):
            out.bodies.append(run)
        uses = step.get("uses") or ""
        if isinstance(uses, str) and "actions/upload-artifact" in uses:
            with_block = step.get("with")
            if isinstance(with_block, dict):
                path = with_block.get("path")
                if isinstance(path, str):
                    # The ref is carried alongside the selector because the
                    # GLOB class's sufficiency is a property of THIS action
                    # version's bundled globber (#1380 AC2). An unpinned
                    # `uses:` yields "", which `unmeasured_refs` reports.
                    ref = uses.split("@", 1)[1].strip() if "@" in uses else ""
                    if path.strip() in encrypted:
                        enc_name, enc_paths = encrypted[path.strip()]
                        out.uploads.append((enc_name, enc_paths, ref))
                    out.uploads.append((step.get("name") or uses, path, ref))
    return out


def vars_for(job: Job, input_name: str) -> set:
    """Every env var in this job whose value interpolates exactly this input."""
    return {
        var
        for var, expression in job.env_map.items()
        if input_name in inputs_in(expression)
    }


def aliases_for(bodies: list, variables: set) -> set:
    """Local copies of a guarded variable: `$out = $env:IN_OUTPUT_FILE`.

    Without this the checker reports correct code — 801/802 and 218 both test a
    local copy rather than `$env:` directly, and that is the false-positive class
    #1150 names. One level is enough for every shape in the tree; a chain of
    copies is not credited, and that is the safe direction.
    """
    found = set()
    for body in bodies:
        for var in variables:
            for match in re.finditer(
                r"\$([A-Za-z_][A-Za-z0-9_]*)\s*=\s*\$env:" + re.escape(var) + r"\b",
                body,
            ):
                found.add("$" + match.group(1))
    return found


def loop_values(bodies: list, variables: set) -> set:
    """`$value` when a `foreach ($spec in @(…))` spec list reads one of these vars.

    202 and 213 apply the six conditions once, to the loop variable, over a spec
    list of (name, value) pairs. Crediting `$value` for a variable that does NOT
    appear in the spec list would be the copy-paste bug that shape exists to
    prevent, so the list is read rather than assumed.
    """
    found = set()
    for body in bodies:
        for match in re.finditer(r"foreach\s*\(\s*\$(\w+)\s+in\s+@\(", body):
            start = match.end()
            depth, end = 1, None
            for i in range(start, len(body)):
                if body[i] == "(":
                    depth += 1
                elif body[i] == ")":
                    depth -= 1
                    if depth == 0:
                        end = i
                        break
            if end is None:
                continue
            spec_list = body[start:end]
            for var in variables:
                if f"$env:{var}" in spec_list:
                    # The value the loop body reads. `Value = …` is the shipped
                    # spelling; the loop variable itself is credited too, since
                    # `$spec.Value` is equivalent.
                    found.add("$value")
                    found.add(f"${match.group(1)}.Value")
    return found


def _refs(variables: set, extra: set) -> list:
    refs = [f"$env:{v}" for v in sorted(variables)] + sorted(extra)
    return refs


def satisfied_classes(bodies: list, refs: list) -> set:
    """Which hazard classes are covered for any of these value references."""
    if not refs:
        return set()
    ref_alt = "(?:" + "|".join(re.escape(r) for r in refs) + ")"
    blob = "\n".join(bodies)
    # `re.DOTALL` for the ROOTED lookahead, which spans the rest of a condition.
    covered = set()
    for cls, spellings in _SPELLINGS.items():
        for spelling in spellings:
            if re.search(spelling.replace("REF", ref_alt), blob, re.DOTALL):
                covered.add(cls)
                break
    for match in re.finditer(_ALLOWLIST.pattern.replace("REF", ref_alt), blob):
        klass = match.group("class")
        # An allowlist is credited only when its class admits none of the
        # hazardous characters. `-` and `.` are ordinary members here; the
        # forbidden set is what would let a payload through.
        if not (_FORBIDDEN_IN_ALLOWLIST & set(klass)):
            covered.update(_ALLOWLIST_CREDITS)
    return covered


def _jobs_with_free_text(paths, unreadable):
    """Yield (path, free_text, job_name, Job) for every job worth examining.

    Shared by `scan` and `artifact_action_refs` so the two answers -- which
    sites are unguarded, and which action version their selector runs under --
    come out of ONE extractor and cannot disagree about which sites exist. Each
    caller drives it separately, so the tree really is parsed twice (which is
    why `main` unions the two `unreadable` lists rather than reading one); what
    is shared is the code path, not the walk. `unreadable` is appended to in
    place: a workflow that will not parse is a finding for both callers, never a
    skip.

    `paths is None` means "the whole tree"; an explicitly EMPTY `paths` means
    the caller selected nothing and must get nothing. Testing it for falsiness
    conflates the two, and the result is not a safe default here: an empty
    census makes `unmeasured_refs` return no findings, which is exactly the
    vacuous pass `artifact_action_refs` exists to make impossible (L302 -- a
    check that silently measured the wrong file set and printed a clean pass).
    """
    for path in workflow_paths() if paths is None else paths:
        try:
            doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        except Exception as exc:  # a parse failure is a finding, never a skip
            unreadable.append(f"{path.name}: {exc}")
            continue
        if not isinstance(doc, dict):
            unreadable.append(f"{path.name}: top level is not a mapping")
            continue
        free_text = free_text_inputs(doc)
        if not free_text:
            continue
        jobs = doc.get("jobs")
        if not isinstance(jobs, dict):
            continue
        for job_name, job in jobs.items():
            if not isinstance(job, dict):
                continue
            yield path, free_text, job_name, collect_job(job_name, job)


def scan(paths=None) -> tuple[list, list]:
    """(sites, unreadable). Every site carries the classes it is MISSING."""
    sites: list[Site] = []
    unreadable: list[str] = []
    for path, free_text, job_name, collected in _jobs_with_free_text(
        paths, unreadable
    ):
        for step_name, path_value, upload_ref in collected.uploads:
            for input_name in sorted(inputs_in(path_value) & free_text):
                variables = vars_for(collected, input_name)
                extra = aliases_for(collected.bodies, variables) | loop_values(
                    collected.bodies, variables
                )
                covered = satisfied_classes(
                    collected.bodies, _refs(variables, extra)
                )
                missing = tuple(c for c in CLASSES if c not in covered)
                if missing:
                    sites.append(
                        Site(
                            workflow=path.name,
                            job=job_name,
                            input_name=input_name,
                            upload_step=step_name,
                            missing=missing,
                            upload_ref=upload_ref,
                        )
                    )
    return sites, unreadable


def artifact_action_refs(paths=None) -> tuple[dict, list]:
    """(ref -> sorted site descriptions, unreadable), over EVERY site.

    `scan` returns only the sites that are missing a guard class, so it cannot
    answer this: with the freeze empty the normal result is an empty list, and a
    ref check over it would pass vacuously on a tree whose every site had just
    been bumped to an unmeasured action version.
    """
    refs: dict = {}
    unreadable: list[str] = []
    for path, free_text, job_name, collected in _jobs_with_free_text(
        paths, unreadable
    ):
        for step_name, path_value, upload_ref in collected.uploads:
            if not (inputs_in(path_value) & free_text):
                continue
            refs.setdefault(upload_ref, []).append(
                f"{path.name}: job {job_name!r} step {step_name!r}"
            )
    return {ref: sorted(set(sites)) for ref, sites in refs.items()}, unreadable


def unmeasured_refs(refs: dict, measured: dict | None = None) -> list:
    """Findings for artifact-selector sites on an unmeasured action version."""
    known = MEASURED_UPLOAD_ARTIFACT_REFS if measured is None else measured
    out: list[str] = []
    for ref, sites in sorted(refs.items()):
        if ref in known:
            continue
        label = f"@{ref}" if ref else " (no @ref at all — unpinned)"
        out.append(
            f"actions/upload-artifact{label} reads a free-text input in its "
            f"path: at {len(sites)} site(s), and that ref's bundled "
            f"@actions/glob options have not been measured — "
            f"{', '.join(sites)}"
        )
    return out


# The freeze. Each entry is an OPEN #1080 burn-down lane: the input is still
# interpolated into the `run:` body, so `check-workflow-input-interpolation.py`
# already reports it and the artifact-path guards belong in the PR that lands
# that lane. Removing a workflow from `KNOWN_UNGUARDED` there without adding the
# guard set here is exactly what #1422 found, so an entry must leave BOTH freezes
# at once.
#
# An entry is an explicit, reasoned exception, not the normal state. Adding one
# for a NEW workflow means writing down why the value cannot be constrained.
# EMPTY, as of #1080 lane 27. The five entries this freeze shipped with -- 214,
# 215, 216, 217 and 220, the WHMCS read-only metrics family -- were burned down
# together and each carries the full six conditions, so every artifact-path site
# in the tree is now guarded. That is the coupling working as designed: those
# five could not leave `check-workflow-input-interpolation.py`'s freeze without
# leaving this one in the same PR.
#
# An empty freeze is the strongest state this checker has, and also its most
# fragile: from here, ANY new free-text input reaching an `upload-artifact`
# `path:` is a finding on its first commit. That is the intent. Re-populating it
# means writing down why a value cannot be constrained, not restoring a
# convenience.
KNOWN_UNGUARDED: dict = {}


def current_map(sites: list) -> dict:
    out: dict = {}
    for site in sites:
        out.setdefault(site.workflow, []).append(site.key)
    return {k: sorted(v) for k, v in out.items()}


def compare(current: dict, known: dict | None = None) -> tuple[list, list]:
    """(new_instances, stale_entries) between the tree and the freeze."""
    known = KNOWN_UNGUARDED if known is None else known
    new: list[str] = []
    stale: list[str] = []
    for workflow, keys in sorted(current.items()):
        if workflow not in known:
            new.append(f"{workflow}: NOT in KNOWN_UNGUARDED — {', '.join(keys)}")
            continue
        added = sorted(set(keys) - set(known[workflow]))
        if added:
            new.append(
                f"{workflow}: new unguarded site(s) not in KNOWN_UNGUARDED — "
                f"{', '.join(added)}"
            )
    for workflow, keys in sorted(known.items()):
        if not (WORKFLOW_DIR / workflow).exists():
            stale.append(
                f"{workflow}: listed in KNOWN_UNGUARDED but the file does not exist"
            )
            continue
        if workflow not in current:
            stale.append(
                f"{workflow}: listed in KNOWN_UNGUARDED but nothing is unguarded "
                f"any more — remove the entry in the PR that guarded it"
            )
            continue
        removed = sorted(set(keys) - set(current[workflow]))
        if removed:
            stale.append(
                f"{workflow}: KNOWN_UNGUARDED still lists {', '.join(removed)}, "
                f"which is now guarded — remove it"
            )
    return new, stale


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--json", action="store_true", help="machine-readable output"
    )
    args = parser.parse_args()

    sites, unreadable = scan()
    current = current_map(sites)
    new, stale = compare(current)
    refs, ref_unreadable = artifact_action_refs()
    unmeasured = unmeasured_refs(refs)
    # Both walks report the same unreadable workflows; union rather than assume.
    unreadable = sorted(set(unreadable) | set(ref_unreadable))

    if args.json:
        print(
            json.dumps(
                {
                    "sites": [
                        {
                            "workflow": s.workflow,
                            "job": s.job,
                            "input": s.input_name,
                            "upload_step": s.upload_step,
                            "missing": list(s.missing),
                        }
                        for s in sites
                    ],
                    "unreadable": unreadable,
                    "new": new,
                    "stale": stale,
                    "upload_artifact_refs": refs,
                    "unmeasured_refs": unmeasured,
                },
                indent=2,
            )
        )
        return 1 if (new or stale or unmeasured or unreadable) else 0

    print(
        "Artifact-selector guard audit: a free-text dispatch input read raw by an\n"
        "`actions/upload-artifact` path: must be constrained against all six hazard\n"
        f"classes ({', '.join(CLASSES)}).\n"
    )
    if unreadable:
        print("::error::workflows that would not parse (a finding, not a skip):")
        for line in unreadable:
            print(f"  {line}")
        print()
    for site in sites:
        frozen = site.key in KNOWN_UNGUARDED.get(site.workflow, [])
        mark = "frozen" if frozen else "NEW"
        print(f"  [{mark}] {site.describe()}")
    if not sites:
        print("  no unguarded sites at all")
    print()
    if new:
        print(f"::error::new unguarded artifact-selector site(s): {len(new)}")
        for line in new:
            print(f"  {line}")
        print(
            "\nEach must either carry the six guard conditions (see\n"
            "201/202/203/208/213/218 for the inline and loop shapes, 601 for the\n"
            "allowlist shape) or be added to KNOWN_UNGUARDED with a reason."
        )
        print()
    if stale:
        print(f"::error::stale KNOWN_UNGUARDED entries: {len(stale)}")
        for line in stale:
            print(f"  {line}")
        print()
    if unmeasured:
        print(
            f"::error::artifact-selector site(s) on an unmeasured "
            f"actions/upload-artifact ref: {len(unmeasured)}"
        )
        for line in unmeasured:
            print(f"  {line}")
        print(
            "\nThe GLOB class stops at `* ? [ ]` because the globber reading\n"
            "`path:` has brace expansion and extglobs disabled, which is a fact\n"
            "about the action's BUNDLED @actions/glob and not about this tree\n"
            "(#1380 AC2). Re-measure it for the new ref with the recipe in this\n"
            "file's docstring, then add the ref to MEASURED_UPLOAD_ARTIFACT_REFS\n"
            "with the numbers, in the PR that does the bump.\n"
            f"Measured refs: {', '.join(sorted(MEASURED_UPLOAD_ARTIFACT_REFS))}"
        )
        print()
    if new or stale or unmeasured or unreadable:
        return 1
    print(
        "OK: the unguarded set is exactly the frozen one, and every\n"
        "artifact-selector site runs a measured actions/upload-artifact ref "
        f"({', '.join(sorted(refs))})."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
