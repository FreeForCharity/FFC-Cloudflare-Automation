"""Unit tests for run_all.py's roster guards.

`run_all.py` could already tell a module that ran NOTHING from one that ran
everything (the silence guard, #722's ten never-executed tests). It could not
tell either from a module that ran SOME of its tests and then died: 49 of the 50
module runners catch `AssertionError` only, so an `IndexError` or a `KeyError`
ends the module, the tests after it never execute, and what survives on stdout is
a clean-looking list of PASSes. The return code cannot discriminate -- Python
exits 1 for an uncaught exception and the runner exits 1 for a failed assertion
(L82, found while mutation-proving #992: two mutants aborted a module at test 16
of 53 and the report read "only 2 tests flipped").

So the guard compares what a module REPORTS against what it DEFINES, and the
tests below pin the four ways that comparison could rot:

  * an ordinary red module must not be called truncated (or the check decays
    into "any failing run is truncated" and stops meaning anything);
  * the silence guard must keep its own message (they are different diagnoses);
  * the roster count must be `ast`-based, because a grep counts `def test_`
    inside a docstring (L48);
  * the opt-out must be an explicit marker, so a module that quietly stops
    following the convention is caught rather than excused by its own counts.

Run: python3 tests/workflow-logic/test_run_all_roster.py
"""

from __future__ import annotations

import ast
import importlib.util
import os
import pathlib
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_report import harden_report_streams

HERE = pathlib.Path(__file__).resolve().parent
RUN_ALL = HERE / "run_all.py"


def _load_run_all():
    spec = importlib.util.spec_from_file_location("wf_run_all", RUN_ALL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


run_all = _load_run_all()


# --------------------------------------------------------------------------
# Fixture modules. Each is a real, runnable workflow-logic module in miniature:
# top-level `def test_*` functions, a TESTS list, and the same runner tail the
# 49 modules share -- `except AssertionError` and nothing else.
# --------------------------------------------------------------------------

RUNNER = '''
TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_")]

if __name__ == "__main__":
    harden_report_streams()
    failures = 0
    for t in TESTS:
        try:
            t()
            print(f"  PASS {t.__name__}")
        except AssertionError as e:
            failures += 1
            print(f"  FAIL {t.__name__}: {e}")
    sys.exit(1 if failures else 0)
'''

FULL_ROSTER = (
    "import sys\n\n"
    "def test_a():\n    assert True\n\n"
    "def test_b():\n    assert True\n\n"
    "def test_c():\n    assert True\n" + RUNNER
)

# test_b raises IndexError -- exactly L82's shape: subscripting an empty result.
# The runner catches AssertionError only, so test_c and test_d never run.
TRUNCATED = (
    "import sys\n\n"
    "def test_a():\n    assert True\n\n"
    "def test_b():\n    empty = []\n    assert empty[0]\n\n"
    "def test_c():\n    assert True\n\n"
    "def test_d():\n    assert True\n" + RUNNER
)

ORDINARY_FAILURE = (
    "import sys\n\n"
    "def test_a():\n    assert True\n\n"
    "def test_b():\n    assert False, 'a genuine assertion failure'\n\n"
    "def test_c():\n    assert True\n" + RUNNER
)

# Defines tests, has no runner: exits 0 having executed none of them.
SILENT = "def test_a():\n    assert True\n\n\ndef test_b():\n    assert True\n"

# Two ways to report no outcomes while HAVING executed code: a crash in the
# first test, and a crash at import. Both exit non-zero with a traceback, so
# "no outcomes" must not be reported as "nothing ran".
CRASH_IN_FIRST_TEST = (
    "import sys\n\n"
    "def test_a():\n    empty = []\n    assert empty[0]\n\n"
    "def test_b():\n    assert True\n" + RUNNER
)

CRASH_AT_IMPORT = (
    "import sys\n\n"
    "def test_a():\n    assert True\n\n"
    "def test_b():\n    assert True\n\n"
    "raise RuntimeError('the module could not import')\n" + RUNNER
)

WHOLE_MODULE_SKIP = (
    "import sys\n\n"
    "def test_a():\n    assert True\n\n"
    "def test_b():\n    assert True\n\n"
    "def test_c():\n    assert True\n\n"
    'if __name__ == "__main__":\n'
    "    print('  SKIP all (no PowerShell host in this environment; runs in CI)')\n"
    "    sys.exit(0)\n"
)

EXEMPT_MARKER = (
    'RUN_ALL_ROSTER_EXEMPT = "runs one main() and prints a single summary line"\n'
)

# Loses EXACTLY ONE test: the LAST one raises a non-AssertionError. This is the
# boundary of the truncation comparison, and the shape a long module gets most
# often -- a final test subscripting an empty result. TRUNCATED above loses 3,
# so it is caught by `<` and by an off-by-one `< len(declared) - 1` alike, and
# cannot pin which one is implemented.
LOSES_EXACTLY_ONE = (
    "import sys\n\n"
    "def test_a():\n    assert True\n\n"
    "def test_b():\n    assert True\n\n"
    "def test_c():\n    assert True\n\n"
    "def test_d():\n    empty = []\n    assert empty[0]\n" + RUNNER
)

# Defines no `def test_*` at all: asserts inline at import and prints. Exits 0
# with non-empty output, so the silence guard -- deliberately weak, any output
# counts -- cannot see it. Only the zero-declared branch catches it.
INLINE_NO_ROSTER = (
    '"""A module that checks things inline and never defines a test function."""\n'
    "VALUE = 1 + 1\n"
    "assert VALUE == 2\n"
    "print('checked VALUE')\n"
)

# A module that reports one outcome out of three -- truncated on the counts
# alone. With the marker it is exempt; without it, it must redden. That
# difference is what makes the marker load-bearing rather than decorative.
PARTIAL_REPORTER = (
    "import sys\n\n"
    "def test_a():\n    assert True\n\n"
    "def test_b():\n    assert True\n\n"
    "def test_c():\n    assert True\n\n"
    'if __name__ == "__main__":\n'
    "    print('  PASS test_a')\n"
    "    sys.exit(0)\n"
)

# `def test_` inside a docstring and inside a string literal. A grep counts two
# tests here; `ast` counts none (L48 -- the guard that stripped string literals
# deleted the very thing it was looking for).
LITERALS_ONLY = '''"""A module whose docstring shows a test:

    def test_documented_example():
        assert True
"""

TEMPLATE = "def test_generated_by_a_template():\\n    assert True\\n"
'''

NESTED_ONLY = (
    "def helper():\n"
    "    def test_inner():\n"
    "        assert True\n\n"
    "    return test_inner\n"
)


def _write(dirpath: pathlib.Path, name: str, source: str) -> pathlib.Path:
    path = dirpath / name
    path.write_text(source, encoding="utf-8")
    return path


def _run_all_on(dirpath: pathlib.Path) -> tuple[int, str]:
    """Run run_all.py against a fixture directory, end to end."""
    proc = subprocess.run(
        [sys.executable, str(RUN_ALL), str(dirpath)],
        cwd=HERE.parents[1],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        # Both halves pinned: the parent's decode and the child's encode are two
        # settings, and pinning only one returns proc.stdout=None on Windows
        # (#962).
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        timeout=120,
    )
    return proc.returncode, proc.stdout


# --------------------------------------------------------------------------
# AC1 / AC2 / AC4 -- the discrimination the whole check exists for.
# --------------------------------------------------------------------------


def test_a_complete_roster_passes_unchanged():
    """N defined, N reported, all green: nothing to say."""
    with tempfile.TemporaryDirectory(prefix="roster-") as tmp:
        _write(pathlib.Path(tmp), "test_full.py", FULL_ROSTER)
        code, out = _run_all_on(pathlib.Path(tmp))
    assert code == 0, out
    assert "truncated roster" not in out, out
    assert "All 1 workflow-logic test modules passed." in out, out


def test_a_truncated_roster_is_reported_with_both_counts_and_the_last_test():
    """The AC2 message has to carry its own diagnosis.

    The module name says where, N vs M says how much was lost, and the last
    reporting test says WHERE to look -- the abort is in the test after it. A
    message without those numbers leaves the reader doing the count by hand,
    which is the work L82 records as expensive.
    """
    with tempfile.TemporaryDirectory(prefix="roster-") as tmp:
        _write(pathlib.Path(tmp), "test_truncated.py", TRUNCATED)
        code, out = _run_all_on(pathlib.Path(tmp))
    assert code == 1, out
    assert "truncated roster" in out, out
    assert "test_truncated.py" in out, out
    assert "defines 4 tests but reported 1" in out, out
    assert "the last test to report was test_a" in out.lower(), out
    assert "IndexError" in out, "the module's own traceback must still be shown\n" + out


def test_a_module_losing_exactly_one_test_is_still_truncated():
    """The BOUNDARY of the comparison, which no other fixture reaches.

    `TRUNCATED` loses 3 of 4, so it reddens under `<` and under an off-by-one
    `< len(declared) - 1` alike -- it cannot tell those implementations apart.
    Losing exactly one is both the strictest case and the likeliest one in a
    long module (a final test subscripting an empty result), and it is the
    single test that keeps the comparison from silently drifting by one.
    """
    with tempfile.TemporaryDirectory(prefix="roster-") as tmp:
        _write(pathlib.Path(tmp), "test_lose_one.py", LOSES_EXACTLY_ONE)
        code, out = _run_all_on(pathlib.Path(tmp))
    assert code == 1, out
    assert "truncated roster" in out, out
    assert "defines 4 tests but reported 3" in out, out
    assert "the last test to report was test_c" in out.lower(), out


def test_a_module_defining_no_tests_and_no_marker_is_reported():
    """The zero-declared branch, which nothing else exercises.

    `test_the_502_module_carries_the_marker...` asserts statically about the one
    real module in this state; it never drives this branch through `run_all`.
    Without this case the branch can be deleted outright -- `if not declared:
    return None` -- and the whole suite stays green while a module that covers
    NOTHING passes. The silence guard cannot cover it: `_reported_any_test` is
    deliberately weak, and this module prints.
    """
    with tempfile.TemporaryDirectory(prefix="roster-") as tmp:
        _write(pathlib.Path(tmp), "test_inline_checks.py", INLINE_NO_ROSTER)
        code, out = _run_all_on(pathlib.Path(tmp))
    assert code == 1, out
    assert "defines no top-level" in out, out
    assert "test_inline_checks.py" in out, out
    assert run_all.EXEMPT_NAME in out, "the message must name the escape hatch\n" + out


def test_an_ordinary_failing_test_is_not_called_truncated():
    """The criterion that stops the check degrading into "red means truncated".

    N defined, N reported, one of them FAIL: the module ran everything and one
    assertion failed. Calling that a truncated roster would train readers to
    ignore the message.
    """
    with tempfile.TemporaryDirectory(prefix="roster-") as tmp:
        _write(pathlib.Path(tmp), "test_ordinary.py", ORDINARY_FAILURE)
        code, out = _run_all_on(pathlib.Path(tmp))
    assert code == 1, out
    assert "FAIL test_b" in out, out
    assert "truncated roster" not in out, "an ordinary failure was reported as truncated\n" + out
    assert "workflow-logic tests failed: test_ordinary.py" in out, out


# --------------------------------------------------------------------------
# AC3 -- the two guards are different diagnoses and must stay separable.
# --------------------------------------------------------------------------


def test_a_module_that_reports_nothing_still_trips_the_silence_guard():
    with tempfile.TemporaryDirectory(prefix="roster-") as tmp:
        _write(pathlib.Path(tmp), "test_silent.py", SILENT)
        code, out = _run_all_on(pathlib.Path(tmp))
    assert code == 1, out
    assert "exited 0 without printing anything" in out, out
    assert "truncated roster" not in out, (
        "'ran nothing' must not be re-labelled as 'ran some and stopped' -- the "
        "remedy is different (add a runner vs. find the crash)\n" + out
    )


def test_a_module_that_crashed_before_reporting_is_not_told_nothing_ran():
    """Report what the outcome lines license, and no more.

    An empty roster means no test reached the point of reporting. It does NOT
    mean no code ran: a module that raises in its first test, or at import,
    executed plenty and reported nothing. The first wording of this branch said
    "so nothing in it ran", which sends triage looking for a missing runner when
    the traceback right above it names the real cause (Copilot on #1015).
    """
    for name, source, exc in (
        ("test_crash_first.py", CRASH_IN_FIRST_TEST, "IndexError"),
        ("test_crash_import.py", CRASH_AT_IMPORT, "RuntimeError"),
    ):
        with tempfile.TemporaryDirectory(prefix="roster-") as tmp:
            _write(pathlib.Path(tmp), name, source)
            code, out = _run_all_on(pathlib.Path(tmp))
        assert code == 1, out
        assert "reported an outcome for none of" in out, out
        assert "ran to completion" in out, out
        assert "nothing in it ran" not in out, (
            "the finding must not claim the module executed no code -- it crashed, "
            "and the traceback says where\n" + out
        )
        assert exc in out, f"the module's own {exc} must still be shown\n{out}"
        assert "exited 0 without printing anything" not in out, (
            "a crash is not the ran-nothing (no runner) shape\n" + out
        )


def test_the_two_guards_report_distinct_findings():
    """Collapsing them loses the "ran nothing" diagnosis.

    Asserted on the two messages a single run produces for the two shapes, not
    on the source text: a refactor is free to move the code, but a reader must
    still be told which of the two happened.
    """
    with tempfile.TemporaryDirectory(prefix="roster-") as tmp:
        d = pathlib.Path(tmp)
        _write(d, "test_silent.py", SILENT)
        _write(d, "test_truncated.py", TRUNCATED)
        code, out = _run_all_on(d)
    assert code == 1, out
    silence = [ln for ln in out.splitlines() if "exited 0 without printing anything" in ln]
    truncation = [ln for ln in out.splitlines() if "truncated roster" in ln]
    assert len(silence) == 1, f"expected exactly one silence finding, got {silence}\n{out}"
    assert len(truncation) == 1, f"expected exactly one truncation finding, got {truncation}"
    assert "test_silent.py" in silence[0], silence[0]
    assert "test_truncated.py" in truncation[0], truncation[0]


# --------------------------------------------------------------------------
# AC5 -- the opt-out is an explicit marker, never a count heuristic.
# --------------------------------------------------------------------------


def test_the_exemption_marker_is_what_excuses_a_short_roster():
    """The same fixture, with and without the marker, must land differently.

    PARTIAL_REPORTER defines three tests and reports one. On the counts alone it
    is indistinguishable from a module that died at test two -- which is exactly
    why the exemption cannot be inferred from counts.
    """
    with tempfile.TemporaryDirectory(prefix="roster-") as tmp:
        d = pathlib.Path(tmp)
        _write(d, "test_marked.py", EXEMPT_MARKER + PARTIAL_REPORTER)
        marked_code, marked_out = _run_all_on(d)
    with tempfile.TemporaryDirectory(prefix="roster-") as tmp:
        d = pathlib.Path(tmp)
        _write(d, "test_unmarked.py", PARTIAL_REPORTER)
        bare_code, bare_out = _run_all_on(d)
    assert marked_code == 0, "the declared exemption must be honoured\n" + marked_out
    assert "truncated roster" not in marked_out, marked_out
    assert bare_code == 1, "the same module without the marker must redden\n" + bare_out
    assert "truncated roster" in bare_out, bare_out


def test_an_exemption_must_state_a_reason():
    """`RUN_ALL_ROSTER_EXEMPT = True` (or "") is not an exemption.

    An opt-out that cannot say why it exists is the one nobody re-examines.
    """
    with tempfile.TemporaryDirectory(prefix="roster-") as tmp:
        d = pathlib.Path(tmp)
        good = _write(d, "test_reason.py", EXEMPT_MARKER + PARTIAL_REPORTER)
        empty = _write(d, "test_empty.py", 'RUN_ALL_ROSTER_EXEMPT = ""\n' + PARTIAL_REPORTER)
        truthy = _write(d, "test_true.py", "RUN_ALL_ROSTER_EXEMPT = True\n" + PARTIAL_REPORTER)
        assert run_all.roster_exemption(good), "a reason string is an exemption"
        assert run_all.roster_exemption(empty) is None, "an empty reason is not an exemption"
        assert run_all.roster_exemption(truthy) is None, "a bare True is not an exemption"


def test_the_502_module_carries_the_marker_rather_than_being_excused_by_its_counts():
    """The one real module that does not report a per-test roster.

    It defines zero `def test_*` functions, so a counts-only check would sail
    past it in silence. The marker is what makes the exception visible.
    """
    module = HERE / "test_502_agentic_os_status.py"
    assert module.exists(), module
    assert run_all.declared_tests(module) == [], (
        "test_502 is the summary-line module; if it grew a `def test_*` roster, "
        "drop RUN_ALL_ROSTER_EXEMPT and let the roster check cover it"
    )
    reason = run_all.roster_exemption(module)
    assert reason, "test_502_agentic_os_status.py must declare RUN_ALL_ROSTER_EXEMPT"
    assert "summary" in reason.lower(), reason


# --------------------------------------------------------------------------
# AC6 -- the roster is parsed, not grepped.
# --------------------------------------------------------------------------


def test_test_functions_in_docstrings_and_literals_count_zero():
    """L48: a source scan that strips string literals deletes what it seeks."""
    with tempfile.TemporaryDirectory(prefix="roster-") as tmp:
        path = _write(pathlib.Path(tmp), "test_literals.py", LITERALS_ONLY)
        grepped = len(re.findall(r"def test_\w+", path.read_text(encoding="utf-8")))
        assert grepped == 2, f"fixture must be discriminating; grep found {grepped}"
        assert run_all.declared_tests(path) == [], "ast must count none of them"


def test_a_nested_test_function_is_not_a_declared_test():
    """The module runner collects `globals()`, so only top-level defs are tests."""
    with tempfile.TemporaryDirectory(prefix="roster-") as tmp:
        path = _write(pathlib.Path(tmp), "test_nested.py", NESTED_ONLY)
        assert run_all.declared_tests(path) == [], "a nested def is not in globals()"


def test_a_real_roster_module_is_counted_correctly():
    """Anchored on a real module so the parser is exercised against real source."""
    module = HERE / "test_745_board_audit.py"
    assert module.exists(), module
    names = run_all.declared_tests(module)
    assert len(names) > 20, f"expected a large roster, got {len(names)}"
    assert all(n.startswith("test_") for n in names), names


# --------------------------------------------------------------------------
# Reporting conventions the real suite already uses.
# --------------------------------------------------------------------------


def test_skips_count_as_reported_outcomes():
    """Per-test SKIP is a report, not a gap.

    `test_powershell_command_resolution.py` skips 21 of its 26 tests where no
    PowerShell host exists. Counting PASS/FAIL only would call that suite
    truncated on every machine without pwsh -- a false alarm on the one signal
    this check exists to make trustworthy.
    """
    out = "  PASS test_a\n  SKIP test_b: no PowerShell host\n  FAIL test_c: boom\n"
    assert run_all.reported_outcomes(out) == ["test_a", "test_b", "test_c"], out


def test_a_whole_module_skip_stands_the_check_down():
    """228 and 720 print `  SKIP all (...)` and run nothing where pwsh is absent.

    That is a skip the module ANNOUNCES, which is why it is honoured; it is not
    inferred from the fact that the counts came up short.
    """
    with tempfile.TemporaryDirectory(prefix="roster-") as tmp:
        _write(pathlib.Path(tmp), "test_skipall.py", WHOLE_MODULE_SKIP)
        code, out = _run_all_on(pathlib.Path(tmp))
    assert code == 0, out
    assert "truncated roster" not in out, out


def test_every_module_in_the_suite_either_reports_a_roster_or_declares_why_not():
    """The check has to hold for the tree as it stands, or it is not enforceable.

    A module with no `def test_*` functions and no marker cannot be checked at
    all -- this is the static half of the same claim, run against every real
    module so a new one cannot arrive un-checkable.
    """
    offenders = []
    for module in sorted(HERE.glob("test_*.py")):
        if run_all.declared_tests(module):
            continue
        if run_all.roster_exemption(module):
            continue
        offenders.append(module.name)
    assert offenders == [], (
        "these modules declare no tests and no RUN_ALL_ROSTER_EXEMPT reason, so "
        f"run_all.py cannot tell a full run from a truncated one: {offenders}"
    )


# Third-party test frameworks that are NOT installed on the CI runner. The
# suite is run as `[sys.executable, <module>]` with no test framework and no
# requirements install, so importing one of these is a `ModuleNotFoundError`
# at import time rather than a test failure.
UNAVAILABLE_TEST_FRAMEWORKS = ("pytest", "nose", "unittest2", "hypothesis")


def test_no_module_imports_a_test_framework_the_runner_does_not_have():
    """A module that imports `pytest` dies at import and reports no failing test.

    This is the worst-behaved failure shape the roster guards above are built
    around, because it defeats all of them at once. The module never reaches
    its runner, so it prints no `PASS`, no `FAIL` and no roster, and the
    silence guard does not fire either (the import raises, so the exit code is
    non-zero rather than a silent 0). `classify_failure` finds no `  FAIL`
    line, no `AssertionError` and no environmental signature, so it correctly
    falls toward "real bug" — and the only thing a reader sees is
    `##[error]workflow-logic tests failed: <module>` above a traceback whose
    message is about a missing package. Nothing in the log names an assertion,
    because none ran.

    It is also invisible locally, which is why it needs a guard rather than
    care: pytest IS installed on the Conductor's Windows host, so
    `python -m pytest <module>` passes there while CI cannot even import it.
    Measured on #1584 — one module out of 132 imported pytest, it was green
    locally under `-m pytest`, and `Validate Repository` failed on it.
    `ast`-based rather than a grep, for L48's reason: a grep matches the word
    inside the docstring that explains why the import is absent.
    """
    offenders = []
    for module in sorted(HERE.glob("test_*.py")):
        tree = ast.parse(module.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [(node.module or "").split(".")[0]]
            else:
                continue
            for name in names:
                if name in UNAVAILABLE_TEST_FRAMEWORKS:
                    offenders.append(f"{module.name}:{node.lineno} imports {name}")
    assert offenders == [], (
        "the suite runs each module as a plain script with no test framework "
        "installed, so these imports are a ModuleNotFoundError at import time "
        "and the module reports no tests at all. Use the hand-rolled `main()` "
        f"runner every other module uses: {offenders}"
    )


# --------------------------------------------------------------------------
# The parent's own stdout encoding -- a third setting beyond #962's two.
#
# Note these cannot use `_run_all_on`: that helper pins PYTHONIOENCODING=utf-8
# on the child it launches, which IS run_all.py here. Every existing test in
# this file therefore runs the harness with a utf-8 stdout, which is exactly
# why this class of failure survived undetected.
# --------------------------------------------------------------------------

# U+2192 RIGHTWARDS ARROW: absent from cp1252, and already used in real module
# output. `test_the_arrow_is_genuinely_unencodable_in_cp1252` keeps this honest.
ARROW = "→"

PRINTS_UNENCODABLE = (
    "import sys\n\n"
    'def test_a():\n    print("  note: before " + "\\u2192" + " after")\n    assert True\n\n'
    "def test_b():\n    assert True\n" + RUNNER
)

RUNS_AFTER = "import sys\n\n" "def test_z():\n    assert True\n" + RUNNER


def _run_all_with_parent_encoding(dirpath: pathlib.Path, encoding: str) -> tuple[int, str]:
    """Run run_all.py with a NARROW stdout, the way a redirected Windows run has."""
    proc = subprocess.run(
        [sys.executable, str(RUN_ALL), str(dirpath)],
        cwd=HERE.parents[1],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        # Read the bytes back as utf-8 regardless, so what we assert on is what
        # the harness MANAGED to emit, not a second encoding problem of our own.
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "PYTHONIOENCODING": encoding},
        timeout=120,
    )
    return proc.returncode, proc.stdout


def test_the_arrow_is_genuinely_unencodable_in_cp1252():
    """The positive control: without this, the test below could pass vacuously.

    If U+2192 ever became encodable in cp1252 -- or if the fixture stopped
    emitting it -- the survival test would go green while measuring nothing.
    """
    try:
        ARROW.encode("cp1252")
    except UnicodeEncodeError:
        return
    raise AssertionError(
        "U+2192 encoded cleanly as cp1252, so the survival test below is no "
        "longer exercising the failure it exists for"
    )


def test_a_module_printing_an_unencodable_character_does_not_kill_the_suite():
    """The whole suite must still run, and must still say so.

    Two modules, ordered by the harness's own sorted() glob: the first prints
    U+2192, the second must still run afterwards. Asserting only "no traceback"
    would miss the real damage, which is the modules that never execute.
    """
    with tempfile.TemporaryDirectory(prefix="encoding-") as tmp:
        d = pathlib.Path(tmp)
        _write(d, "test_aaa_prints_unencodable.py", PRINTS_UNENCODABLE)
        _write(d, "test_zzz_runs_after.py", RUNS_AFTER)
        code, out = _run_all_with_parent_encoding(d, "cp1252")
    assert "UnicodeEncodeError" not in out, (
        "the harness died re-encoding a module's output to the parent's stdout "
        f"instead of degrading the character:\n{out}"
    )
    assert "  PASS test_z" in out, (
        "the module AFTER the offending one never ran, so the suite stopped "
        f"early -- that is the actual damage, not the traceback:\n{out}"
    )
    assert "All 2 workflow-logic test modules passed." in out, (
        "the summary line is missing, so a reader grepping for failures sees "
        f"none and concludes the suite was clean:\n{out}"
    )
    assert code == 0, out


def test_a_real_failure_is_still_reported_under_a_narrow_stdout():
    """Degrading a character must not degrade the verdict.

    The fix replaces unencodable characters; if it were ever loosened into
    swallowing write errors, a red suite would go quiet under cp1252 -- the
    same silent-clean outcome by a different route.
    """
    with tempfile.TemporaryDirectory(prefix="encoding-") as tmp:
        d = pathlib.Path(tmp)
        _write(d, "test_aaa_prints_unencodable.py", PRINTS_UNENCODABLE)
        _write(d, "test_mmm_red.py", ORDINARY_FAILURE)
        code, out = _run_all_with_parent_encoding(d, "cp1252")
    assert code == 1, out
    assert "workflow-logic tests failed: test_mmm_red.py" in out, (
        f"the failing module must still be named under a narrow stdout:\n{out}"
    )


def test_the_runner_is_the_one_ci_invokes():
    """A guard nobody runs is the failure mode this whole class is about."""
    ci = (HERE.parents[1] / ".github" / "workflows" / "722-ci.yml").read_text(encoding="utf-8")
    assert "tests/workflow-logic/run_all.py" in ci, (
        "722-ci.yml must invoke run_all.py, or these guards are documentation"
    )


# --------------------------------------------------------------------------
# Tests defined BELOW the roster line (L307, #1427's real defect).
#
# `TESTS = [... globals() ...]` is evaluated where it sits, so a test defined
# after it never enters the list. Reported < declared, exactly as a mid-module
# crash looks -- and the remedies are opposites, which is why the runner has to
# name which one it is.
# --------------------------------------------------------------------------

# Two tests above the roster, two below. Exits 0 printing two clean PASSes.
BELOW_ROSTER = (
    "import sys\n\n"
    "def test_a():\n    assert True\n\n"
    "def test_b():\n    assert True\n" + RUNNER + "\n\n"
    "def test_c():\n    assert True\n\n"
    "def test_d():\n    assert True\n"
)

# The same shape with an EXPLICIT roster. `TESTS = [test_a]` names its member,
# so position cannot silently drop one: test_b's absence is a deliberate
# exclusion, not the L307 accident, and the below-roster wording must not fire.
EXPLICIT_ROSTER_BELOW = (
    "import sys\n\n"
    "def test_a():\n    assert True\n\n"
    "TESTS = [test_a]\n\n"
    "if __name__ == '__main__':\n"
    "    failures = 0\n"
    "    for t in TESTS:\n"
    "        try:\n"
    "            t()\n"
    "            print(f'  PASS {t.__name__}')\n"
    "        except AssertionError as e:\n"
    "            failures += 1\n"
    "            print(f'  FAIL {t.__name__}: {e}')\n"
    "    sys.exit(1 if failures else 0)\n\n"
    "def test_b():\n    assert True\n"
)


def test_a_test_below_the_roster_line_is_caught():
    """The defect #1427 shipped with, and the whole reason for this class."""
    with tempfile.TemporaryDirectory(prefix="below-") as tmp:
        d = pathlib.Path(tmp)
        _write(d, "test_below_roster.py", BELOW_ROSTER)
        code, out = _run_all_on(d)
    assert code == 1, f"a module running 2 of its 4 tests must fail the sweep:\n{out}"
    assert "truncated roster" in out, out


def test_the_below_roster_diagnosis_names_the_cause_and_the_tests():
    """A finding that misnames the cause sends the reader to the wrong remedy.

    The shipped message asserted the module "died in the test after" the last
    reporter. For this input nothing died: the list was built before test_c and
    test_d existed. The message must say so, name them, and give the remedy.
    """
    with tempfile.TemporaryDirectory(prefix="below-msg-") as tmp:
        d = pathlib.Path(tmp)
        _write(d, "test_below_roster.py", BELOW_ROSTER)
        _, out = _run_all_on(d)
    assert "test_c" in out and "test_d" in out, f"must name the tests that never ran:\n{out}"
    assert "Nothing crashed" in out, f"must not claim the module died:\n{out}"
    assert "died in the test after it" not in out, (
        f"the L82 wording is the OTHER cause and must not appear here:\n{out}"
    )
    assert "END of the module" in out, f"must state the remedy:\n{out}"


def test_a_genuine_mid_module_crash_still_gets_the_l82_wording():
    """The discriminator has to cut both ways or it has only moved the error."""
    with tempfile.TemporaryDirectory(prefix="crash-") as tmp:
        d = pathlib.Path(tmp)
        _write(d, "test_truncated.py", TRUNCATED)
        _, out = _run_all_on(d)
    assert "died in the test after it" in out, (
        f"a real crash must keep the L82 diagnosis:\n{out}"
    )
    assert "Nothing crashed" not in out, f"must not offer the L307 remedy here:\n{out}"


def test_an_explicit_roster_is_not_position_sensitive():
    """Only the `globals()` form can silently drop a test by position.

    `TESTS = [test_a]` names its members, so a test below it was left out on
    purpose. Reporting the L307 remedy ("move the roster to the end") would be
    wrong advice, and a checker that gives wrong advice about correct code is
    the one that gets switched off (the #1432 argument).
    """
    with tempfile.TemporaryDirectory(prefix="explicit-") as tmp:
        d = pathlib.Path(tmp)
        _write(d, "test_explicit.py", EXPLICIT_ROSTER_BELOW)
        _, out = _run_all_on(d)
    assert "Nothing crashed" not in out, (
        f"an explicit roster must not get the below-roster wording:\n{out}"
    )


def test_the_real_tree_has_no_tests_below_a_roster_line():
    """The control: 117 shipped modules, zero findings.

    Without it this guard could be arbitrarily strict and CI would still be
    green until the next module was written.
    """
    offenders = {}
    for path in sorted(HERE.glob("test_*.py")):
        below = run_all.tests_below_roster(path)
        if below:
            offenders[path.name] = below
    assert not offenders, (
        f"these modules define tests below their roster line, so those tests "
        f"never run under run_all.py: {offenders}"
    )


def test_every_condition_in_the_position_check_is_load_bearing():
    """Mutation pass: the helper must return nothing without a `globals()` roster.

    Guards against the lazy generalisation -- treating ANY `TESTS = [...]` as
    position-sensitive, which is what the explicit-roster case above forbids.
    """
    with tempfile.TemporaryDirectory(prefix="mutate-") as tmp:
        d = pathlib.Path(tmp)
        globals_form = _write(d, "test_globals.py", BELOW_ROSTER)
        explicit_form = _write(d, "test_explicit.py", EXPLICIT_ROSTER_BELOW)
        no_roster = _write(d, "test_none.py", SILENT)
        assert run_all.tests_below_roster(globals_form) == ["test_c", "test_d"], (
            "the globals() form must report exactly the tests below the line"
        )
        assert run_all.tests_below_roster(explicit_form) == [], (
            "an explicit roster names its members; position is not a hazard"
        )
        assert run_all.tests_below_roster(no_roster) == [], (
            "a module with no roster assignment has no line to be below"
        )


def test_an_unparseable_module_declares_nothing_rather_than_crashing_the_sweep():
    """Same contract `declared_tests` already keeps: the traceback is the diagnosis."""
    with tempfile.TemporaryDirectory(prefix="broken-") as tmp:
        d = pathlib.Path(tmp)
        broken = _write(d, "test_broken.py", "def test_a(:\n    pass\n")
        assert run_all.tests_below_roster(broken) == []



# A ListComp roster that does NOT read `globals()`. This is the case that
# isolates the `globals()` sub-check: `EXPLICIT_ROSTER_BELOW` above is an
# `ast.List`, so the `isinstance(..., ast.ListComp)` clause alone already
# excludes it and the `globals()` walk is never reached. Here the ListComp
# clause passes and only the `globals()` walk can decide -- and it must decide
# "not position-sensitive", because this roster names its members too.
COMPREHENSION_OVER_A_TUPLE = (
    "import sys\n\n"
    "def test_a():\n    assert True\n\n"
    "TESTS = [t for t in (test_a,)]\n\n"
    "if __name__ == '__main__':\n"
    "    failures = 0\n"
    "    for t in TESTS:\n"
    "        try:\n"
    "            t()\n"
    "            print(f'  PASS {t.__name__}')\n"
    "        except AssertionError as e:\n"
    "            failures += 1\n"
    "            print(f'  FAIL {t.__name__}: {e}')\n"
    "    sys.exit(1 if failures else 0)\n\n"
    "def test_b():\n    assert True\n"
)


def test_the_globals_sub_check_is_what_narrows_listcomp_rosters():
    """Isolates the `globals()` walk from the `ListComp` clause beside it.

    Found by review, not by me: the first version of this module mutated both
    conditions at once, so a suite that looked like it proved each condition
    load-bearing actually left this one unexercised. That is precisely the
    defect class this whole PR is about — a check present but not checking —
    and the mutation that flatters you is the one you have to isolate.
    """
    with tempfile.TemporaryDirectory(prefix="listcomp-") as tmp:
        d = pathlib.Path(tmp)
        path = _write(d, "test_tuple_comp.py", COMPREHENSION_OVER_A_TUPLE)
        assert run_all.tests_below_roster(path) == [], (
            "a comprehension that does not read globals() names its members, "
            "so a test below it was excluded on purpose"
        )
        _, out = _run_all_on(d)
    assert "Nothing crashed" not in out, (
        f"the below-roster remedy must not be offered for a non-globals() roster:\n{out}"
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
            print(f"  FAIL {t.__name__}: {str(e)[:2000]}")
    sys.exit(1 if failures else 0)
