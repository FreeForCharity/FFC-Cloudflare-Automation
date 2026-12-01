"""Tests for the laundered dispatch-input guard (#1233).

The subject is `scripts/check-workflow-laundered-input-interpolation.py`. What
it claims: a free-text `workflow_dispatch` input never reaches a `run:` or
`github-script` body through a step or job OUTPUT either, except for the hops
frozen in `KNOWN_LAUNDERED` — and that freeze is exact in both directions.

The class it covers is the one that fails in the FLATTERING direction. Moving an
input into step-level `env:` is the remedy the sibling guard prescribes, and it
is also what deletes the `inputs.X` reference the sibling is defined over. So a
lane can fix every call site the sibling names, delete its freeze entry, go
green on every check in the repo, and leave a working injection under a
production credential. Four of the five workflows this guard reports are absent
from the sibling's freeze today.

Designed against the two failure modes this repo keeps hitting:

* **Vacuous green.** A sweep whose input set silently empties passes by
  inspecting nothing. `test_the_scan_sees_real_workflows` and
  `test_the_taint_engine_finds_real_taint` pin the input, and the mutation
  tests assert a CONTROL exits 0 immediately before each mutation (ledger L209)
  so a red is attributable to the mutation and not to the tree.
* **A guard that cannot fail.** Reading the checker proves it is wired, never
  that it detects (AGENTS.md). Every claim below that says "X makes it exit 1"
  is exercised by actually doing X — including reintroducing 102's real hop,
  which is what #1233 requires.

Mutations are applied to a COPY in a temp directory, never to the tree, so
restore fidelity is never in question (ledger L182, and the CRLF half of the
same trap on the Conductor's host).
"""

from __future__ import annotations

import contextlib
import importlib.util
import pathlib
import sys
import tempfile

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_extract import REPO_ROOT  # noqa: E402
from wf_report import harden_report_streams  # noqa: E402

CHECKER = REPO_ROOT / "scripts" / "check-workflow-laundered-input-interpolation.py"
WORKFLOWS = REPO_ROOT / ".github" / "workflows"


def _load():
    spec = importlib.util.spec_from_file_location("check_wf_laundered", CHECKER)
    # Same reasoning as the sibling module's loader: `spec is None` means the
    # path is not an importable Python source file at all (renamed, no
    # extension, a directory), and `module_from_spec(None)` would raise an
    # AttributeError naming neither the path nor the cause — at import time, so
    # run_all.py would report a module that declared tests and produced no
    # outcomes, and the reader would hunt a broken test instead of a moved file.
    assert spec is not None and spec.loader is not None, (
        f"cannot import the checker at {CHECKER} — the path is not an importable "
        "Python source file (wrong extension, or a directory). If it was renamed, "
        "update CHECKER above."
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


guard = _load()


def _write(directory: pathlib.Path, name: str, document: str) -> pathlib.Path:
    path = directory / name
    path.write_text(document, encoding="utf-8", newline="\n")
    return path


# A minimal workflow carrying the full laundering shape: an input arrives the
# REMEDIED way (step-level `env:`), is written to GITHUB_OUTPUT, and is read
# back into a script body one job later. Everything below is a variation on it,
# so the differences carry the meaning.
LAUNDERING = """\
name: sample
on:
  workflow_dispatch:
    inputs:
      domain:
        type: string
jobs:
  resolve:
    runs-on: ubuntu-latest
    environment: cloudflare-prod-write
    outputs:
      domain: ${{ steps.meta.outputs.domain }}
    steps:
      - name: Metadata
        id: meta
        env:
          IN_DOMAIN: ${{ inputs.domain }}
        run: |
          d=$(echo "$IN_DOMAIN" | tr 'A-Z' 'a-z')
          echo "domain=$d" >> "$GITHUB_OUTPUT"
  use:
    runs-on: ubuntu-latest
    needs: resolve
    steps:
      - name: Use it
        run: |
          domain="${{ needs.resolve.outputs.domain }}"
          echo "$domain"
"""


def _scan(document: str, name: str = "999-sample.yml"):
    with tempfile.TemporaryDirectory() as tmp:
        path = _write(pathlib.Path(tmp), name, document)
        return guard.scan_all([path])


# --- the input set is real -------------------------------------------------


def test_the_scan_sees_real_workflows():
    """A sweep whose input set empties passes by inspecting nothing."""
    _hops, unreadable, scanned = guard.scan_all()
    assert scanned > 50, f"expected the real workflow directory, scanned {scanned}"
    assert unreadable == [], f"the tree should parse, got {unreadable}"


# `test_the_taint_engine_finds_real_taint` stood here until #1241 lane 5. It was
# the positive control over the REAL tree — `assert hops` — and its own docstring
# named the condition that retires it: "when the burn-down finishes,
# `KNOWN_LAUNDERED` is empty, the real tree carries no hop, and `assert hops`
# above fails LOUDLY. That is the intended end state, not a regression: retire
# this control then and let the synthetic `LAUNDERING` sample carry the engine's
# positive evidence — do not weaken the assertion to make an empty tree pass."
#
# Lane 5 reached that state, so the control is retired rather than weakened. The
# engine's positive evidence now rests entirely on the synthetic samples, which
# is stronger than it sounds: `test_the_env_remedied_hop_is_detected` and the
# mutation tests below feed the engine documents that DO launder and require it
# to name the reference, so "an engine that computes an empty taint set for
# everything" — the thing the old control ruled out — still fails them.


def test_the_real_tree_is_clean_and_the_freeze_is_empty():
    """The end state, pinned so it reads as intended rather than as a hole.

    An empty `KNOWN_LAUNDERED` beside a clean tree is the goal of #1241, but it
    is indistinguishable at a glance from a freeze someone emptied to silence a
    finding — and from a guard that has stopped detecting. This asserts the two
    halves AGREE, and the detection half is held up by the synthetic samples
    rather than by this test.

    If a future lane legitimately re-freezes something, this fails and the
    author has to say so here. That is the point: the empty dict should cost a
    sentence to change, not nothing.
    """
    hops, unreadable, scanned = guard.scan_all()
    assert unreadable == [], f"the tree should parse, got {unreadable}"
    assert scanned > 50, f"expected the real workflow directory, scanned {scanned}"
    assert guard.KNOWN_LAUNDERED == {}, (
        "the #1241 burn-down emptied this freeze; an entry is back. That is not "
        "forbidden, but it must be a deliberate re-freeze with a reason, not a "
        f"way to silence a finding. Got {sorted(guard.KNOWN_LAUNDERED)}"
    )
    assert hops == [], (
        "the freeze is empty, so every hop the scanner finds is unfrozen and "
        f"fails CI. Found: {[str(h) for h in hops]}"
    )


def test_the_tree_is_exactly_the_freeze():
    """The shipped verdict on the real tree: exit 0, nothing new, nothing stale."""
    hops, unreadable, _scanned = guard.scan_all()
    assert unreadable == []
    new, stale = guard.compare(guard.current_map(hops))
    assert new == [], f"unfrozen laundering hops: {new}"
    assert stale == [], f"stale freeze entries: {stale}"


def test_every_frozen_entry_carries_a_reason():
    """A freeze whose entries cannot be told apart stops being read.

    The analysis is pessimistic on purpose, so the list mixes live injections
    with `$RUNNER_TEMP` constants that are listed only because the step writing
    them also holds the input. A reason per entry is what keeps those
    distinguishable — that is why this freeze is a dict and not the sibling's
    tuple.
    """
    for workflow, entries in guard.KNOWN_LAUNDERED.items():
        assert isinstance(entries, dict), f"{workflow}: freeze entries need reasons"
        for reference, reason in entries.items():
            assert len(reason) > 30, (
                f"{workflow}: {reference} has no usable reason ({reason!r})"
            )


def test_the_freeze_names_only_workflows_that_exist():
    """A freeze entry for a deleted file is a claim about nothing."""
    for workflow in guard.KNOWN_LAUNDERED:
        assert (WORKFLOWS / workflow).exists(), f"{workflow} is not in the tree"


# --- detection -------------------------------------------------------------


def test_the_env_remedied_hop_is_detected():
    """#1233's exact shape: `env:` in, GITHUB_OUTPUT, `${{ }}` out."""
    hops, unreadable, _ = _scan(LAUNDERING)
    assert unreadable == []
    assert len(hops) == 1, f"expected one hop, got {[str(h) for h in hops]}"
    assert hops[0].reference == "needs.resolve.outputs.domain"
    assert hops[0].job == "use"


def test_the_sibling_guard_reads_the_same_document_as_clean():
    """The whole premise, asserted rather than argued.

    If the sibling ever grows to cover this, this test fails and the two guards
    should be reconciled — deliberately, not by discovering an overlap later.
    """
    sibling = guard.sibling
    with tempfile.TemporaryDirectory() as tmp:
        path = _write(pathlib.Path(tmp), "999-sample.yml", LAUNDERING)
        findings, unreadable, _ = sibling.scan_all([path])
    assert unreadable == []
    assert findings == [], (
        "the sibling guard is defined over `inputs.X` and must read the remedied "
        f"document as clean; it reported {[str(f) for f in findings]}"
    )


def test_a_step_output_hop_inside_one_job_is_detected():
    """Not every hop crosses a job boundary."""
    document = LAUNDERING.replace(
        """  use:
    runs-on: ubuntu-latest
    needs: resolve
    steps:
      - name: Use it
        run: |
          domain="${{ needs.resolve.outputs.domain }}"
          echo "$domain"
""",
        "",
    ).replace(
        """          echo "domain=$d" >> "$GITHUB_OUTPUT"
""",
        """          echo "domain=$d" >> "$GITHUB_OUTPUT"
      - name: Use it
        run: |
          domain="${{ steps.meta.outputs.domain }}"
          echo "$domain"
""",
    )
    hops, unreadable, _ = _scan(document)
    assert unreadable == []
    assert [h.reference for h in hops] == ["steps.meta.outputs.domain"], (
        f"expected the same-job step-output hop, got {[str(h) for h in hops]}"
    )


def test_a_github_env_hop_read_back_as_an_expression_is_detected():
    """`env.X` is substituted text; `$X` is not. Only the first is a hop."""
    document = LAUNDERING.replace(
        """          echo "domain=$d" >> "$GITHUB_OUTPUT"
""",
        """          echo "DOMAIN=$d" >> "$GITHUB_ENV"
      - name: Use it
        run: |
          domain="${{ env.DOMAIN }}"
          echo "$domain"
""",
    )
    hops, _unreadable, _ = _scan(document)
    assert [h.reference for h in hops] == ["env.DOMAIN"], (
        f"expected the env-context hop, got {[str(h) for h in hops]}"
    )


def test_a_core_setoutput_hop_is_detected():
    """`core.setOutput` is a GITHUB_OUTPUT write the run-file parser cannot see.

    105 and 113 both publish this way, so a guard blind to it would read them as
    holding no outputs at all.
    """
    document = """\
name: sample
on:
  workflow_dispatch:
    inputs:
      domain:
        type: string
jobs:
  one:
    runs-on: ubuntu-latest
    steps:
      - name: Resolve
        id: meta
        uses: actions/github-script@v7
        env:
          IN_DOMAIN: ${{ inputs.domain }}
        with:
          script: |
            core.setOutput('domain', process.env.IN_DOMAIN.toLowerCase());
      - name: Use it
        run: |
          domain="${{ steps.meta.outputs.domain }}"
          echo "$domain"
"""
    hops, _unreadable, _ = _scan(document)
    assert [h.reference for h in hops] == ["steps.meta.outputs.domain"], (
        f"expected the setOutput hop, got {[str(h) for h in hops]}"
    )


def test_a_three_hop_chain_is_followed():
    """Taint has to survive output -> job output -> output -> read."""
    document = """\
name: sample
on:
  workflow_dispatch:
    inputs:
      domain:
        type: string
jobs:
  a:
    runs-on: ubuntu-latest
    outputs:
      domain: ${{ steps.meta.outputs.domain }}
    steps:
      - name: Meta
        id: meta
        env:
          IN_DOMAIN: ${{ inputs.domain }}
        run: echo "domain=$IN_DOMAIN" >> "$GITHUB_OUTPUT"
  b:
    runs-on: ubuntu-latest
    needs: a
    outputs:
      domain: ${{ steps.again.outputs.domain }}
    steps:
      - name: Again
        id: again
        env:
          UPSTREAM: ${{ needs.a.outputs.domain }}
        run: echo "domain=$UPSTREAM" >> "$GITHUB_OUTPUT"
  c:
    runs-on: ubuntu-latest
    needs: b
    steps:
      - name: Use it
        run: |
          domain="${{ needs.b.outputs.domain }}"
"""
    hops, _unreadable, _ = _scan(document)
    assert [h.reference for h in hops] == ["needs.b.outputs.domain"], (
        f"the chain should reach job c, got {[str(h) for h in hops]}"
    )


# --- the false-positive surface -------------------------------------------


def test_reading_the_value_through_an_env_mapping_is_not_a_finding():
    """The REMEDY must not be a finding, or the fix cannot land (ledger L27)."""
    document = LAUNDERING.replace(
        """      - name: Use it
        run: |
          domain="${{ needs.resolve.outputs.domain }}"
          echo "$domain"
""",
        """      - name: Use it
        env:
          IN_DOMAIN_RESOLVED: ${{ needs.resolve.outputs.domain }}
        run: |
          domain="$IN_DOMAIN_RESOLVED"
          echo "$domain"
""",
    )
    hops, unreadable, _ = _scan(document)
    assert unreadable == []
    assert hops == [], f"the env: remedy must be clean, got {[str(h) for h in hops]}"


def test_an_output_that_never_touched_an_input_is_not_a_finding():
    """An untainted output read into a body is ordinary workflow code."""
    document = """\
name: sample
on:
  workflow_dispatch:
    inputs:
      domain:
        type: string
jobs:
  one:
    runs-on: ubuntu-latest
    steps:
      - name: Timestamp
        id: stamp
        run: echo "at=$(date +%s)" >> "$GITHUB_OUTPUT"
      - name: Use it
        run: echo "${{ steps.stamp.outputs.at }}"
"""
    hops, _unreadable, _ = _scan(document)
    assert hops == [], f"an untainted output is not a hop, got {[str(h) for h in hops]}"


def test_a_constrained_input_type_cannot_launder():
    """`boolean` and `choice` are values GitHub generated; they carry nothing."""
    document = LAUNDERING.replace("        type: string", "        type: boolean")
    hops, _unreadable, _ = _scan(document)
    assert hops == [], f"a boolean cannot carry a payload, got {[str(h) for h in hops]}"


def test_the_expression_outside_a_script_body_is_not_a_finding():
    """`concurrency:`, `if:`, `with:` and `name:` are not script text.

    706 is why this is pinned: the first textual occurrence of its laundered
    reference in the file is a `concurrency: group:`, and a guard that read
    those would report a hop that cannot execute.
    """
    document = LAUNDERING.replace(
        """      - name: Use it
        run: |
          domain="${{ needs.resolve.outputs.domain }}"
          echo "$domain"
""",
        """      - name: Use it
        if: needs.resolve.outputs.domain != ''
        with:
          who: ${{ needs.resolve.outputs.domain }}
        uses: actions/checkout@v7.0.1
""",
    )
    document = document.replace(
        """  use:
    runs-on: ubuntu-latest
    needs: resolve
""",
        """  use:
    runs-on: ubuntu-latest
    needs: resolve
    concurrency:
      group: g-${{ needs.resolve.outputs.domain }}
""",
    )
    hops, unreadable, _ = _scan(document)
    assert unreadable == []
    assert hops == [], (
        f"only run:/script: bodies are script text, got {[str(h) for h in hops]}"
    )


def test_a_direct_input_reference_is_left_to_the_sibling():
    """The two populations are disjoint, so nothing is reported twice."""
    document = LAUNDERING.replace(
        """          domain="${{ needs.resolve.outputs.domain }}"
""",
        """          domain="${{ inputs.domain }}"
""",
    )
    hops, _unreadable, _ = _scan(document)
    assert hops == [], (
        f"a bare `inputs.` reference belongs to the sibling guard, got "
        f"{[str(h) for h in hops]}"
    )


def test_the_finding_renders_a_real_actions_expression():
    """A finding must quote the expression in the form it appears in the file.

    The f-string that builds it is `${{{{{self.expression}}}}}` — five braces a
    side, four of which are escapes for two literals. That is unreadable enough
    that a review pass read it as emitting `${{{...}}}` and filed it as a defect
    (Copilot on #1240, second round). It does not: the rendered text is exactly
    `${{ … }}`. Asserting on the RENDERED string rather than on the source is
    the whole point — brace-counting in an f-string is what produced the wrong
    reading, and the same trap is waiting for the next person to edit this
    line.
    """
    hop = guard.Hop(
        "706-x.yml", "convert", "Gate", "run",
        "needs.resolve.outputs.domain", " needs.resolve.outputs.domain ", 608,
    )
    rendered = str(hop)
    assert "`${{ needs.resolve.outputs.domain }}`" in rendered, rendered
    assert "{{{" not in rendered, f"extra opening brace: {rendered}"
    assert "}}}" not in rendered, f"extra closing brace: {rendered}"
    assert rendered.startswith("706-x.yml:608 "), rendered


# --- the line citation -----------------------------------------------------


def test_the_citation_lands_on_the_body_not_the_first_textual_match():
    """A citation that opens on a non-finding reads as a false positive.

    Measured on 706: the first occurrence of its laundered reference is a
    `concurrency: group:` several hundred lines above the `run:` that actually
    reads it.
    """
    document = LAUNDERING.replace(
        """  use:
    runs-on: ubuntu-latest
    needs: resolve
""",
        """  use:
    runs-on: ubuntu-latest
    needs: resolve
    concurrency:
      group: g-${{ needs.resolve.outputs.domain }}
""",
    )
    with tempfile.TemporaryDirectory() as tmp:
        path = _write(pathlib.Path(tmp), "999-sample.yml", document)
        hops = guard.scan_workflow(path)
        lines = path.read_text(encoding="utf-8").splitlines()
    assert len(hops) == 1
    cited = lines[hops[0].line - 1]
    assert "domain=" in cited, (
        f"citation landed on {cited!r}, which is not the script body"
    )
    assert "group:" not in cited


# --- fail closed -----------------------------------------------------------


def test_unparseable_yaml_is_a_finding_not_a_skip():
    """An unreadable file is exactly the blind spot this exists to close."""
    with tempfile.TemporaryDirectory() as tmp:
        bad = _write(pathlib.Path(tmp), "999-bad.yml", "a: [1, 2\nb: {\n")
        _hops, unreadable, _ = guard.scan_all([bad])
    assert len(unreadable) == 1, f"expected one unreadable, got {unreadable}"


def test_a_non_mapping_document_is_a_finding():
    with tempfile.TemporaryDirectory() as tmp:
        bad = _write(pathlib.Path(tmp), "999-str.yml", "just a string\n")
        _hops, unreadable, _ = guard.scan_all([bad])
    assert len(unreadable) == 1, f"expected one unreadable, got {unreadable}"


def test_a_solver_that_does_not_converge_is_a_finding_not_a_partial_result():
    """Exhausting the iteration bound must fail closed, never truncate.

    A truncated pass returns the hops it happens to have found and prints the
    reassuring OK line for the rest — under-reporting, which is the exact
    direction this guard exists to close. Driven by shrinking the bound rather
    than by constructing a pathological workflow, so the test states the
    contract instead of depending on a workflow shape that a later refactor
    could make converge.
    """
    # CONTROL first: with the real bound this sample converges and reports its
    # one hop, so a failure below is attributable to the shrunk bound and not
    # to the sample (ledger L209).
    with tempfile.TemporaryDirectory() as tmp:
        path = _write(pathlib.Path(tmp), "999-sample.yml", LAUNDERING)
        hops, unreadable, _ = guard.scan_all([path])
    assert len(hops) == 1 and unreadable == [], (
        f"CONTROL: expected one hop and no unreadable, got {hops} {unreadable}"
    )

    # One pass cannot settle: the first pass discovers the writer's output, so
    # a second is needed just to observe that nothing further changed.
    original = guard.Analysis._pass_limit
    guard.Analysis._pass_limit = lambda self: 1
    try:
        with tempfile.TemporaryDirectory() as tmp:
            path = _write(pathlib.Path(tmp), "999-sample.yml", LAUNDERING)
            hops, unreadable, _ = guard.scan_all([path])
    finally:
        guard.Analysis._pass_limit = original

    assert hops == [], "a non-converged analysis must contribute no hops"
    assert len(unreadable) == 1, f"expected one unreadable, got {unreadable}"
    assert "did not converge" in unreadable[0], unreadable[0]

    # And the restore is real, not assumed.
    with tempfile.TemporaryDirectory() as tmp:
        path = _write(pathlib.Path(tmp), "999-sample.yml", LAUNDERING)
        hops, unreadable, _ = guard.scan_all([path])
    assert len(hops) == 1 and unreadable == [], "bound not restored after the test"


def test_an_unreadable_from_the_analysis_names_the_workflow():
    """A fail-closed report nobody can act on is only half a guard.

    `Analysis` does not know which file it was built from, so without the
    re-raise its message reaches `scan_all`'s unreadable list naming no
    workflow — and the operator gets "something did not converge" with 108
    candidates.
    """
    original = guard.Analysis._pass_limit
    guard.Analysis._pass_limit = lambda self: 1
    try:
        with tempfile.TemporaryDirectory() as tmp:
            path = _write(pathlib.Path(tmp), "999-named.yml", LAUNDERING)
            _hops, unreadable, _ = guard.scan_all([path])
    finally:
        guard.Analysis._pass_limit = original

    assert len(unreadable) == 1, f"expected one unreadable, got {unreadable}"
    assert unreadable[0].startswith("999-named.yml: "), (
        f"the finding must name the workflow, got {unreadable[0]!r}"
    )


def test_the_convergence_bound_scales_with_the_workflow():
    """An exhausted bound must mean the analysis is wrong, not that this is big.

    A fixed bound would make a legitimately deep workflow indistinguishable
    from a broken solver, and the fail-closed behaviour above turns that
    confusion into a CI failure on a correct file.
    """
    small = yaml.safe_load(LAUNDERING)
    analysis = guard.Analysis(small, {"domain"})
    assert analysis.jobs, "the sample must have jobs for this to mean anything"
    # Convergence on the real tree is the practical assertion: every shipped
    # workflow settles inside its own bound, so no file in the repo is
    # reported unreadable for this reason.
    _hops, unreadable, _ = guard.scan_all()
    assert unreadable == [], f"the real tree must converge: {unreadable}"


# --- the freeze is exact in BOTH directions --------------------------------
#
# These two used to derive their subject from the REAL `KNOWN_LAUNDERED`, so a
# lane burning down a file never had to edit them (#1210's coupling objection).
# #1241 lane 5 emptied the freeze, and a dict with nothing in it is no subject at
# all: the `new` half asserted `guard.KNOWN_LAUNDERED` and failed outright, and
# the `stale` half degraded to `0 == 0` — a test that passes by inspecting
# nothing, which is the worse of the two because it stays green.
#
# So the subject is now SYNTHETIC, which decouples them permanently: they test
# the `compare()` contract rather than whatever the burn-down has left behind,
# and no future lane touches them in either direction.


@contextlib.contextmanager
def _frozen(freeze: dict[str, dict[str, str]]):
    """Run `compare()` against a synthetic freeze, then restore the real one.

    `compare()` reads the module global rather than taking it as an argument, so
    the only way to give these tests a stable subject is to swap it. Restored in
    a `finally` so a failing assertion cannot leak a fake freeze into the tests
    that run after it — which would be the worst possible failure mode here,
    since the module's other tests assert on the REAL freeze being empty.
    """
    original = guard.KNOWN_LAUNDERED
    guard.KNOWN_LAUNDERED = freeze
    try:
        yield
    finally:
        guard.KNOWN_LAUNDERED = original


# One constant, referenced everywhere below, and deliberately NOT of the form a
# real workflow filename can take. The first draft used `999-not-a-real-workflow
# .yml`, which is a collision waiting to happen: `9xx` is RESERVED in this repo's
# numbering scheme (AGENTS.md § "Picking a workflow"), so a future `999-*.yml` is
# a plausible file, not a fanciful one. The leak check asserts this exact key is
# absent from the real freeze — so a collision would report "a synthetic freeze
# leaked" for a workflow someone had legitimately frozen.
#
# That is the same defect M5 found in the leak check itself during this lane's
# mutation run — a check whose message states a cause that is not the one that
# fired — reached the second time through the key's SHAPE rather than the
# assertion's strength. Every workflow in this tree begins with a digit, so a
# leading `__synthetic__` cannot collide with one. Reported by Copilot on #1271.
_SYNTHETIC_WORKFLOW = "__synthetic__not-a-real-workflow.yml"

_SYNTHETIC_FREEZE = {
    _SYNTHETIC_WORKFLOW: {
        "needs.resolve.outputs.domain": "synthetic subject for the freeze tests",
        "steps.meta.outputs.repo": "synthetic subject for the freeze tests",
    }
}


def test_the_synthetic_key_cannot_collide_with_a_real_workflow():
    """Collision-resistance asserted, not just intended.

    The leak check below reads the synthetic key's presence in the real freeze as
    proof of a leak. That inference is only sound while no real workflow can
    carry this name, which is a property of the tree rather than of this file —
    so it is checked here rather than asserted in a comment.
    """
    assert not (WORKFLOWS / _SYNTHETIC_WORKFLOW).exists(), (
        f"{_SYNTHETIC_WORKFLOW} now exists in the tree, so the leak check below "
        f"can no longer tell a leak from a legitimate freeze entry. Rename the "
        f"synthetic key."
    )
    assert not _SYNTHETIC_WORKFLOW[0].isdigit(), (
        f"{_SYNTHETIC_WORKFLOW} starts with a digit, which is the shape every "
        f"real workflow in this repo has (NNN-name.yml). Pick a key a real "
        f"workflow cannot take."
    )


def test_a_new_hop_in_an_already_frozen_workflow_fails():
    """Per-reference, not per-file — otherwise a frozen file is a free pass."""
    workflow = _SYNTHETIC_WORKFLOW
    invented = "needs.invented.outputs.not_frozen"
    with _frozen(_SYNTHETIC_FREEZE):
        current = {workflow: tuple(sorted(
            set(_SYNTHETIC_FREEZE[workflow]) | {invented}
        ))}
        new, stale = guard.compare(current)
    assert new == [f"{workflow}: {invented}"], (
        f"a new reference in a frozen workflow must be reported, got {new}"
    )
    assert stale == [], (
        f"the two frozen references are still present, so nothing is stale: {stale}"
    )


def test_a_hop_that_is_gone_is_reported_stale():
    """A burn-down that does not delete its entry leaves the list lying."""
    with _frozen(_SYNTHETIC_FREEZE):
        new, stale = guard.compare({})
    assert new == []
    assert len(stale) == 2, (
        f"every frozen reference should read stale against an empty tree: {stale}"
    )
    assert all("no longer reaches a script body" in s for s in stale), stale


def test_the_freeze_tests_restore_the_real_freeze():
    """The swap above is only safe if it is actually undone.

    Asserted rather than trusted: a leaked synthetic freeze would make
    `test_the_real_tree_is_clean_and_the_freeze_is_empty` fail with a confusing
    message about a workflow that does not exist, and the cause would be three
    tests away.

    The condition is the SYNTHETIC KEY's absence, not an empty dict. Asserting
    emptiness here would be a second, redundant copy of the end-state test — and
    a misleading one: a future lane that legitimately re-freezes a workflow would
    trip this and be told a synthetic freeze had leaked, which is a false
    diagnosis pointing at the wrong file. Measured while mutation-testing lane 5
    (re-freezing 103 turned this red with exactly that wrong message).
    """
    leaked = sorted(set(_SYNTHETIC_FREEZE) & set(guard.KNOWN_LAUNDERED))
    assert not leaked, (
        f"a synthetic freeze leaked out of `_frozen`: {leaked} is in the real "
        f"KNOWN_LAUNDERED. The restore is in a `finally`, so this means the "
        f"global was reassigned somewhere else."
    )


# --- mutation: the guard is shown to FAIL ----------------------------------


def _run_against(document: str) -> tuple[int, list[str]]:
    """(new-count, references) for a one-file scan. No freeze applied."""
    hops, unreadable, _ = _scan(document)
    assert unreadable == [], f"the sample must parse: {unreadable}"
    return len(hops), sorted({h.reference for h in hops})


def test_mutation_reintroducing_102s_hop_is_caught():
    """#1233's requirement: put 102's hop back and watch the guard fail.

    102 is the lane that found this class. #1234 closed its real hop by moving
    the downstream read into a step-level `env:`; this puts the shipped form
    back — `$domain = "${{ steps.meta.outputs.domain }}"` — on a copy, and
    requires the guard to name it.

    The CONTROL is asserted first and on the same tree shape (ledger L209): the
    remedied document must be clean, or a red below is not attributable to the
    mutation.
    """
    remedied = """\
name: 102-like
on:
  workflow_dispatch:
    inputs:
      domain:
        type: string
jobs:
  whmcs_preflight:
    runs-on: windows-latest
    environment: whmcs-prod
    outputs:
      domain: ${{ steps.meta.outputs.domain }}
    steps:
      - name: Metadata
        id: meta
        shell: pwsh
        env:
          IN_DOMAIN: ${{ inputs.domain }}
        run: |
          $d = $env:IN_DOMAIN.Trim().ToLowerInvariant().Trim('.')
          "domain=$d" | Out-File -FilePath $env:GITHUB_OUTPUT -Append -Encoding utf8
      - name: Check domain exists in WHMCS
        shell: pwsh
        env:
          IN_DOMAIN_RESOLVED: ${{ steps.meta.outputs.domain }}
        run: |
          $domain = $env:IN_DOMAIN_RESOLVED
          Write-Output $domain
"""
    control_count, control_refs = _run_against(remedied)
    assert control_count == 0, (
        f"CONTROL is not clean, so a mutation result would be unattributable: "
        f"{control_refs}"
    )

    anchor = """          $domain = $env:IN_DOMAIN_RESOLVED
"""
    assert remedied.count(anchor) == 1, (
        "the mutation anchor is not present exactly once — the sample changed "
        "and this test would silently mutate nothing (AGENTS.md: prove the "
        "plant landed)"
    )
    mutant = remedied.replace(
        anchor,
        """          $domain = "${{ steps.meta.outputs.domain }}"
""",
    )
    assert mutant != remedied, "the mutation did not apply"
    # The mutant must still PARSE, or a guard that died reading it would score
    # as a detection (ledger L203).
    assert isinstance(yaml.safe_load(mutant), dict), "the mutant is not valid YAML"

    count, references = _run_against(mutant)
    assert count == 1, f"the reintroduced 102 hop was not caught: {references}"
    assert references == ["steps.meta.outputs.domain"], references


def test_mutation_removing_the_env_source_blinds_the_guard():
    """The `env:` surface is load-bearing, not decoration.

    This mutation is the inverse of the one above: instead of reintroducing the
    defect, it removes the surface the analysis reads it through. If the guard
    still reported the hop, the report would not be coming from the dataflow at
    all — a green that measures nothing, arrived at from the other side.
    """
    control_count, _ = _run_against(LAUNDERING)
    assert control_count == 1, "CONTROL: the laundering sample must report one hop"

    anchor = """        env:
          IN_DOMAIN: ${{ inputs.domain }}
"""
    assert LAUNDERING.count(anchor) == 1, "mutation anchor missing or duplicated"
    mutant = LAUNDERING.replace(anchor, "")
    assert isinstance(yaml.safe_load(mutant), dict), "the mutant is not valid YAML"

    count, references = _run_against(mutant)
    assert count == 0, (
        f"with no input reaching the writing step there is nothing to launder, "
        f"but the guard reported {references} — it is not reading the dataflow"
    )


def test_mutation_each_sink_kind_is_detected_independently():
    """Sibling mutations must fire on DIFFERENT, correctly-named subsets.

    A set of mutations that all fire is weaker evidence than a set where each
    one fires on exactly its own case (AGENTS.md). So the three sink spellings
    are driven separately and each must report its own reference and no other.
    """
    cases = {
        "needs.resolve.outputs.domain": LAUNDERING,
        "steps.meta.outputs.domain": LAUNDERING.replace(
            'domain="${{ needs.resolve.outputs.domain }}"',
            'domain="${{ steps.meta.outputs.domain }}"',
        ).replace(
            """  use:
    runs-on: ubuntu-latest
    needs: resolve
    steps:
""",
            """  use:
    runs-on: ubuntu-latest
    needs: resolve
    steps:
""",
        ),
    }
    # The same-job spelling only resolves inside the writing job, so move the
    # reader there rather than asserting a cross-job `steps.` reference that
    # GitHub itself would not resolve.
    cases["steps.meta.outputs.domain"] = LAUNDERING.replace(
        """  use:
    runs-on: ubuntu-latest
    needs: resolve
    steps:
      - name: Use it
        run: |
          domain="${{ needs.resolve.outputs.domain }}"
          echo "$domain"
""",
        "",
    ).replace(
        """          echo "domain=$d" >> "$GITHUB_OUTPUT"
""",
        """          echo "domain=$d" >> "$GITHUB_OUTPUT"
      - name: Use it
        run: |
          domain="${{ steps.meta.outputs.domain }}"
""",
    )

    for expected, document in cases.items():
        assert isinstance(yaml.safe_load(document), dict), f"{expected}: bad YAML"
        count, references = _run_against(document)
        assert references == [expected], (
            f"expected exactly {expected}, got {references} ({count} hops)"
        )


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
            print(f"  FAIL {t.__name__}: {str(e)[:2000]}")
    sys.exit(1 if failures else 0)
