"""Guard: text-mode subprocess calls pin an encoding, never the OS default.

Why this module exists (#945). After #944 made these modules runnable on Windows
at all, 18 still failed — and the largest single cause was that `text=True`
without `encoding=` decodes with `locale.getencoding()`: UTF-8 on the runners,
**cp1252 on a Windows host**. 41 test modules and 2 scripts carried that shape.
The trigger is ordinary content, not exotic input: the alert workflows open
issues titled `🚨 Scheduled workflow failing: …`, and any call whose child echoes
one of those titles aborts with

    UnicodeDecodeError: 'charmap' codec can't decode byte 0x9d in position 1000

It was not test-only. `scripts/generate-agentic-os-status.py` — which produces
the public status feed on ffcadmin.org — died the same way on its stdout path
unless the caller happened to set `PYTHONUTF8=1`.

Same shape as #943 / ledger L35: **the defect is invisible on the platform CI
runs on**, so the suite going red can never catch a regression. The rule is
therefore enforced statically against the source, where it is visible from every
platform, by `scripts/check-subprocess-encoding.py`.

`test_the_scanner_flags_the_pre_fix_shape` is the load-bearing test. It feeds the
scanner the exact construction that was in the tree before this fix and requires
a finding. Without it, this module only asserts a happy path — the tree is clean
by construction after the fix, so a scanner that returned `[]` unconditionally
would pass every other assertion here. That is the lesson #943's guard recorded,
applied to a second scanner.
"""

from __future__ import annotations

import ast
import io
import os
import pathlib
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import wf_report  # noqa: E402
from wf_report import harden_report_streams  # noqa: E402
import importlib.util  # noqa: E402

_SPEC = importlib.util.spec_from_file_location(
    "check_subprocess_encoding",
    pathlib.Path(__file__).resolve().parents[2] / "scripts" / "check-subprocess-encoding.py",
)
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)

find_violations = _MOD.find_violations
scan_repo = _MOD.scan_repo

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
HERE = pathlib.Path(__file__).resolve().parent

# U+1F6A8, built by codepoint rather than written literally so that neither this
# file's own encoding nor a tool that rewrites it can quietly turn the one
# character the test depends on into something cp1252 can represent.
SIREN = chr(0x1F6A8)

# The two spellings the suite's reporting loops use for the FAIL line. A module
# containing neither does not report, so it has nothing to harden.
REPORTING_MARKERS = ("FAIL {t.__name__}", "FAIL {name}")

# wf_report is the fix; wf_extract holds no reporting loop; run_all.py is
# already correct and #1499 AC5 forbids "also fixing" it.
NOT_REPORTING_MODULES = frozenset({"wf_report.py", "wf_extract.py", "run_all.py"})


# --------------------------------------------------------------------------
# The load-bearing one: the scanner must actually see the defect.
# --------------------------------------------------------------------------


def test_the_scanner_flags_the_pre_fix_shape():
    """The exact construction that was in the tree before #945."""
    src = (
        "import subprocess\n"
        "def run(cmd):\n"
        "    return subprocess.run(cmd, capture_output=True, text=True)\n"
    )
    found = find_violations(src, "pre_fix.py")
    assert len(found) == 1, f"scanner missed the pre-fix shape: {[str(f) for f in found]}"
    assert found[0].line == 3, f"wrong line: {found[0].line}"
    assert "text=True" in found[0].reason


def test_the_scanner_flags_universal_newlines_too():
    """`universal_newlines=True` is the older spelling of the same request."""
    src = "import subprocess\nsubprocess.check_output(['x'], universal_newlines=True)\n"
    found = find_violations(src, "un.py")
    assert len(found) == 1, "universal_newlines=True must be treated as text mode"
    assert "universal_newlines=True" in found[0].reason


def test_errors_alone_requests_text_mode():
    """`errors=` implies text mode even with no text= keyword, so it needs a codec."""
    src = "import subprocess\nsubprocess.run(['x'], errors='replace')\n"
    found = find_violations(src, "err.py")
    assert len(found) == 1, "errors= implies text mode and must require an encoding"


def test_a_non_literal_text_flag_is_reported():
    """The guard cannot prove a flag is never true, and the failure is silent."""
    src = "import subprocess\nFLAG=True\nsubprocess.run(['x'], text=FLAG)\n"
    found = find_violations(src, "flag.py")
    assert len(found) == 1, "a non-literal text= must be reported, not assumed false"
    assert "non-literal" in found[0].reason


# --------------------------------------------------------------------------
# It must not cry wolf: the correct shapes have to stay silent.
# --------------------------------------------------------------------------


def test_a_pinned_encoding_passes():
    src = "import subprocess\nsubprocess.run(['x'], text=True, encoding='utf-8')\n"
    assert find_violations(src, "ok.py") == [], "text=True with encoding= is the fixed shape"


def test_encoding_without_text_passes():
    """`encoding=` implies text mode on its own and pins it — nothing to flag."""
    src = "import subprocess\nsubprocess.run(['x'], encoding='utf-8')\n"
    assert find_violations(src, "ok2.py") == []


def test_binary_mode_is_not_a_violation():
    """Bytes have no codec to get wrong. Keying on text mode is the point."""
    src = "import subprocess\nsubprocess.run(['x'], capture_output=True)\n"
    assert find_violations(src, "bin.py") == [], "binary calls must not be flagged"


def test_explicit_text_false_is_not_a_violation():
    src = "import subprocess\nsubprocess.run(['x'], text=False)\n"
    assert find_violations(src, "false.py") == [], "text=False is binary mode"


def test_a_truthy_non_bool_constant_still_requests_text_mode():
    """`text=1` enables text mode — subprocess tests truth, not identity.

    Matching only `is True` made this the one text-mode spelling the guard
    waved through, so the cp1252 decode it exists to prevent came back
    undetected. Both spellings, since both are accepted keywords.
    """
    for kw in ("text", "universal_newlines"):
        src = f"import subprocess\nsubprocess.run(['x'], {kw}=1)\n"
        found = find_violations(src, "truthy.py")
        assert len(found) == 1, f"{kw}=1 is text mode and must be flagged, got {found}"
        assert kw in found[0].reason, f"the reason must name {kw}, got {found[0].reason}"


def test_falsy_non_bool_constants_stay_binary_mode():
    """The mirror of the above: 0 and None are binary, not findings."""
    for literal in ("0", "None"):
        src = f"import subprocess\nsubprocess.run(['x'], text={literal})\n"
        assert find_violations(src, "falsy.py") == [], f"text={literal} is binary mode"


def test_a_non_subprocess_call_named_run_is_ignored():
    """`self.run(text=True)` is not subprocess; the guard must not claim it."""
    src = "import subprocess\nother.run(['x'], text=True)\n"
    assert find_violations(src, "other.py") == [], "only subprocess entry points are in scope"


# --------------------------------------------------------------------------
# The other half of the fix (#962): the CHILD's encode, not just the parent's
# decode. A Python child writes stdout in the console codepage, so pinning only
# this side converts mojibake into a UnicodeDecodeError raised on subprocess's
# reader thread — the call still returns, with proc.stdout None, and the caller
# dies later on `None + str`. Observed for real on 2026-07-31 (run 60).
# --------------------------------------------------------------------------


def test_a_python_child_with_only_the_parent_pinned_is_flagged():
    """The exact shape that produced the None-stdout crash."""
    src = (
        "import subprocess, sys\n"
        "subprocess.run([sys.executable, 'x.py'], capture_output=True,\n"
        "               text=True, encoding='utf-8')\n"
    )
    found = find_violations(src, "half.py")
    assert len(found) == 1, f"the child half must be flagged, got {[str(f) for f in found]}"
    assert found[0].kind == "child", f"wrong kind: {found[0].kind}"
    assert "unpinned" in found[0].reason, found[0].reason


def test_pinning_the_child_clears_it():
    """The fix, in the spelling the repo uses."""
    src = (
        "import os, subprocess, sys\n"
        "subprocess.run([sys.executable, 'x.py'], text=True, encoding='utf-8',\n"
        "               env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})\n"
    )
    assert find_violations(src, "fixed.py") == [], "the pinned-both-ends shape is the fix"


def test_the_other_spellings_of_a_child_pin_are_accepted():
    """PYTHONUTF8 and `-X utf8` make the child emit UTF-8 just as well."""
    variants = (
        "subprocess.run([sys.executable, 'x.py'], text=True, encoding='utf-8',\n"
        "               env=dict(os.environ, PYTHONUTF8='1'))\n",
        "subprocess.run([sys.executable, '-X', 'utf8', 'x.py'], text=True, encoding='utf-8')\n",
        "subprocess.run([sys.executable, '-Xutf8', 'x.py'], text=True, encoding='utf-8')\n",
    )
    for v in variants:
        src = "import os, subprocess, sys\n" + v
        assert find_violations(src, "variant.py") == [], f"must accept:\n{v}"


def test_a_stray_utf8_argument_is_not_mistaken_for_a_pin():
    """`-X utf8` pins the child; the word `utf8` sitting in argv does not.

    Accepting a bare token would let an ordinary script argument (a mode name, a
    filename) silence the rule — a false negative in the guard is worse than a
    false positive, because nothing ever tells you it happened.
    """
    src = (
        "import subprocess, sys\n"
        "subprocess.run([sys.executable, 'x.py', 'utf8'], text=True, encoding='utf-8')\n"
    )
    found = find_violations(src, "stray.py")
    assert len(found) == 1, "a positional 'utf8' argument is not `-X utf8`"


def test_a_bare_python_argv_counts_as_a_python_child():
    """Not every call spells the interpreter `sys.executable`."""
    for exe in ("python", "python3", "python3.12", "py", "python.exe"):
        src = f"import subprocess\nsubprocess.run(['{exe}', 'x.py'], text=True, encoding='utf-8')\n"
        found = find_violations(src, "bare.py")
        assert len(found) == 1, f"{exe} is a Python child and must be flagged, got {found}"


def test_a_non_python_child_is_not_asked_for_pythonioencoding():
    """`node`/`git`/`pwsh` never read it — demanding it there would be noise."""
    for exe in ("node", "git", "pwsh", "npx"):
        src = f"import subprocess\nsubprocess.run(['{exe}', 'x'], text=True, encoding='utf-8')\n"
        assert find_violations(src, "other_child.py") == [], (
            f"{exe} does not read PYTHONIOENCODING; flagging it is pure noise"
        )


def test_an_unreadable_argv0_is_not_assumed_to_be_python():
    """Deliberately asymmetric with the `text=<non-literal>` rule.

    There the guard could not prove the call was *safe*. Here it cannot prove
    the child is *Python*, and a false demand on a `node` child is noise.
    """
    src = "import subprocess\nEXE='node'\nsubprocess.run([EXE, 'x'], text=True, encoding='utf-8')\n"
    assert find_violations(src, "unknown.py") == [], "an unprovable argv[0] is not a Python child"


def test_the_var_name_in_a_VALUE_position_does_not_satisfy_the_rule():
    """`{"FOO": "PYTHONIOENCODING"}` sets FOO, not PYTHONIOENCODING.

    The first cut matched the name anywhere under `env=`, so this shape — a
    genuinely unpinned call — read as fixed. A false negative in a guard is the
    worst outcome available to it: the defect ships *and* the check reports
    clean. Only key positions count (Copilot review, #963).
    """
    src = (
        "import subprocess, sys\n"
        "subprocess.run([sys.executable, 'x.py'], text=True, encoding='utf-8',\n"
        "               env={'FOO': 'PYTHONIOENCODING'})\n"
    )
    found = find_violations(src, "value_position.py")
    assert len(found) == 1, "a var name in a value position pins nothing"
    assert "unpinned" in found[0].reason, found[0].reason


def test_a_readable_env_without_the_pin_says_unpinned_not_unreadable():
    """Provable absence and unprovable presence are different findings.

    A dict literal with constant keys can be read in full, so omitting the pin
    is a proof. Reporting that as 'cannot be read' sends the author looking for
    an unreadability problem that does not exist.
    """
    src = (
        "import subprocess, sys\n"
        "subprocess.run([sys.executable, 'x.py'], text=True, encoding='utf-8',\n"
        "               env={'FOO': 'bar'})\n"
    )
    found = find_violations(src, "readable_absent.py")
    assert len(found) == 1, "a readable env= without the pin is still a finding"
    assert "unpinned" in found[0].reason, found[0].reason
    assert "cannot be read" not in found[0].reason, (
        f"the env IS readable; the message must not claim otherwise: {found[0].reason}"
    )


def test_a_merged_mapping_keeps_the_benefit_of_the_doubt():
    """`{**BASE}` may carry the pin, so it is 'unproven', not 'absent'."""
    src = (
        "import subprocess, sys\n"
        "subprocess.run([sys.executable, 'x.py'], text=True, encoding='utf-8',\n"
        "               env={**BASE, 'FOO': 'bar'})\n"
    )
    found = find_violations(src, "merged.py")
    assert len(found) == 1, "an unreadable merge is still reported"
    assert "cannot be proven" in found[0].reason, found[0].reason


def test_an_env_that_cannot_be_read_is_reported():
    """A variable env may or may not carry the pin, and the failure is silent."""
    src = (
        "import subprocess, sys\n"
        "subprocess.run([sys.executable, 'x.py'], text=True, encoding='utf-8', env=ENV)\n"
    )
    found = find_violations(src, "opaque_env.py")
    assert len(found) == 1, "an unreadable env= must be reported, not assumed pinned"
    assert "cannot be proven" in found[0].reason, found[0].reason


def test_the_child_rule_does_not_pre_empt_the_parent_rule():
    """No `encoding=` at all is the parent's finding, with the parent's message.

    A Python child that pins neither end must not be re-labelled as a child
    problem — `encoding=` is the fix that call needs first, and the message the
    author sees has to say so.
    """
    src = "import subprocess, sys\nsubprocess.run([sys.executable, 'x.py'], text=True)\n"
    found = find_violations(src, "neither.py")
    assert len(found) == 1, f"expected exactly one finding, got {[str(f) for f in found]}"
    assert found[0].kind == "parent", f"must stay the parent finding, got {found[0].kind}"
    assert "without encoding=" in found[0].reason, found[0].reason


def test_a_binary_python_child_is_not_a_finding():
    """No text mode, no decode — the child's codepage cannot bite."""
    src = "import subprocess, sys\nsubprocess.run([sys.executable, 'x.py'], capture_output=True)\n"
    assert find_violations(src, "binary_child.py") == [], "binary mode has no codec to get wrong"


def test_the_three_run_60_call_sites_pin_the_child():
    """The sites #962 names, asserted by name so a revert is loud.

    The guard above proves the *rule*; this proves these specific call sites
    were actually fixed — including `run_all.py`, which is the harness every
    other module runs under and so the one whose None-stdout failure looks like
    a bug in every module at once.

    Asserted by running the scanner over each file rather than by grepping for
    `PYTHONIOENCODING`: a substring search passes on a file where the pin was
    deleted but is still named in a comment or a docstring — including the
    comment this very fix added above the `env=` in `run_all.py`. The scanner
    reads the call, so only a real pin in a real key position satisfies it.
    """
    here = pathlib.Path(__file__).resolve().parent
    for name in (
        "run_all.py",
        "test_env_secret_reference_resolution.py",
        "test_powershell_command_resolution.py",
    ):
        src = (here / name).read_text(encoding="utf-8")
        unpinned = [v for v in find_violations(src, name) if v.kind == "child"]
        assert unpinned == [], (
            f"{name} spawns a Python child with the parent's encoding pinned but not "
            f"the child's; on Windows that returns proc.stdout=None (#962):\n"
            + "\n".join(f"  {v}" for v in unpinned)
        )


# --------------------------------------------------------------------------
# The tree itself.
# --------------------------------------------------------------------------


def test_the_repository_is_clean():
    found = scan_repo(REPO_ROOT)
    assert found == [], "text-mode subprocess without encoding=:\n" + "\n".join(
        f"  {v}" for v in found
    )


def test_the_status_feed_generator_pins_stdout():
    """The public-feed generator writes issue titles containing emoji to stdout.

    Its `--output` path was always pinned; stdout was not, so running it on a
    Windows host without `PYTHONUTF8=1` died with `UnicodeEncodeError` on the 🚨
    in an alert title. It is load-bearing for ffcadmin.org/agentic-os.
    """
    src = (REPO_ROOT / "scripts" / "generate-agentic-os-status.py").read_text(encoding="utf-8")
    assert "sys.stdout.reconfigure(encoding=" in src, (
        "generate-agentic-os-status.py must pin its stdout encoding — it emits issue "
        "titles that contain emoji and is the source of the public status page"
    )


def test_the_guard_is_wired_into_ci():
    """A checker nobody runs is the failure mode this whole class is about."""
    ci = (REPO_ROOT / ".github" / "workflows" / "722-ci.yml").read_text(encoding="utf-8")
    assert "scripts/check-subprocess-encoding.py" in ci, (
        "check-subprocess-encoding.py must run in 722-ci.yml, or the rule is documentation"
    )


# --------------------------------------------------------------------------
# The WRITE side of the same contract (#1499, ledger L318).
#
# Everything above guards the decode: a child's output arriving as cp1252 and
# crashing the reader. This guards the encode, which failed in the one place
# that destroys its own evidence -- the `except AssertionError` handler, where
# the `print` that names the failure raises and takes the module down before any
# FAIL line, and before `sys.exit`, is reached.
# --------------------------------------------------------------------------


def _real_main_block(tree: ast.Module) -> ast.If | None:
    """The module's own top-level `if __name__ == "__main__":`, not a fixture's."""
    for node in tree.body:
        if not isinstance(node, ast.If):
            continue
        test = node.test
        if (
            isinstance(test, ast.Compare)
            and isinstance(test.left, ast.Name)
            and test.left.id == "__name__"
        ):
            return node
    return None


def _is_harden_call(node: ast.stmt) -> bool:
    return (
        isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Call)
        and getattr(node.value.func, "id", None) == "harden_report_streams"
    )


def _reporting_fixture(harden: bool) -> str:
    """A module in this suite's shared reporting shape, with one failing test.

    `harden` is the only difference between the two fixtures, so the pair is a
    controlled experiment on the fix rather than on the fixture.
    """
    call = "    harden_report_streams()\n" if harden else ""
    return (
        "import pathlib\n"
        "import sys\n"
        "\n"
        f"sys.path.insert(0, {str(HERE)!r})\n"
        "from wf_report import harden_report_streams  # noqa: F401\n"
        "\n"
        "\n"
        "def test_a_passes():\n"
        "    pass\n"
        "\n"
        "\n"
        "def test_b_fails():\n"
        f"    assert False, {'alert ' + SIREN + ' title'!r}\n"
        "\n"
        "\n"
        "def test_c_passes():\n"
        "    pass\n"
        "\n"
        "\n"
        'TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_")]\n'
        "\n"
        'if __name__ == "__main__":\n'
        f"{call}"
        "    failures = 0\n"
        "    for t in TESTS:\n"
        "        try:\n"
        "            t()\n"
        '            print(f"  PASS {t.__name__}")\n'
        "        except AssertionError as e:\n"
        "            failures += 1\n"
        '            print(f"  FAIL {t.__name__}: {e}")\n'
        "    sys.exit(1 if failures else 0)\n"
    )


def _run_fixture(harden: bool) -> tuple[int, str]:
    """Run a fixture module on a cp1252 stdout, as a Windows host would.

    `PYTHONIOENCODING=cp1252` reproduces the host exactly: measured here, it
    yields `encoding=cp1252, errors=strict`, which is what a redirected stdout
    gets from the locale on a Windows box. The parent decodes as UTF-8 because
    a hardened child emits pure ASCII and an unhardened one emits a traceback,
    which CPython already writes with a substituting handler.
    """
    with tempfile.TemporaryDirectory(prefix="wf-report-") as tmp:
        module = pathlib.Path(tmp) / "fixture_module.py"
        module.write_text(_reporting_fixture(harden), encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, str(module)],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env={**os.environ, "PYTHONIOENCODING": "cp1252"},
            timeout=60,
        )
    return proc.returncode, proc.stdout


def test_an_unhardened_reporter_loses_the_failure_it_caught():
    """The defect, reproduced -- and the reason the test above it discriminates.

    Without this arm the pair would prove only that a hardened module works,
    which a reporter that always printed FAIL would also satisfy. This asserts
    the untreated shape genuinely fails, so the next test's green is caused by
    the fix and not by the fixture being easy.

    Note which signals are USELESS here: the process still exits non-zero (the
    traceback does that), so an exit-code scorer sees a correct failure, and a
    `grep -c FAIL` scorer sees zero failures. Both are consistent with a green
    module. Only the roster tells the truth.
    """
    code, out = _run_fixture(harden=False)
    assert "  PASS test_a_passes" in out, (
        f"the fixture must get as far as its first test, or it is testing "
        f"something else entirely:\n{out}"
    )
    assert "UnicodeEncodeError" in out, (
        f"the unhardened reporter must die encoding the FAIL line -- if it did "
        f"not, this host cannot reproduce the defect and the next test proves "
        f"nothing:\n{out}"
    )
    assert "  FAIL test_b_fails" not in out, (
        f"the whole finding is that the FAIL line never arrives:\n{out}"
    )
    assert "  PASS test_c_passes" not in out, (
        f"the reporter dies mid-roster, so tests after the failure are never "
        f"attempted -- that truncation is the only honest tell:\n{out}"
    )
    assert code != 0, out


def test_a_hardened_reporter_names_the_failure_on_a_cp1252_stream():
    """#1499 AC1 and AC3: the FAIL line arrives, the roster completes, and the
    exit code is still the loop's and not a traceback's."""
    code, out = _run_fixture(harden=True)
    assert "  FAIL test_b_fails" in out, (
        f"a hardened reporter must name the failing test whatever the message "
        f"contains:\n{out}"
    )
    assert "UnicodeEncodeError" not in out, f"nothing should raise any more:\n{out}"
    for expected in ("  PASS test_a_passes", "  PASS test_c_passes"):
        assert expected in out, (
            f"the whole roster must run -- a test AFTER the failure is exactly "
            f"what the crash used to eat: {expected!r} missing from:\n{out}"
        )
    assert code == 1, (
        f"the exit code must come from `sys.exit(1 if failures else 0)`, not "
        f"from a dying interpreter; got {code}:\n{out}"
    )
    assert "0001f6a8" in out.lower(), (
        f"the substituted character must still name its codepoint, or the "
        f"message is reported but no longer diagnosable:\n{out}"
    )


def test_every_reporting_module_hardens_its_streams_before_it_reports():
    """#1499 AC2: the reach of the fix, asserted rather than claimed.

    The hole was never one module -- it was a shape pasted into every module,
    and the next module pasted from an old template reopens it. This is the only
    test here that a NEW module can fail, which is the point.

    The call must be the FIRST statement of the `__main__` block: a module that
    hardens after its loop has hardened nothing.

    Read with `ast`, never a line regex, and the reason is a measured bug rather
    than a preference. Three modules here embed a FIXTURE module's source as a
    string literal, and that fixture contains its own `if __name__ ==
    "__main__":`. A regex matches the one inside the string first, so it both
    checks the wrong block and -- when the same regex drives an edit -- injects
    the call into the fixture text, where it runs in a child that never imported
    it and dies with `NameError` while the real module goes unhardened. That is
    how test_run_all_roster.py, test_1290_failure_classification.py and
    test_tool_gated_skips_are_scoped.py broke, and the regex form of this guard
    passed all three.
    """
    checked = 0
    offenders = []
    for path in sorted(HERE.glob("*.py")):
        if path.name in NOT_REPORTING_MODULES:
            continue
        src = path.read_text(encoding="utf-8")
        if not any(marker in src for marker in REPORTING_MARKERS):
            continue
        checked += 1
        if "from wf_report import" not in src:
            offenders.append(f"{path.name}: does not import wf_report")
            continue
        block = _real_main_block(ast.parse(src))
        if block is None or not block.body:
            offenders.append(f"{path.name}: prints a FAIL line but has no __main__ block")
            continue
        first = block.body[0]
        if not _is_harden_call(first):
            got = ast.dump(first)[:120]
            offenders.append(
                f"{path.name}: first statement of __main__ is {got}, "
                f"not harden_report_streams()"
            )
    assert not offenders, (
        "these modules print a FAIL line that can crash the module on a cp1252 "
        "host (#1499, ledger L318). Add `from wf_report import "
        "harden_report_streams` and call it as the first statement of "
        "`__main__`:\n  " + "\n  ".join(offenders)
    )
    # A reach test that reached nothing would pass silently, which is the
    # failure mode this whole module is about. The floor is deliberately well
    # below the real count so that adopting `run_module_tests` -- which hardens
    # internally and so removes the FAIL marker -- cannot turn a cleanup into a
    # red test.
    assert checked >= 100, (
        f"only {checked} reporting modules were examined; the suite has well "
        f"over 100, so the marker test has stopped matching and this guard is "
        f"no longer checking anything"
    )


def test_the_reach_guard_reads_the_real_main_block_not_a_fixture_string():
    """Why the guard above uses `ast`, pinned so the regex cannot come back.

    This is the bug that was actually made, not a hypothetical. Three modules
    embed a fixture module's source as a string literal; a line regex finds the
    fixture's `if __name__ == "__main__":` FIRST. Driving the rollout from that
    regex injected the call into the fixture text -- where it ran in a child
    that had never imported it, raising `NameError` -- while leaving the real
    module unhardened. The regex form of the reach guard then reported all three
    as compliant, because it was reading the same wrong block.

    The fixture below is that exact shape: the call is present in a string and
    absent from the real block.
    """
    src = (
        "RUNNER = '''\n"
        'if __name__ == "__main__":\n'
        "    harden_report_streams()\n"
        "'''\n"
        "\n"
        'if __name__ == "__main__":\n'
        "    failures = 0\n"
    )
    block = _real_main_block(ast.parse(src))
    assert block is not None, "the module's own __main__ block must be found"
    assert not _is_harden_call(block.body[0]), (
        "the guard must read the module's OWN __main__ block -- a fixture "
        "string's copy of the call satisfied the regex form and hid three "
        "genuinely unhardened modules"
    )
    # And the positive control, so this is not merely asserting a negative.
    hardened = src.replace(
        'if __name__ == "__main__":\n    failures = 0\n',
        'if __name__ == "__main__":\n    harden_report_streams()\n    failures = 0\n',
    )
    block = _real_main_block(ast.parse(hardened))
    assert _is_harden_call(block.body[0]), (
        "the same reading must ACCEPT a module whose real block does harden, or "
        "it rejects everything and proves nothing"
    )


def test_the_never_raises_list_excludes_the_handlers_that_can_raise():
    """Why the fix tests a safe-list instead of just `errors == "strict"`.

    `surrogateescape` is the DEFAULT handler on a POSIX host and reads as
    lenient; it substitutes only lone surrogates, so over a cp1252 stream it
    raises on U+1F6A8 exactly as `strict` does. A "strict"-only test would skip
    such a stream and leave it reporting nothing while looking handled.

    Asserted behaviourally, not by restating the list: each handler is actually
    exercised against the character that caused the outage.
    """
    for handler in sorted(wf_report._NEVER_RAISES):
        SIREN.encode("cp1252", handler)  # must not raise
    for handler in ("strict", "surrogateescape"):
        assert handler not in wf_report._NEVER_RAISES, (
            f"{handler!r} is listed as safe but can raise on encode"
        )
        try:
            SIREN.encode("cp1252", handler)
        except UnicodeEncodeError:
            pass
        else:
            raise AssertionError(
                f"{handler!r} encoded U+1F6A8 to cp1252 without raising on this "
                f"host, so the safe-list's reasoning no longer holds"
            )


def test_hardening_a_stream_it_cannot_reconfigure_is_a_silent_no_op():
    """A helper whose job is to keep the reporter alive must never be what
    kills it. A captured `StringIO` has no `reconfigure`, and a module run under
    output capture must not blow up at line one of its `__main__`."""
    saved = (sys.stdout, sys.stderr)
    try:
        sys.stdout = io.StringIO()
        sys.stderr = io.StringIO()
        harden_report_streams()
        captured = (sys.stdout.getvalue(), sys.stderr.getvalue())
    finally:
        sys.stdout, sys.stderr = saved
    assert captured == ("", ""), (
        f"hardening must not write anything of its own; got {captured!r}"
    )


def test_run_all_is_left_alone():
    """#1499 AC5. `run_all.py` was already correct, and the two settings it
    pins are easy to 'tidy' away once a shared helper exists."""
    src = (HERE / "run_all.py").read_text(encoding="utf-8")
    assert "PYTHONIOENCODING" in src, (
        "run_all.py must keep pinning the CHILD's encode -- the parent's decode "
        "alone is not enough (#962)"
    )
    assert "reconfigure" in src, "run_all.py must keep reconfiguring its own streams"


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
            print(f"  FAIL {t.__name__}: {str(e)[:400]}")
    sys.exit(1 if failures else 0)
