"""A whole-module `shutil.which` gate turns "could not run" into "everything passed".

WHAT THIS MODULE IS ABOUT
    A test module that requires ALL of its external tools up front and then
    `sys.exit(0)` does not report that it was unable to run. It reports that it
    ran and found nothing wrong. `run_all.py` counts it as a module with no
    failures, CI is green, and every static assertion the module carries --
    the ones that need no tool at all -- silently asserted nothing.

    This is the same shape `CLAUDE.md` already records for `assert rc != 0`:
    a harness that cannot start is indistinguishable from a system under test
    correctly rejecting a payload. It matters more here than elsewhere because
    the review method in this repo IS "run the guard and read its output"
    (AGENTS.md, "Reviewing a guard: reintroduce the defect it claims to
    catch"). A module that cannot fail is decoration, and a module that skips
    wholesale cannot fail.

    Measured on `main` 2026-08-12, ten modules carry the all-or-nothing form.
    Between them **32 cases make no subprocess call whatsoever** and are
    therefore masked by a gate on a tool they never touch:

        module                                  cases  toolless
        test_103_enforce_standard_wiring.py        14      7
        test_110_zone_create_wiring.py             12      4
        test_112_bulk_replace_wiring.py             7      1
        test_228_fraud_review.py                    8      0
        test_301_preflight_wiring.py                9      4
        test_303_domain_dkim_wiring.py             11      5
        test_304_dkim_wiring.py                    12      5
        test_306_uncaptured_comms_wiring.py        12      5
        test_704_analytics_wire_validation.py      10      1
        test_720_owner_parse.py                     3      0

    #1182's survey named nine of these; `test_306_uncaptured_comms_wiring.py`
    has the identical shape and was missed. That is the argument for a guard
    rather than a list -- the shape is easy to add and easy to overlook.

    The table is the 2026-08-12 baseline, and the burn-down it froze is now
    finished. 103 was rescoped first (#1195); the seven modules carrying
    measured debt -- 110, 112, 301, 303, 304, 306 and 704 -- were rescoped
    together, releasing all 25 remaining masked cases, and their allowlist
    entries were deleted. Only 228 and 720 remain, and both record 0.

    A rescoped module states a `NEEDS_<TOOL>` roster and gates per case. Two
    checks below hold those rosters to the same standard as the allowlist they
    replaced, and it is worth being exact about which two, because a third was
    written and withdrawn:

      - a roster name that matches no test in its module is a finding, the
        allowlist's own stale-entry failure one level down;
      - each rescoped module is RUN with its tool hidden, and must not print
        `SKIP all`, must exit 0, and must skip exactly its roster.

    The withdrawn one asserted statically that a roster never gates a case
    spawning nothing. That is unsound -- see
    `test_every_rescoped_module_still_runs_without_its_tool` for the module it
    falsely accused and why `toolless_cases` cannot answer the question.

WHY THE GATE IS INVISIBLE TO THE HARNESS THAT SHOULD CATCH IT
    `run_all.py` carries `WHOLE_MODULE_SKIP = "all"`, which stands its roster
    check down for any run that prints `  SKIP all`. That accommodation is
    correct on its own terms -- it stops a legitimate whole-module skip being
    reported as a truncated roster -- but it is also the reason nothing
    downstream can see the difference between "this module had nothing it
    could run" and "this module had ten static cases and ran none of them".
    The distinction has to be made here, at the shape.

WHAT COUNTS AS A FINDING
    A module whose `if __name__ == "__main__":` block can reach an
    unconditional `sys.exit(0)` from a `shutil.which(...)` gate placed BEFORE
    the loop that runs its tests. Read with `ast`, never a regex: the idiom
    varies already (`if shutil.which("pwsh") is None:` in eight modules, a
    `missing = [...]` comprehension in 103), and a source scan cannot tell a
    gate from the same text inside a string literal --
    `test_run_all_roster.py` embeds whole fixture modules as string constants
    and would be a false positive for any grep. `run_all.py:declared_tests`
    makes the same choice for the same reason (L48).

THE ALLOWLIST IS A FROZEN LEDGER, NOT A MUTE EXEMPTION
    An entry states a reason AND the number of its cases that spawn no
    subprocess at all. That count is asserted exactly, the shape #825 and
    #1080 use: rescope a module and its count moves, so the entry must be
    updated or removed and the burn-down cannot leave the list lying. An
    entry recording 0 is a genuine exemption -- every case shells out, there
    is nothing to rescue. An entry recording more than 0 is a debt with a
    number on it.

    "Spawns no subprocess" is a LOWER bound on what could run without the
    tool, and it errs in the honest direction: a case that spawns nothing
    provably does not need the gated tool, while a case that spawns something
    may still be spawning `git` or `python3` rather than `pwsh`. So the real
    debt is at least the number recorded, never less.

Refs #1182.
"""

from __future__ import annotations

import ast
import pathlib
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_report import harden_report_streams

HERE = pathlib.Path(__file__).resolve().parent

# Attribute names that start a child process. `os.system` / `os.popen` are
# included for durability rather than because anything here uses them -- the
# survey above found only `subprocess.*` on `main`.
SPAWN_ATTRS = frozenset(
    {"run", "Popen", "check_output", "check_call", "call", "system", "popen"}
)


class Exemption:
    """One allowlist entry: why the whole-module gate is tolerated, and the debt.

    `toolless_cases` is the number of the module's top-level `def test_*`
    functions that reach no subprocess call, transitively through the module's
    own helpers. Asserted exactly by
    `test_allowlisted_modules_still_carry_the_debt_they_recorded`.
    """

    def __init__(self, toolless_cases: int, reason: str):
        self.toolless_cases = toolless_cases
        self.reason = reason


# #1182's burn-down is complete: the seven modules that carried measured debt
# were rescoped and their entries deleted, which is what an entry is FOR --
# `test_allowlist_carries_no_stale_entry` fails the moment a rescope lands and
# leaves its exemption behind. What remains is the two genuine cases, where
# every test really does shell out and there is no static assertion to rescue.
# `test_no_new_debt_is_frozen_into_the_allowlist` keeps it that way: a NEW
# entry may record 0, never a debt -- a module with static cases to rescue gets
# rescoped, not frozen.
ALLOWLIST: dict[str, Exemption] = {
    "test_228_fraud_review.py": Exemption(
        0,
        "Genuine: all 8 cases execute the step body under pwsh. There is no "
        "static case to rescue, so the whole-module gate says exactly what is "
        "true. Re-check the count if a YAML-only case is ever added.",
    ),
    "test_704_analytics_wire_templates.py": Exemption(
        0,
        "Genuine: all 3 cases run scripts/analytics-wire.ps1 under pwsh against "
        "a fixture of each template's analytics-config shape. Nothing to rescope.",
    ),
    "test_701_apply_website_template.py": Exemption(
        0,
        "Genuine: all 18 cases run scripts/Apply-WebsiteReactTemplate.ps1 under "
        "pwsh against a fixture repo. Nothing to rescope; re-check the count if "
        "a static case is ever added.",
    ),
    "test_720_owner_parse.py": Exemption(
        0,
        "Genuine: all 3 cases run the owner-parsing body under pwsh. Nothing "
        "to rescope.",
    ),
}


# --------------------------------------------------------------------------
# Detection
# --------------------------------------------------------------------------


def _is_dunder_main(node: ast.stmt) -> bool:
    """True for `if __name__ == "__main__":`."""
    if not isinstance(node, ast.If):
        return False
    test = node.test
    if not isinstance(test, ast.Compare) or len(test.ops) != 1:
        return False
    if not isinstance(test.ops[0], ast.Eq):
        return False
    left, right = test.left, test.comparators[0]
    names = {
        n.id for n in (left, right) if isinstance(n, ast.Name)
    }
    consts = {
        c.value for c in (left, right) if isinstance(c, ast.Constant)
    }
    return "__name__" in names and "__main__" in consts


class WhichBindings:
    """The local names that resolve to `shutil` / `shutil.which` in one module.

    Matching `.which(...)` on the ATTRIBUTE NAME alone -- which this file did
    until #1205 -- makes the detector fire on any unrelated API that happens to
    expose a `which` method (`resolver.which()`, `db.which(...)`). Matching only
    the literal text `shutil.which` instead would be worse: it drops
    `import shutil as sh`, and a false negative here is the exact failure this
    module exists to prevent -- a whole-module gate that goes unflagged and
    masks every static case behind it.

    So resolve the binding rather than the spelling, the same transitive shape
    `toolless_cases.spawns()` already uses for subprocess calls.
    """

    def __init__(self, modules: frozenset[str], direct: frozenset[str]):
        self.modules = modules  # names bound to the `shutil` MODULE
        self.direct = direct  # names bound to `shutil.which` ITSELF


def which_bindings(tree: ast.AST) -> WhichBindings:
    """Resolve `shutil` / `shutil.which` to the local names this module gave them.

    Walked at any depth, not just module top level: an `import shutil` inside
    the helper that carries the gate binds the name just as effectively, and
    missing it would be a false negative.
    """
    modules: set[str] = set()
    direct: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "shutil":
                    modules.add(alias.asname or "shutil")
                elif alias.name.startswith("shutil.") and alias.asname is None:
                    # `import shutil.x` binds the top package name too.
                    modules.add("shutil")
        elif isinstance(node, ast.ImportFrom):
            if node.module != "shutil" or node.level:
                continue
            for alias in node.names:
                if alias.name == "which":
                    direct.add(alias.asname or "which")
    return WhichBindings(frozenset(modules), frozenset(direct))


def _references_which(node: ast.AST, bindings: WhichBindings) -> bool:
    """True if the subtree calls `shutil.which` under any of its local names.

    `bindings` comes from `which_bindings(tree)` for the module the subtree
    belongs to. A `which` that the module never imported from `shutil` is
    somebody else's method, not this gate.
    """
    for child in ast.walk(node):
        if not isinstance(child, ast.Call):
            continue
        func = child.func
        if isinstance(func, ast.Attribute) and func.attr == "which":
            if isinstance(func.value, ast.Name) and func.value.id in bindings.modules:
                return True
        elif isinstance(func, ast.Name) and func.id in bindings.direct:
            return True
    return False


def _exits_zero(body: list[ast.stmt]) -> bool:
    """True if this block unconditionally exits with status 0.

    `sys.exit(0)`, a bare `sys.exit()`, `sys.exit(None)`, `raise SystemExit(0)`
    and `os._exit(0)` all qualify. `sys.exit(1 if failures else 0)` does
    NOT -- that is the normal end of a runner, and matching it would flag every
    module in the directory.
    """
    for node in ast.walk(ast.Module(body=body, type_ignores=[])):
        call = None
        if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call):
            call = node.exc
        elif isinstance(node, ast.Call):
            call = node
        if call is None:
            continue
        func = call.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
        if name not in ("exit", "SystemExit", "_exit"):
            continue
        if not call.args:
            return True
        if len(call.args) == 1 and isinstance(call.args[0], ast.Constant):
            if call.args[0].value in (0, None):
                return True
    return False


def whole_module_tool_gate(tree: ast.Module) -> ast.If | None:
    """The `if <tool missing>: sys.exit(0)` that skips the module, or None.

    What makes a gate whole-module is that it EXITS THE PROCESS, not where it
    sits. A per-case gate -- `test_1146`'s `NEEDS_PWSH` set, `test_741`'s
    `if not shutil.which("npm")` -- bails with `continue` or `return` so the
    rest of the module still runs, and so is never flagged.

    Position is deliberately not used. An earlier form of this function only
    looked at top-level `ast.If` nodes in the main block appearing before the
    first loop, which five rewrites of the same gate walked straight through:
    a `missing` list built by an explicit `for` instead of a comprehension
    (the loop moved the window), a gate in a helper, a gate at module top
    level, a gate wrapped in `try:`, and `os._exit(0)`. Each still skipped
    every case; only the spelling differed. Matching on the exit is what makes
    the check about the behaviour rather than about one idiom.
    """
    funcs = {
        n.name: n
        for n in tree.body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    bindings = which_bindings(tree)

    def gate_in(nodes: list[ast.stmt], seen: frozenset[str]) -> ast.If | None:
        """A tool-conditioned exit-zero anywhere in these statements."""
        # Names bound from an expression that consults `shutil.which` -- 103's
        # `missing = [t for t in (...) if shutil.which(t) is None]`, whose `if`
        # then tests the NAME and never mentions `which` at all. Collected at
        # any depth, so a name bound inside a `for` or `try` still counts.
        tool_names: set[str] = set()
        for stmt in nodes:
            for node in ast.walk(stmt):
                if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
                    if not _references_which(node.value, bindings):
                        continue
                    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                    for target in targets:
                        if isinstance(target, ast.Name):
                            tool_names.add(target.id)
                elif isinstance(node, ast.AugAssign) and _references_which(node.value, bindings):
                    if isinstance(node.target, ast.Name):
                        tool_names.add(node.target.id)
            # 103's comprehension written as an explicit loop:
            # `for t in (...): if shutil.which(t) is None: missing.append(t)`.
            # The name is never the target of an assignment, so the pass above
            # cannot see it -- it is MUTATED inside a block that consults
            # `which`. Which of the two an author types is a coin flip, and
            # the gate that follows is identical.
            if _references_which(stmt, bindings):
                for node in ast.walk(stmt):
                    if not isinstance(node, ast.Call):
                        continue
                    func = node.func
                    if not isinstance(func, ast.Attribute):
                        continue
                    if func.attr not in ("append", "add", "extend", "update"):
                        continue
                    if isinstance(func.value, ast.Name):
                        tool_names.add(func.value.id)

        for stmt in nodes:
            for node in ast.walk(stmt):
                if isinstance(node, ast.If):
                    mentions_tool = _references_which(node.test, bindings) or any(
                        isinstance(n, ast.Name) and n.id in tool_names
                        for n in ast.walk(node.test)
                    )
                    if mentions_tool and _exits_zero(node.body):
                        return node
                # The gate may live in a helper the main block calls --
                # `_require_tools()`. Resolve through the module's own
                # top-level functions, as `toolless_cases` already does for
                # spawning.
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                    name = node.func.id
                    if name in funcs and name not in seen:
                        found = gate_in(funcs[name].body, seen | {name})
                        if found is not None:
                            return found
        return None

    # Module top level, excluding function bodies (whose `which` calls are the
    # correct per-case pattern) -- a gate placed here skips the module just as
    # thoroughly as one inside `if __name__ == "__main__":`.
    top_level = [
        n
        for n in tree.body
        if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        and not _is_dunder_main(n)
    ]
    found = gate_in(top_level, frozenset())
    if found is not None:
        return found

    for node in tree.body:
        if not _is_dunder_main(node):
            continue
        found = gate_in(node.body, frozenset())
        if found is not None:
            return found
    return None


def toolless_cases(tree: ast.Module) -> list[str]:
    """Top-level `test_*` functions that reach no subprocess call.

    Transitive through the module's own top-level helpers, which is where the
    spawning actually lives (`_run_pwsh`, `_run_github_script`). A case that
    spawns nothing provably does not need the gated tool; see the module
    docstring on why this is a lower bound and why that is the safe direction.
    """
    funcs = {
        n.name: n
        for n in tree.body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
    }

    def spawns(name: str, seen: frozenset[str] = frozenset()) -> bool:
        node = funcs.get(name)
        if node is None:
            return False
        for child in ast.walk(node):
            if not isinstance(child, ast.Call):
                continue
            func = child.func
            if isinstance(func, ast.Attribute) and func.attr in SPAWN_ATTRS:
                if isinstance(func.value, ast.Name) and func.value.id in ("subprocess", "os"):
                    return True
            if isinstance(func, ast.Name) and func.id in funcs and func.id not in seen:
                if spawns(func.id, seen | {func.id}):
                    return True
        return False

    return [name for name in sorted(funcs) if name.startswith("test_") and not spawns(name)]


def scan(directory: pathlib.Path) -> tuple[dict[str, list[str]], list[str]]:
    """(modules with a whole-module gate -> their toolless cases, parse errors).

    Fails closed: a module that will not parse is returned as an error, never
    skipped. A guard that quietly ignores what it cannot read reports a clean
    tree for a directory it never examined -- the very failure this module is
    about, one level up.
    """
    gated: dict[str, list[str]] = {}
    errors: list[str] = []
    # This module is NOT excluded from its own scan. An unexplained exemption is
    # the thing this file is about, and a guard that declines to police itself
    # has one by construction.
    for path in sorted(directory.glob("test_*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (SyntaxError, ValueError, OSError) as exc:
            errors.append(f"{path.name}: cannot be parsed, so its gate cannot be ruled out ({exc})")
            continue
        if whole_module_tool_gate(tree) is not None:
            gated[path.name] = toolless_cases(tree)
    return gated, errors


# --------------------------------------------------------------------------
# The repo scan
# --------------------------------------------------------------------------


def test_no_unallowlisted_module_skips_itself_wholesale():
    gated, errors = scan(HERE)
    assert not errors, "modules the guard could not read: " + "; ".join(errors)
    unlisted = {name: cases for name, cases in gated.items() if name not in ALLOWLIST}
    assert not unlisted, (
        "these modules exit 0 from a `shutil.which` gate before running any "
        "test, so on a host without the tool they report green having asserted "
        "nothing: "
        + "; ".join(
            f"{name} ({len(cases)} of its cases spawn no subprocess at all and "
            f"are masked for no reason)"
            for name, cases in sorted(unlisted.items())
        )
        + ". Scope the gate to the cases that need the tool (see "
        "`test_1146_empty_input_argument_binding.py`'s NEEDS_PWSH set, or "
        "`test_103_enforce_standard_wiring.py`), or add an ALLOWLIST entry "
        "stating why every case genuinely needs it."
    )


def test_allowlist_carries_no_stale_entry():
    gated, errors = scan(HERE)
    assert not errors, "modules the guard could not read: " + "; ".join(errors)
    stale = sorted(set(ALLOWLIST) - set(gated))
    assert not stale, (
        f"ALLOWLIST entries that no longer match anything: {stale}. Either the "
        f"module was rescoped -- in which case delete the entry, that is the "
        f"burn-down working -- or it was renamed or removed. An exemption that "
        f"outlives its subject is how a list stops describing the repo."
    )


def test_allowlisted_modules_still_carry_the_debt_they_recorded():
    gated, _ = scan(HERE)
    drifted = []
    for name, exemption in sorted(ALLOWLIST.items()):
        if name not in gated:
            continue  # reported by the stale-entry test
        actual = len(gated[name])
        if actual != exemption.toolless_cases:
            drifted.append(
                f"{name}: recorded {exemption.toolless_cases} toolless cases, "
                f"measured {actual}"
            )
    assert not drifted, (
        "ALLOWLIST counts are out of date: "
        + "; ".join(drifted)
        + ". The count is asserted exactly so the burn-down cannot leave the "
        "list lying: if a case was rescoped the entry should be updated or "
        "removed, and if a NEW toolless case was added to a gated module the "
        "debt just grew and should be visible."
    )


def test_every_allowlist_entry_states_a_reason():
    unexplained = sorted(
        name for name, e in ALLOWLIST.items() if not e.reason.strip()
    )
    assert not unexplained, (
        f"ALLOWLIST entries with no stated reason: {unexplained}. An exemption "
        f"that cannot say why it exists is the one nobody re-examines."
    )


def test_the_genuine_exemptions_really_have_nothing_to_run():
    """0 recorded must MEAN 0 -- otherwise "genuine" is just an unchecked word."""
    gated, _ = scan(HERE)
    wrong = []
    for name, exemption in sorted(ALLOWLIST.items()):
        if exemption.toolless_cases != 0 or name not in gated:
            continue
        if gated[name]:
            wrong.append(f"{name} -> {gated[name]}")
    assert not wrong, (
        "entries recorded as having nothing to rescue in fact have toolless "
        "cases: " + "; ".join(wrong)
    )


def needs_sets(tree: ast.Module) -> dict[str, list[str]]:
    """`NEEDS_<TOOL> = {...}` rosters at module level -> the case names in them.

    The house shape for a per-case gate, used by `test_1146`, the rescoped 103
    and the seven modules #1182's burn-down rescoped. Read as a set literal of
    string constants; a roster built some other way is simply not seen, which
    is the safe direction -- this reader adds checks, it is not what forces a
    module to have a roster (`test_no_unallowlisted_module_skips_itself_wholesale`
    does that).
    """
    rosters: dict[str, list[str]] = {}
    for node in tree.body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target = node.targets[0]
        if not isinstance(target, ast.Name) or not target.id.startswith("NEEDS_"):
            continue
        value = node.value
        if isinstance(value, ast.Call) and isinstance(value.func, ast.Name):
            if value.func.id in ("set", "frozenset") and len(value.args) == 1:
                value = value.args[0]
        if not isinstance(value, (ast.Set, ast.List, ast.Tuple)):
            continue
        rosters[target.id] = [
            e.value for e in value.elts
            if isinstance(e, ast.Constant) and isinstance(e.value, str)
        ]
    return rosters


def rescoped_modules(directory: pathlib.Path) -> dict[str, ast.Module]:
    """Modules carrying a `NEEDS_<TOOL>` roster, parsed."""
    found: dict[str, ast.Module] = {}
    for path in sorted(directory.glob("test_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if needs_sets(tree):
            found[path.name] = tree
    return found


def test_a_rescoped_roster_names_tests_that_exist():
    """A stale name in NEEDS_<TOOL> quietly changes what runs.

    Rename a case and its roster entry stops matching, so the case runs on a
    host without the tool and reports a confusing FAIL. Rename it the other way
    -- delete a case and leave the name -- and the roster describes a module
    that no longer exists, which is the ALLOWLIST's own failure mode one level
    down. 103 asserts this for itself at runtime; this asserts it for every
    rescoped module from the outside, including the ones whose roster is only
    ever exercised on a host that lacks the tool.
    """
    stale = []
    for name, tree in sorted(rescoped_modules(HERE).items()):
        declared = {
            n.name for n in tree.body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            and n.name.startswith("test_")
        }
        for roster, cases in sorted(needs_sets(tree).items()):
            unknown = sorted(set(cases) - declared)
            if unknown:
                stale.append(f"{name}:{roster} -> {unknown}")
    assert not stale, (
        "per-case tool rosters naming tests that do not exist: "
        + "; ".join(stale)
        + ". Update the roster beside the rename, or delete the entry with the "
        "case."
    )


_PATH_WITHOUT: dict[str, tuple[str, str]] = {}

# Every farm directory built in this process, so a test can assert they are
# accounted for rather than trusting that they are.
_FARMS: list[pathlib.Path] = []

# In preference order. A farm reproduces PATH minus one program; `entry-drop`
# removes whole directories and is the last resort, legal only for the real
# system PATH (see `path_without`).
_FARM_METHODS = ("symlink-farm", "hardlink-farm", "copy-farm")


def _place(source: pathlib.Path, dest: pathlib.Path, method: str) -> None:
    """Reproduce `source` at `dest` by `method`, raising OSError if it cannot."""
    import os

    if method == "symlink-farm":
        os.symlink(source, dest)
    elif method == "hardlink-farm":
        os.link(source, dest)
    else:
        shutil.copy2(source, dest)


def _build_farm(entries: list[str], tool: str, method: str) -> str:
    """A directory holding every executable on `entries` except `tool`.

    PATH order is preserved by first-match-wins: an earlier entry's `git` keeps
    the name, exactly as it would have when PATH was consulted directly.

    The directory is registered for removal at interpreter exit, and removed
    immediately if this build does not complete. A farm cannot be a
    `TemporaryDirectory` context: the caller hands its path to a CHILD process
    and must outlive the call, and `path_without` caches it for reuse across
    every module gated on the same tool. So the lifetime really is
    process-scoped -- but it is a real directory of up to a few thousand
    links, and a failed candidate leaves one behind on every retry, so
    "process-scoped" must not quietly mean "forever".
    """
    import atexit
    import os

    farm = pathlib.Path(tempfile.mkdtemp(prefix=f"nopath-{tool}-"))
    _FARMS.append(farm)
    atexit.register(shutil.rmtree, farm, True)  # ignore_errors: best effort
    try:
        _fill_farm(farm, entries, tool, method)
    except BaseException:
        # A half-built farm is useless to anyone and the caller is about to try
        # the next method. Drop it now rather than at exit, so a host that
        # falls through symlink -> hardlink -> copy leaves one directory, not
        # three.
        #
        # Nothing in here may raise. An exception from cleanup REPLACES the
        # real failure, and the damage is not only a lost message: the
        # candidate loop in `path_without` catches `(OSError,
        # NotImplementedError)` to try the next method, so a `ValueError` from
        # `list.remove` would escape that loop entirely and take the whole
        # call down instead of falling back to hardlink or copy -- turning a
        # recoverable "symlinks unavailable" into a crash on precisely the
        # host the fallback exists for. Pinned by
        # `test_a_failed_farm_build_reports_its_own_failure`.
        try:
            shutil.rmtree(farm, ignore_errors=True)
            if farm in _FARMS:
                _FARMS.remove(farm)
        except Exception:
            pass  # best effort; the original failure below is what matters
        raise
    return str(farm)


def _fill_farm(farm: pathlib.Path, entries: list[str], tool: str, method: str) -> None:
    """Populate `farm`; see `_build_farm` for the contract."""
    import os

    linked: set[str] = set()
    for entry in entries:
        try:
            names = sorted(os.listdir(entry))
        except OSError:
            continue  # a PATH entry that does not exist is not an error
        for entry_name in names:
            # Compare on the STEM so `pwsh.exe` and `pwsh.cmd` are caught
            # alongside `pwsh`; `shutil.which` would find any of them.
            if pathlib.Path(entry_name).stem.lower() == tool.lower():
                continue
            if entry_name in linked:
                continue
            source = pathlib.Path(entry) / entry_name
            if not source.is_file():
                continue
            _place(source, farm / entry_name, method)
            linked.add(entry_name)


def path_without(tool: str, entries: list[str] | None = None) -> tuple[str, str]:
    """A PATH identical to this process's except that `tool` is unreachable.

    Returns `(path, method)`. Cached per tool when reading the real PATH: the
    farm costs one directory scan and is reused across every module gated on
    that tool. Pass `entries` to scrub a synthetic PATH instead; those results
    are not cached.

    WHY NOT JUST DROP THE PATH ENTRIES THAT CARRY IT
        Because that hides a directory, not a program, and on Linux the two are
        wildly different. `pwsh` on `ubuntu-latest` is `/usr/bin/pwsh`, so
        dropping its entries takes `bash`, `git` and everything else in
        `/usr/bin` with it. The child is then running on a host without
        `/usr/bin`, which is not the thing being measured, and a module whose
        static cases legitimately shell out to `bash` dies with
        `FileNotFoundError: 'bash'` -- measured on #1264, where
        `test_102_domain_add_wiring.py` did exactly that in CI while passing in
        a sandbox whose `pwsh` was absent for real and whose `/usr/bin` was
        therefore never touched.

        Note which way that error points: the module named in the failure had
        nothing wrong with it, and the harness looked like the one thing that
        could not be at fault, because it is the same expression 103's pin had
        been running green in CI for weeks. It survived there only because
        103's static cases happen to spawn nothing.

    SO: A FARM, BY WHATEVER MEANS THE HOST ALLOWS
        One temp directory reproducing every executable reachable on PATH
        except `tool`. Symlinks where they work, hardlinks where they do not
        (Windows without developer mode, same volume), and a copy as the last
        resort -- which is why `entries` callers get a farm on every host: a
        synthetic fixture is two files, so copying is free, and the
        neighbour-preservation property must be provable everywhere rather
        than only where symlinks happen to work.

        For the REAL PATH a copy is not free (`/usr/bin` is hundreds of MB), so
        if no link method works there it falls back to dropping entries. That
        is sound on the host where it lands -- Windows keeps `pwsh` in its own
        `C:/Program Files/PowerShell/7`, co-located with nothing -- and if it
        ever stops being sound, the bystander assertion below fails loudly
        rather than handing back a mangled PATH. The method is returned rather
        than hidden so a failure can say which was used.
    """
    cacheable = entries is None
    if cacheable and tool in _PATH_WITHOUT:
        return _PATH_WITHOUT[tool]

    import os

    if entries is None:
        entries = [e for e in os.environ.get("PATH", "").split(os.pathsep) if e]

    parent = os.pathsep.join(entries)

    # If the tool is not reachable to begin with, the PATH already IS the
    # answer: the child differs from the parent in nothing, which is exactly
    # the "differs in exactly one program" contract with the program count at
    # zero. Building a farm here is not wrong, only pointless -- measured at
    # 1351 links for an absent `pwsh` on the cloud sandbox, in 0.06s, so the
    # cost is negligible and speed is NOT the argument. The argument is that
    # the call site says this case is a no-op and the reader deserves that to
    # be true; a comment describing behaviour the code does not have is the
    # defect this whole file is about, one level down. Pinned by
    # `test_an_absent_tool_is_not_farmed`.
    if shutil.which(tool, path=parent) is None:
        result = (parent, "already-absent")
        if cacheable:
            _PATH_WITHOUT[tool] = result
        return result

    # A copy of the real PATH is prohibitively expensive; a copy of a caller's
    # synthetic fixture is two files. That is the whole difference.
    candidates = _FARM_METHODS if not cacheable else _FARM_METHODS[:-1]

    scrubbed = ""
    method = ""
    for candidate in candidates:
        try:
            scrubbed = _build_farm(entries, tool, candidate)
            method = candidate
            break
        except (OSError, NotImplementedError):
            continue
    if not method:
        assert cacheable, (
            f"no farm method worked for a caller-supplied PATH, and dropping "
            f"entries cannot preserve a co-located neighbour -- so the property "
            f"under test would be unprovable rather than false. tool={tool!r}"
        )
        method = "entry-drop"
        # `shutil.which(..., path=entry)` rather than a literal file test:
        # `which` honours PATHEXT, so this reads `pwsh.exe` on Windows too.
        scrubbed = os.pathsep.join(
            entry for entry in entries if shutil.which(tool, path=entry) is None
        )

    # The control, asserted before any measurement rather than inferred from
    # one. If the scrub does not actually hide the tool, the child runs every
    # case and the caller fails on an empty skip list -- a failure that reads
    # as "the rescope is broken" when the truth is "the harness never removed
    # the tool". Naming it here is the difference between a diagnosis and a
    # hunt.
    assert shutil.which(tool, path=scrubbed) is None, (
        f"PATH scrub failed ({method}): {tool} is still reachable at "
        f"{shutil.which(tool, path=scrubbed)!r}. This cannot measure the "
        f"no-{tool} behaviour it exists to measure -- fix the scrub, do not "
        f"weaken the assertions."
    )
    # The other half of the control, and the one #1264 was missing: the scrub
    # must remove the tool and NOTHING ELSE. Without this the failure surfaces
    # as a FileNotFoundError deep inside whichever module first shells out to
    # a casualty, naming that module rather than this function.
    for bystander in ("bash", "git", "node", "python3", "_bystander"):
        if bystander == tool:
            continue
        if shutil.which(bystander, path=parent) is None:
            continue  # not reachable to begin with, so not a casualty
        assert shutil.which(bystander, path=scrubbed) is not None, (
            f"the {method} scrub for {tool} also removed {bystander}, which is "
            f"reachable on the PATH it was given. The child would be running "
            f"without {bystander} as well, so any failure it reports is about "
            f"the harness, not about the module."
        )

    if not cacheable:
        return scrubbed, method
    _PATH_WITHOUT[tool] = (scrubbed, method)
    return _PATH_WITHOUT[tool]


def _run_with_tool_hidden(
    path: pathlib.Path, tool: str
) -> tuple[str, int, str, str]:
    """Run a test module in a child that cannot see `tool`, and nothing else.

    The measurement #1182 asks for, made rather than inferred from the source.
    Shared by the 103 pin and the fleet check below so the scrub logic -- the
    part that is easy to get subtly wrong and whose failure reads as "the
    rescope is broken" -- exists once.

    Returns `(stdout, returncode, child_path, stderr)`. Both streams, kept
    apart rather than merged: the roster is parsed out of stdout, where a
    stray stderr line carrying `  PASS ` would corrupt the count, while a
    child that dies does so on stderr -- #1264's `FileNotFoundError: 'bash'`
    was invisible in a failure message that quoted only stdout, and had to be
    dug out of the CI log. The PATH comes back too, so a caller can ask what
    was actually reachable rather than assuming.
    """
    import os

    scrubbed, _method = path_without(tool)
    # Inherit the environment and override only PATH: a scrubbed env dict is
    # what #943 spent a fortnight on (CLAUDE.md, "never pass a scrubbed env=").
    env = dict(os.environ)
    env["PATH"] = scrubbed
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        # `-X utf8` rather than an inline `env={**os.environ, ...}`: this call
        # needs a computed `env` for the PATH scrub, and a computed env is one
        # `scripts/check-subprocess-encoding.py` cannot read to prove the pin.
        # The flag pins the child's own output encoding where the scanner (and
        # a reader) can see it. #962.
        [sys.executable, "-X", "utf8", str(path)],
        capture_output=True,
        text=True,
        # Pinned, not inherited: text mode otherwise decodes with
        # locale.getencoding(), which is cp1252 on the Windows host and dies on
        # the first non-ASCII byte a child emits (scripts/check-subprocess-encoding.py).
        encoding="utf-8",
        env=env,
        cwd=str(HERE),
        timeout=600,
    )
    return proc.stdout, proc.returncode, scrubbed, proc.stderr


def test_a_failed_farm_build_reports_its_own_failure():
    """Cleanup must not replace the exception that triggered it.

    `_build_farm` removes its half-built directory and de-registers it when
    the fill fails. If that bookkeeping raises, the real failure is gone --
    and `path_without`'s candidate loop only catches
    `(OSError, NotImplementedError)`, so a stray `ValueError` would escape the
    loop and crash instead of falling through to hardlink or copy. The
    fallback chain is exactly the cross-platform mechanism #1264 added, so
    this would break it on the host it was written for.

    Forces the pathological case rather than arguing it cannot happen: the
    fill clears `_FARMS` (the "list mutated unexpectedly" the finding names)
    and then raises. The original `OSError` must come out.
    """
    global _fill_farm

    original = _fill_farm
    snapshot = list(_FARMS)

    def exploding(farm, entries, tool, method):
        _FARMS.clear()  # the unexpected mutation
        raise OSError("the real failure")

    _fill_farm = exploding
    try:
        try:
            _build_farm([], "faketool", "symlink-farm")
        except OSError as exc:
            assert "the real failure" in str(exc), (
                f"expected the fill's own OSError, got {exc!r}"
            )
        except Exception as exc:
            raise AssertionError(
                f"cleanup masked the real failure with {exc!r} -- and this "
                f"class escapes path_without's candidate loop, so the "
                f"symlink -> hardlink -> copy fallback would never run"
            )
        else:
            raise AssertionError("expected _build_farm to propagate the failure")
    finally:
        _fill_farm = original
        _FARMS[:] = snapshot


def test_an_absent_tool_is_not_farmed():
    """The no-op case must actually be a no-op, because the call site says so.

    `test_every_rescoped_module_still_runs_without_its_tool` carries a comment
    promising that when the host lacks the tool the scrub is a no-op and the
    module's ordinary run IS the measurement. That was false for one commit:
    the farm was built regardless, so the child ran on a rebuilt PATH rather
    than the real one. Harmless in effect and still worth pinning -- an
    untrue comment in this file is the failure it exists to catch, moved into
    the prose.
    """
    import os

    with tempfile.TemporaryDirectory() as tmp:
        entries = [tmp]  # empty directory: nothing is reachable
        scrubbed, method = path_without("faketool", entries=entries)
        assert method == "already-absent", (
            f"a tool that was never reachable should need no farm, got "
            f"method={method!r}"
        )
        assert scrubbed == os.pathsep.join(entries), (
            "the PATH should come back unchanged when there is nothing to hide"
        )


def test_every_farm_this_process_built_is_registered_for_cleanup():
    """A farm outlives its call by design; it must not outlive the process.

    It cannot be a `TemporaryDirectory` context -- the path is handed to a
    child and cached for reuse -- so the lifetime is deliberately
    process-scoped, and the risk is that "process-scoped" silently becomes
    "left on disk". Asserting the registry is non-empty and every entry is a
    farm directory keeps the bookkeeping honest; `atexit` does the removal.
    """
    # Build one, so this does not pass vacuously on a run that farmed nothing.
    with tempfile.TemporaryDirectory() as tmp:
        shared = pathlib.Path(tmp) / "bin"
        shared.mkdir()
        exe = shared / ("faketool.cmd" if sys.platform == "win32" else "faketool")
        exe.write_text("#!/bin/sh\n", encoding="utf-8", newline="")
        exe.chmod(0o755)
        before = len(_FARMS)
        path_without("faketool", entries=[str(shared)])
        assert len(_FARMS) == before + 1, (
            "building a farm must register it for cleanup; an unregistered "
            "farm is a directory nobody will ever remove"
        )
    for farm in _FARMS:
        assert farm.name.startswith("nopath-"), (
            f"the cleanup registry holds something that is not a farm: {farm}"
        )


def test_hiding_a_tool_does_not_hide_its_neighbours():
    """The regression that cost #1264 a CI cycle, pinned on every host.

    The first form of this scrub dropped whole PATH ENTRIES carrying the tool.
    That is indistinguishable from hiding the tool right up until the tool
    shares a directory with something else -- and on `ubuntu-latest` `pwsh` is
    `/usr/bin/pwsh`, so hiding it took `bash` and `git` with it and
    `test_102_domain_add_wiring.py` died with `FileNotFoundError: 'bash'`.

    Why it needs to be synthetic rather than left to the assertion inside
    `path_without`: that assertion can only fire where the tool is REALLY on
    PATH, so on a host with no PowerShell -- the cloud sandbox where this work
    is done -- a revert to the entry-drop form produces an empty scrub, harms
    nothing, and goes unnoticed until CI. Constructing the co-location here
    makes the property hold everywhere, which is the whole argument of the
    issue this file belongs to: a check that cannot run is not a check.
    """
    import os

    with tempfile.TemporaryDirectory() as tmp:
        shared = pathlib.Path(tmp) / "shared-bin"
        shared.mkdir()
        # On Windows `shutil.which` resolves a bare name only through
        # PATHEXT (CPython builds `[cmd + ext for ext in PATHEXT]` and does
        # NOT try the extensionless name), so an extensionless stub is
        # undiscoverable there and the control assertion below would fail
        # on a scrub that is perfectly correct.
        suffix = ".cmd" if sys.platform == "win32" else ""
        for name in ("faketool", "_bystander"):
            exe = shared / (name + suffix)
            exe.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8", newline="")
            exe.chmod(0o755)  # a no-op on Windows, where PATHEXT decides

        entries = [str(shared)]
        parent = os.pathsep.join(entries)
        # The control: both must be reachable before the scrub, or the test
        # proves nothing about what the scrub removed.
        assert shutil.which("faketool", path=parent), "fixture tool not reachable"
        assert shutil.which("_bystander", path=parent), "fixture bystander not reachable"

        scrubbed, method = path_without("faketool", entries=entries)
        assert method != "entry-drop", (
            "a caller-supplied PATH must get a farm on every host -- dropping "
            "entries cannot preserve a co-located neighbour, so this test "
            "would be unprovable rather than passing"
        )

        assert shutil.which("faketool", path=scrubbed) is None, (
            f"the {method} scrub did not hide the tool it was asked to hide"
        )
        assert shutil.which("_bystander", path=scrubbed) is not None, (
            f"the {method} scrub removed `_bystander`, which merely shares a "
            f"directory with the tool. That is #1264's defect: the child ends "
            f"up running without a program nobody asked to remove, and the "
            f"failure surfaces inside whichever module first shells out to it."
        )


def test_every_rescoped_module_still_runs_without_its_tool():
    """The burn-down, measured on every module it touched, not just on 103.

    For each rescoped module and each tool it gates on, hide that tool and run
    the module. Three things must hold: no `SKIP all`, a clean exit, and a skip
    list that is exactly the roster -- so every case the roster does NOT claim
    actually ran and passed.

    This is what a static reading cannot give you. An earlier form of this check
    asserted from the AST that a roster never names a case which spawns nothing,
    on the reasoning that such a case provably cannot need the tool. It fired on
    `test_1150_empty_input_guard.py`, whose roster is correct: that module reaches
    pwsh through `guard.scan()` in a checker it loads with `importlib`, and
    `toolless_cases` only follows the module's OWN top-level helpers. Spawning
    behind an import is invisible to it, so "spawns nothing" is a lower bound on
    what could run, never a proof that the tool is unneeded. Running the module
    settles in one measurement what the AST cannot decide at all.
    """
    failures = []
    for name, tree in sorted(rescoped_modules(HERE).items()):
        rosters = needs_sets(tree)
        declared = {
            n.name
            for n in tree.body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            and n.name.startswith("test_")
        }
        for roster_name, cases in sorted(rosters.items()):
            tool = roster_name[len("NEEDS_") :].lower()
            # When the tool is already absent on this host the scrub is a
            # no-op and the module's ordinary run IS the measurement, so the
            # same call covers both hosts.
            out, rc, child_path, err = _run_with_tool_hidden(HERE / name, tool)
            if "SKIP all" in out:
                failures.append(f"{name} skips wholesale with no {tool}")
                continue
            if rc != 0:
                # stderr first: a child that died says why there, and that is
                # the line a reader needs. stdout is the roster it got through.
                failures.append(
                    f"{name} exited {rc} with no {tool}: "
                    f"stderr={err[-600:]!r} stdout={out[-400:]!r}"
                )
                continue
            skipped = {
                line.split()[1] for line in out.splitlines() if line.startswith("  SKIP ")
            }
            passed = {
                line.split()[1] for line in out.splitlines() if line.startswith("  PASS ")
            }
            # A module may gate on more than one tool (103 and 102 both do),
            # and the child skips every roster whose tool IT cannot see -- not
            # only the one this iteration scrubbed. Ask the child's own PATH
            # rather than this process's: reading the parent's reports a
            # correct module as broken on any host lacking the other tool
            # (this sandbox has no pwsh), and reading the scrubbed roster
            # alone would have masked #1264's real defect instead of fixing
            # it -- with the farm above, the two agree by construction, and
            # asking the child is the spelling that stays true if it stops.
            gone = {
                other[len("NEEDS_") :].lower()
                for other in rosters
                if shutil.which(other[len("NEEDS_") :].lower(), path=child_path) is None
            } | {tool}
            expected_skip = {
                case
                for other, names in rosters.items()
                if other[len("NEEDS_") :].lower() in gone
                for case in names
            } & declared
            if skipped != expected_skip:
                failures.append(
                    f"{name} with no {tool}: skipped {sorted(skipped)}, "
                    f"roster says {sorted(expected_skip)}"
                )
            unrun = declared - skipped - passed
            if unrun:
                failures.append(
                    f"{name} with no {tool}: {sorted(unrun)} neither ran nor skipped"
                )
    assert not failures, (
        "rescoped modules that do not actually run without their tool: "
        + "; ".join(failures)
        + ". A rescope is only worth anything if the cases it freed really "
        "execute on a host that lacks the tool."
    )


def test_no_new_debt_is_frozen_into_the_allowlist():
    """#1182's burn-down is finished; the ratchet is that it stays finished.

    An entry recording 0 is a genuine exemption and stays legal -- a module
    whose every case shells out has nothing to rescue. An entry recording MORE
    than 0 is masked static assertions with a number written beside them, and
    the number is what made the burn-down possible; it is not a licence to add
    the next one. Rescope instead: `test_1146_empty_input_argument_binding.py`
    and the rescoped 103 are the two worked examples.
    """
    debts = sorted(
        f"{name} ({e.toolless_cases})"
        for name, e in ALLOWLIST.items()
        if e.toolless_cases > 0
    )
    assert not debts, (
        "ALLOWLIST entries carrying toolless-case debt: "
        + ", ".join(debts)
        + ". #1182's burn-down cleared all of these; a new one means a module "
        "was frozen rather than rescoped. Give it a NEEDS_<TOOL> roster and "
        "drop the entry."
    )


def test_103_is_rescoped_and_not_allowlisted():
    """The one module #1182 requires actually fixed, pinned so it stays fixed."""
    path = HERE / "test_103_enforce_standard_wiring.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    assert whole_module_tool_gate(tree) is None, (
        "test_103_enforce_standard_wiring.py has regained a whole-module tool "
        "gate. Its 7 static cases pin the #1080 security claim and must run on "
        "a host with no pwsh."
    )
    assert "test_103_enforce_standard_wiring.py" not in ALLOWLIST


# --------------------------------------------------------------------------
# The detector's own behaviour, on synthetic modules
# --------------------------------------------------------------------------

_BAD_MODULE = '''
import shutil
import sys


def test_static():
    assert True


TESTS = [test_static]

if __name__ == "__main__":
    harden_report_streams()
    if shutil.which("pwsh") is None:
        print("  SKIP all (pwsh not installed)")
        sys.exit(0)
    for t in TESTS:
        t()
    sys.exit(0)
'''

_BAD_MODULE_VIA_NAME = '''
import shutil
import sys


def test_static():
    assert True


TESTS = [test_static]

if __name__ == "__main__":
    missing = [t for t in ("pwsh", "node") if shutil.which(t) is None]
    if missing:
        print("  SKIP all")
        sys.exit(0)
    for t in TESTS:
        t()
'''

# Five rewrites of the SAME gate. Each still exits 0 before any case runs, so
# each masks `test_static` exactly as `_BAD_MODULE` does; only the spelling
# differs. They are here because a detector justified as "a detector rather
# than a list" is only worth more than the list if it survives the next
# author's idiom.

_BAD_MODULE_LOOP_BUILT_NAME = '''
import shutil
import sys


def test_static():
    assert True


TESTS = [test_static]

if __name__ == "__main__":
    missing = []
    for tool in ("pwsh", "node"):
        if shutil.which(tool) is None:
            missing.append(tool)
    if missing:
        print("  SKIP all")
        sys.exit(0)
    for t in TESTS:
        t()
'''

_BAD_MODULE_GATE_IN_HELPER = '''
import shutil
import sys


def _require_tools():
    if shutil.which("pwsh") is None:
        print("  SKIP all")
        sys.exit(0)


def test_static():
    assert True


TESTS = [test_static]

if __name__ == "__main__":
    _require_tools()
    for t in TESTS:
        t()
'''

_BAD_MODULE_GATE_AT_TOP_LEVEL = '''
import shutil
import sys

if shutil.which("pwsh") is None:
    print("  SKIP all")
    sys.exit(0)


def test_static():
    assert True


TESTS = [test_static]

if __name__ == "__main__":
    for t in TESTS:
        t()
'''

_BAD_MODULE_GATE_IN_TRY = '''
import shutil
import sys


def test_static():
    assert True


TESTS = [test_static]

if __name__ == "__main__":
    try:
        if shutil.which("pwsh") is None:
            print("  SKIP all")
            sys.exit(0)
    except OSError:
        pass
    for t in TESTS:
        t()
'''

_BAD_MODULE_OS_EXIT = '''
import os
import shutil


def test_static():
    assert True


TESTS = [test_static]

if __name__ == "__main__":
    if shutil.which("pwsh") is None:
        print("  SKIP all")
        os._exit(0)
    for t in TESTS:
        t()
'''


_GOOD_PER_CASE = '''
import shutil
import subprocess
import sys


def test_static():
    assert True


def test_shells_out():
    subprocess.run(["pwsh", "-c", "1"], check=False)


TESTS = [test_static, test_shells_out]
NEEDS_PWSH = {"test_shells_out"}

if __name__ == "__main__":
    have_pwsh = shutil.which("pwsh") is not None
    failures = 0
    for t in TESTS:
        if t.__name__ in NEEDS_PWSH and not have_pwsh:
            print(f"  SKIP {t.__name__} (pwsh not installed)")
            continue
        t()
    sys.exit(1 if failures else 0)
'''

_GOOD_NO_GATE = '''
import sys


def test_static():
    assert True


TESTS = [test_static]

if __name__ == "__main__":
    failures = 0
    for t in TESTS:
        t()
    sys.exit(1 if failures else 0)
'''

# The `test_run_all_roster.py` trap: a module that carries the bad shape inside
# a STRING is not a module that has the bad shape. Any regex-based guard reports
# this; an ast-based one cannot.
_GATE_ONLY_IN_A_STRING = '''
import sys

FIXTURE = """
if __name__ == "__main__":
    if shutil.which("pwsh") is None:
        sys.exit(0)
"""


def test_static():
    assert FIXTURE


TESTS = [test_static]

if __name__ == "__main__":
    for t in TESTS:
        t()
    sys.exit(1 if failures else 0)
'''


def _detect(source: str) -> bool:
    return whole_module_tool_gate(ast.parse(source)) is not None


def test_the_detector_fires_on_the_direct_gate():
    assert _detect(_BAD_MODULE), (
        "the plain `if shutil.which(...) is None: sys.exit(0)` form -- eight of "
        "the ten modules on main -- was not detected"
    )


def test_the_detector_fires_when_the_gate_tests_a_name():
    assert _detect(_BAD_MODULE_VIA_NAME), (
        "103's form, where the `if` tests a name bound from a comprehension "
        "over shutil.which and never mentions `which` itself, was not detected"
    )


def test_the_detector_fires_when_the_name_is_built_by_a_loop():
    assert _detect(_BAD_MODULE_LOOP_BUILT_NAME), (
        "103's `missing` list written as an explicit `for` instead of a "
        "comprehension went undetected. This is the strongest of the five: it "
        "is the same logic as the form directly above, and which one an author "
        "types is a coin flip"
    )


def test_the_detector_fires_when_the_gate_lives_in_a_helper():
    assert _detect(_BAD_MODULE_GATE_IN_HELPER), (
        "a gate moved into `_require_tools()` went undetected -- the module "
        "still exits 0 before any case runs"
    )


def test_the_detector_fires_on_a_gate_at_module_top_level():
    assert _detect(_BAD_MODULE_GATE_AT_TOP_LEVEL), (
        "a gate outside the `__main__` block went undetected; it skips the "
        "module just as thoroughly, and on import as well"
    )


def test_the_detector_fires_on_a_gate_wrapped_in_try():
    assert _detect(_BAD_MODULE_GATE_IN_TRY), (
        "wrapping the gate in `try:` moved it out of the main block's "
        "top-level statements and hid it"
    )


def test_the_detector_fires_on_os_exit():
    assert _detect(_BAD_MODULE_OS_EXIT), (
        "`os._exit(0)` ends the process exactly as `sys.exit(0)` does, and was "
        "not in the recognised name set"
    )

def test_the_detector_ignores_a_per_case_gate():
    assert not _detect(_GOOD_PER_CASE), (
        "the CORRECT pattern was flagged. A guard that cannot tell the fix "
        "from the defect makes the fix unlandable."
    )


def test_the_detector_ignores_a_module_with_no_gate():
    assert not _detect(_GOOD_NO_GATE)


# --------------------------------------------------------------------------
# #1205: `which` is resolved from the module's imports, not matched by name
#
# The six rows below are the probe from #1205, each as its own case. Three were
# false positives before the binding resolution landed -- `_references_which`
# returned True for ANY attribute call named `which`. Row 3 is why the obvious
# narrowing (match the literal text `shutil.which`) is the wrong fix: it would
# trade three theoretical false positives for one real false NEGATIVE, and a
# false negative here is the failure this whole module exists to prevent.
#
# These probe the helper directly rather than through `_detect`, because the
# helper is where the resolution lives and an end-to-end fixture cannot place
# `self.which(...)` anywhere the detector would look without contorting the
# fixture into something no author would ever write. The two end-to-end cases
# that follow cover the wiring.
# --------------------------------------------------------------------------


def _which_verdict(source: str) -> bool:
    """`_references_which` on the last statement of `source`, with its imports resolved."""
    tree = ast.parse(source)
    return _references_which(tree.body[-1], which_bindings(tree))


def test_which_resolves_a_plain_shutil_import():
    assert _which_verdict("import shutil\nshutil.which('pwsh')\n"), (
        "`import shutil` + `shutil.which(...)` -- the form eight modules on "
        "main use -- stopped being recognised"
    )


def test_which_resolves_a_bare_from_import():
    assert _which_verdict("from shutil import which\nwhich('pwsh')\n"), (
        "`from shutil import which` + a bare `which(...)` call stopped being "
        "recognised"
    )


def test_which_resolves_an_aliased_module_import():
    assert _which_verdict("import shutil as sh\nsh.which('pwsh')\n"), (
        "`import shutil as sh` + `sh.which(...)` is an ordinary spelling and "
        "must still be recognised. This is the row the narrow fix suggested on "
        "#1205 would have broken -- a false negative here means a whole-module "
        "gate goes unflagged and masks every static case behind it"
    )


def test_which_resolves_an_aliased_from_import():
    assert _which_verdict("from shutil import which as w\nw('pwsh')\n"), (
        "`from shutil import which as w` binds the function under another "
        "name; the call is still shutil.which"
    )


def test_which_does_not_match_a_method_on_self():
    assert not _which_verdict("import sys\nself.which('x')\n"), (
        "`self.which(...)` is somebody else's method. Matching on the "
        "attribute NAME alone made every such call look like a tool gate"
    )


def test_which_does_not_match_a_method_on_an_unrelated_object():
    assert not _which_verdict("import sys\ndb.which('x')\n"), (
        "`db.which(...)` names an unrelated API and was a false positive"
    )


def test_which_does_not_match_a_zero_argument_method_call():
    assert not _which_verdict("import sys\nresolver.which()\n"), (
        "`resolver.which()` takes no tool name and cannot be a shutil.which "
        "gate; it was a false positive"
    )


def test_which_does_not_match_when_shutil_was_never_imported():
    assert not _which_verdict("import sys\nwhich('pwsh')\n"), (
        "a bare `which(...)` in a module that never imported it from shutil "
        "would NameError at runtime; it is not this gate"
    )


def test_the_detector_still_fires_through_an_aliased_import():
    assert _detect(
        "import shutil as sh\n"
        "import sys\n"
        "if sh.which('pwsh') is None:\n"
        "    print('  SKIP all')\n"
        "    sys.exit(0)\n"
        "def test_static():\n"
        "    assert True\n"
    ), (
        "end to end: a whole-module gate written with an aliased shutil import "
        "must still be flagged. The unit rows above can pass while the "
        "bindings are never threaded into `whole_module_tool_gate`"
    )


def test_the_detector_still_fires_on_a_helper_local_import():
    assert _detect(
        "import sys\n"
        "def _require_tools():\n"
        "    import shutil as sh\n"
        "    if sh.which('pwsh') is None:\n"
        "        print('  SKIP all')\n"
        "        sys.exit(0)\n"
        "def test_static():\n"
        "    assert True\n"
        "if __name__ == '__main__':\n"
        "    _require_tools()\n"
    ), (
        "`which_bindings` walks imports at ANY depth, and this is the case that "
        "holds it there: the only import at module top level is `sys`, so a "
        "collector narrowed to `tree.body` sees no shutil binding, and the gate "
        "in `_require_tools` -- which skips every case in the module -- goes "
        "unflagged. That is a false NEGATIVE, the direction this module exists "
        "to prevent. Reported by Copilot on #1232 as an untested claim in the "
        "docstring; the behaviour was already correct, the coverage was not"
    )


def test_the_detector_does_not_fire_on_an_unrelated_which_method():
    assert not _detect(
        "import sys\n"
        "from mydb import db\n"
        "if db.which('x') is None:\n"
        "    sys.exit(0)\n"
        "def test_static():\n"
        "    assert True\n"
    ), (
        "end to end: an unrelated `.which()` must not be read as a tool gate. "
        "Before #1205 this module was flagged, and the failure surfaces as a "
        "confusing red on a module that has no gate at all"
    )


def test_the_detector_ignores_a_gate_inside_a_string_literal():
    assert not _detect(_GATE_ONLY_IN_A_STRING), (
        "a gate quoted inside a string constant was read as code -- this is "
        "the false positive that makes a regex unusable here, and "
        "test_run_all_roster.py is a live instance of it"
    )


def test_a_normal_runner_exit_is_not_read_as_a_skip():
    """`sys.exit(1 if failures else 0)` must never count as exiting 0."""
    source = '''
import shutil
import sys
TESTS = []
if __name__ == "__main__":
    failures = 0
    if shutil.which("pwsh") is None:
        failures = 1
    sys.exit(1 if failures else 0)
'''
    assert not _detect(source)


def test_the_scan_reports_an_unparseable_module_instead_of_skipping_it():
    """Fail closed (#1182 AC7 in spirit, and AGENTS.md on guards that skip)."""
    with tempfile.TemporaryDirectory() as tmp:
        directory = pathlib.Path(tmp)
        (directory / "test_broken.py").write_text("def test_x(:\n", encoding="utf-8")
        gated, errors = scan(directory)
        assert not gated
        assert errors and "test_broken.py" in errors[0], (
            f"an unparseable module was silently skipped rather than reported: "
            f"{errors}"
        )


def test_the_guard_actually_fails_on_a_directory_carrying_the_shape():
    """L47: prove the guard fails without its fix, end to end, not just the detector.

    The detector unit tests above could all pass while the assertion that CI
    reads is wired to the wrong thing. This runs `scan` over a directory that
    contains one bad module and asserts the finding names it.
    """
    with tempfile.TemporaryDirectory() as tmp:
        directory = pathlib.Path(tmp)
        (directory / "test_offender.py").write_text(_BAD_MODULE, encoding="utf-8")
        (directory / "test_innocent.py").write_text(_GOOD_PER_CASE, encoding="utf-8")
        gated, errors = scan(directory)
        assert not errors
        assert set(gated) == {"test_offender.py"}, (
            f"expected exactly the offending module, got {sorted(gated)}"
        )
        assert gated["test_offender.py"] == ["test_static"], (
            f"the finding should name the masked case, got {gated['test_offender.py']}"
        )


def test_103_runs_its_static_cases_with_no_pwsh_on_path():
    """The measurement #1182 asks for, made rather than asserted from the source.

    Runs 103 in a child that cannot see a PowerShell host and reads its
    roster. This is the case the whole issue is about: before the rescope it
    printed `SKIP all` and exited 0.

    Kept alongside the fleet check below rather than folded into it. This one
    is #1182's acceptance criterion 3 and names the numbers that criterion
    asks for; the fleet check asserts a shape over whatever is rescoped. If
    103 were ever removed from the fleet set by a bug in `needs_sets`, this
    would still fail, which is the point of pinning a criterion separately
    from the general rule that grew out of it.

    It used to carry its own copy of the scrub, which is how #1264 shipped a
    version that dropped whole PATH directories: green here for weeks because
    103's static cases spawn nothing, and fatal the moment the fleet check ran
    the same expression against a module whose static cases shell out to bash.
    One scrub, one place.
    """
    path = HERE / "test_103_enforce_standard_wiring.py"
    out, _rc, _child_path, _err = _run_with_tool_hidden(path, "pwsh")
    assert "SKIP all" not in out, (
        "103 still skips wholesale when pwsh is absent -- the defect #1182 is "
        f"about. Output: {out!r}"
    )
    passed = [line for line in out.splitlines() if line.startswith("  PASS ")]
    skipped = [line for line in out.splitlines() if line.startswith("  SKIP ")]
    assert len(passed) >= 7, (
        f"expected at least the 7 cases that spawn nothing to run with pwsh "
        f"absent, got {len(passed)}. Output: {out!r}"
    )
    assert skipped, "expected the pwsh cases to be reported as skipped, by name"
    for line in skipped:
        assert "pwsh" in line, (
            f"a skip line must say which tool it wanted: {line!r}"
        )


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_")]

if __name__ == "__main__":
    failures = 0
    for t in TESTS:
        try:
            t()
            print(f"  PASS {t.__name__}")
        except AssertionError as e:
            failures += 1
            print(f"  FAIL {t.__name__}: {str(e)[:600]}")
    sys.exit(1 if failures else 0)
