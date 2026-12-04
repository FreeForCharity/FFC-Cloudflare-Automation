r"""The GLOB class is pinned to a MEASURED action version, not to a character list (#1380 AC2).

WHAT #1380 ASKED FOR AND WHAT WAS STILL MISSING
    Every artifact-selector lane rejects exactly `*`, `?`, `[` and `]` in a
    free-text input that an `actions/upload-artifact` step re-reads raw in its
    `path:`. That set is correct because the globber reading `path:` has brace
    expansion and extglobs disabled -- `nobrace: true` / `noext: true` in
    `@actions/glob`'s minimatch options -- which is a fact about a THIRD-PARTY
    package that nothing in this tree could fail on.

    AC1 wrote the reason beside each guard (shipped on #1423). AC2 recorded that
    both measurements behind it were of the STANDALONE `@actions/glob@0.7.0`,
    not of the compiled copy `actions/upload-artifact` ships, and asked for that
    gap to be closed or written down. It was neither, for 64 days.

WHAT CLOSING IT MEASURED, AND THE CORRECTION IT CARRIES
    `actions/upload-artifact@v7` = package 7.0.2, `dist/upload/index.js`,
    4,452,820 bytes, sha256 `c0e58b24...`. The whole bundle contains exactly ONE
    `nobrace: true` and ONE `noext: true`, both in the concatenated
    `@actions/glob/lib/internal-pattern.js` options object, and the raw input
    reaches it unsplit: `getInput(Inputs.Path)` -> `searchPath` ->
    `findFilesToUpload` -> `create(searchPath, getDefaultGlobOptions(...))`.

    That bundle pins `@actions/glob` at `^0.6.1` -- a different version line
    from the 0.7.0 both prior measurements used, i.e. the evidence was about a
    version the runner does not run. Re-probed at 0.6.1 with v7's own option
    defaults, braces and extglobs still expand to nothing while both controls
    hit, so the guard set is right and now right about the right version. Two of
    v7's defaults differ from what those probes assumed, both AGAINST relaxing
    the set: `implicitDescendants: true` (a directory payload takes a subtree,
    not a file) and `excludeHiddenFiles: true`, which does NOT protect the
    dot-path payload the guards cite.

WHY THE PIN IS ON THE ACTION REF AND NOT ON THE PACKAGE
    #1380's own finding: this repo has no `@actions/glob` dependency, so a test
    reading `node_modules/@actions/glob/...` SKIPS in CI -- leaving the fact
    asserted nowhere while reading in a PR as though it were pinned. The
    assertable thing is tree-local: the action version whose bundled globber was
    measured. A bump at an artifact-selector site is the only way the character
    list can silently stop being sufficient, and a bump is visible here.

    The pin cannot see bytes moving WITHIN a major tag -- every site reads
    `@v7`, a floating tag -- and that limit is stated rather than papered over.
    It is a tripwire on the change a human makes, not a supply-chain monitor.

EVERY CASE IS PURE PYTHON OVER THE CHECKER
    No network, no npm, no PowerShell host, so tool absence cannot turn "could
    not run" into "everything passed" (#1182). The re-measurement recipe lives
    in the checker's docstring for exactly that reason.
"""

from __future__ import annotations

import importlib.util
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_report import harden_report_streams

_CHECKER_PATH = (
    pathlib.Path(__file__).resolve().parents[2]
    / "scripts"
    / "check-workflow-artifact-path-input-guards.py"
)
_spec = importlib.util.spec_from_file_location("artifact_path_guard_1380", _CHECKER_PATH)
assert _spec is not None and _spec.loader is not None, (
    f"cannot infer an importer for the #1422 checker at {_CHECKER_PATH} "
    f"(exists={_CHECKER_PATH.exists()}) — every assertion in this module is "
    f"stated against that checker, so name the path rather than failing on a "
    f"None attribute"
)
guard = importlib.util.module_from_spec(_spec)
# Registered BEFORE exec: `@dataclass` resolves the class's own module out of
# `sys.modules` (same note as test_1422 / test_1150).
sys.modules[_spec.name] = guard
_spec.loader.exec_module(guard)

WORKFLOW_DIR = pathlib.Path(__file__).resolve().parents[2] / ".github" / "workflows"

# A sample of the lanes that must appear in the ref census. Named rather than
# counted: a count passes on a walk that found the wrong 17 sites, and the whole
# point of this module is that a check which finds no sites passes vacuously.
EXPECTED_IN_CENSUS = (
    "201-whmcs-export-domains.yml",
    "213-whmcs-zeffy-payments-import-draft.yml",
    "218-whmcs-siteslist-reconciliation.yml",
    "601-wpmudev-export-sites.yml",
    "802-candid-essentials-search.yml",
)

# The ref every site pins today. If this changes, the measurement changes with
# it -- that coupling is the deliverable.
MEASURED_REF = "v7"


def test_every_artifact_selector_site_pins_a_measured_ref():
    """The whole-tree verdict, which is the check CI runs."""
    refs, unreadable = guard.artifact_action_refs()
    assert not unreadable, f"workflows that would not parse: {unreadable}"
    findings = guard.unmeasured_refs(refs)
    assert not findings, (
        f"artifact-selector site(s) on an unmeasured actions/upload-artifact "
        f"ref: {findings}. Re-measure the bundled @actions/glob options for the "
        f"new ref (recipe in the checker's docstring) and record them in "
        f"MEASURED_UPLOAD_ARTIFACT_REFS in the same PR."
    )
    assert set(refs) == {MEASURED_REF}, (
        f"the tree pins {sorted(refs)} at its artifact-selector sites, not "
        f"just {MEASURED_REF!r} — each distinct ref needs its own measurement"
    )


def test_the_census_is_not_empty_and_names_the_known_lanes():
    """A ref check over zero sites passes while saying nothing.

    This is the failure mode the function exists to avoid, so it is asserted
    directly rather than trusted: every lane that is known to hand a free-text
    input to an artifact selector must appear.
    """
    refs, _ = guard.artifact_action_refs()
    seen = {site.split(":")[0] for sites in refs.values() for site in sites}
    for workflow in EXPECTED_IN_CENSUS:
        assert workflow in seen, (
            f"{workflow} hands a free-text input to an upload-artifact path: "
            f"but is absent from the ref census, so the pin does not cover it. "
            f"Saw: {sorted(seen)}"
        )


def test_the_ref_walk_sees_sites_that_scan_cannot():
    """Why this is a second function and not a field on `scan`'s result.

    `scan` returns only sites MISSING a guard class. With the freeze empty that
    is the empty list on a healthy tree — so a ref check derived from it would
    report nothing on a tree whose every selector had just been bumped to an
    unmeasured action version.
    """
    sites, _ = guard.scan()
    refs, _ = guard.artifact_action_refs()
    assert not sites, (
        f"the tree has unguarded artifact-selector sites, which makes this "
        f"case unable to show the difference it is about: {[s.describe() for s in sites]}"
    )
    assert sum(len(v) for v in refs.values()) > 0, (
        "`scan` found nothing (correct) and the ref walk found nothing either, "
        "so the pin is vacuous on this tree"
    )


def test_an_unmeasured_ref_is_a_finding():
    """The pre-fix control: does the check discriminate, or is it merely quiet?"""
    findings = guard.unmeasured_refs(
        {"v8": ["999-brand-new.yml: job 'x' step 'Upload'"]}
    )
    assert len(findings) == 1, f"a bump to an unmeasured ref was not reported: {findings}"
    assert "@v8" in findings[0], f"the finding does not name the ref: {findings[0]}"
    assert "999-brand-new.yml" in findings[0], (
        f"the finding does not name the site, so a reader cannot act on it: "
        f"{findings[0]}"
    )


def test_a_measured_ref_is_not_a_finding():
    """The other half of discrimination: the check must stay quiet when it should."""
    findings = guard.unmeasured_refs(
        {MEASURED_REF: ["201-whmcs-export-domains.yml: job 'x' step 'Upload'"]}
    )
    assert not findings, (
        f"a measured ref was reported, which is a false finding and the shape "
        f"that gets a checker switched off: {findings}"
    )


def test_an_unpinned_uses_is_a_finding_and_says_so():
    """`uses: actions/upload-artifact` with no `@ref` cannot be measured at all."""
    findings = guard.unmeasured_refs({"": ["999-brand-new.yml: job 'x' step 'Upload'"]})
    assert len(findings) == 1, f"an unpinned uses: was not reported: {findings}"
    assert "unpinned" in findings[0], (
        f"the finding must distinguish 'unpinned' from 'pinned to something "
        f"unmeasured' — the remedies differ: {findings[0]}"
    )


def test_the_real_tree_reports_every_ref_against_an_empty_measured_set():
    """Mutation on the pin itself, not on a fixture.

    Emptying `MEASURED_UPLOAD_ARTIFACT_REFS` must turn the real tree red. If it
    does not, the green above comes from somewhere other than the measurement.
    """
    refs, _ = guard.artifact_action_refs()
    assert refs, "no sites to mutate against"
    findings = guard.unmeasured_refs(refs, measured={})
    assert len(findings) == len(refs), (
        f"emptying the measured set reported {len(findings)} finding(s) for "
        f"{len(refs)} ref(s): {findings}"
    )


def test_the_census_holds_only_selectors_that_read_a_free_text_input():
    """The census is reported, so a widened one is a wrong answer, not a safe one.

    An `upload-artifact` step whose `path:` is a literal carries no injection
    hazard: its ref is not load-bearing for the GLOB class, and listing it would
    make the check demand a measurement for a site that does not need one — and
    would print that site in the run's OK line as though it did.
    """
    workflow = """
on:
  workflow_dispatch:
    inputs:
      output_file: {type: string}
jobs:
  j:
    steps:
      - name: Export
        env:
          IN_OUTPUT_FILE: ${{ inputs.output_file }}
        run: echo hi
      - name: Upload the input-named artifact
        uses: actions/upload-artifact@v7
        with:
          path: ${{ inputs.output_file }}
      - name: Upload a fixed artifact
        uses: actions/upload-artifact@v7
        with:
          path: artifacts/fixed.csv
"""
    with tempfile.TemporaryDirectory() as tmp:
        target = pathlib.Path(tmp) / "998-two-uploads.yml"
        target.write_text(workflow, encoding="utf-8")
        refs, unreadable = guard.artifact_action_refs([target])
    assert not unreadable, f"the fixture would not parse: {unreadable}"
    listed = [site for sites in refs.values() for site in sites]
    assert len(listed) == 1, (
        f"the census must hold only the selector that reads the free-text "
        f"input; got {listed}"
    )
    assert "Upload the input-named artifact" in listed[0], (
        f"the wrong step was collected: {listed}"
    )


def test_collect_job_records_the_ref_and_tolerates_an_unpinned_uses():
    """The parse, unit-tested: the ref travels with the selector it justifies."""
    job = {
        "steps": [
            {
                "name": "Pinned",
                "uses": "actions/upload-artifact@v7",
                "with": {"path": "${{ inputs.output_file }}"},
            },
            {
                "name": "Unpinned",
                "uses": "actions/upload-artifact",
                "with": {"path": "${{ inputs.output_file }}"},
            },
        ]
    }
    collected = guard.collect_job("j", job)
    assert len(collected.uploads) == 2, (
        f"both upload steps must be collected; got {collected.uploads}"
    )
    by_name = {name: ref for name, _path, ref in collected.uploads}
    assert by_name.get("Pinned") == "v7", f"ref not parsed from uses:: {by_name}"
    assert by_name.get("Unpinned") == "", (
        f"a uses: with no @ref must yield the empty ref rather than guessing: "
        f"{by_name}"
    )


def test_an_unreadable_workflow_is_a_finding_for_the_ref_walk_too():
    """Fail closed: a parse failure must not read as 'no sites here'."""
    with tempfile.TemporaryDirectory() as tmp:
        bad = pathlib.Path(tmp) / "999-unparseable.yml"
        bad.write_text("on: {workflow_dispatch: {inputs: {a:\n\t- broken", encoding="utf-8")
        refs, unreadable = guard.artifact_action_refs([bad])
    assert not refs, f"nothing should be collected from an unreadable file: {refs}"
    assert len(unreadable) == 1 and "999-unparseable.yml" in unreadable[0], (
        f"an unreadable workflow must be reported by name: {unreadable}"
    )


def test_an_explicitly_empty_paths_selects_nothing_not_the_whole_tree():
    """`paths=[]` must mean "nothing", and the old `paths or ...` meant "everything".

    `_jobs_with_free_text` tested `paths` for FALSINESS, so an explicitly empty
    selection fell through to `workflow_paths()` and walked all 105 workflows.
    That is not a harmless default in this function: an empty census makes
    `unmeasured_refs` return no findings, so the caller reads a clean pass — the
    exact vacuous pass `artifact_action_refs` was added to make impossible, and
    this repo's own documented shape (L302: a check that silently measured the
    wrong file set and printed a clean pass).

    Asserted in BOTH directions, because a fix that returns nothing for every
    input would satisfy the first half alone.
    """
    refs_empty, unreadable_empty = guard.artifact_action_refs([])
    assert refs_empty == {} and unreadable_empty == [], (
        f"an empty `paths` collected {refs_empty} / {unreadable_empty} — it "
        f"fell through to the whole tree, so a caller that selected no files "
        f"reads `unmeasured_refs` -> [] as a clean pass"
    )
    assert guard.unmeasured_refs(refs_empty) == [], (
        "sanity: an empty census yields no findings, which is why the census "
        "itself has to be the assertion"
    )

    # The other direction: the default must still walk the tree, or this fix
    # would have turned the real check off.
    refs_all, _ = guard.artifact_action_refs()
    assert set(refs_all) == {MEASURED_REF}, (
        f"`paths=None` must still mean the whole tree; got {refs_all}"
    )

    # Neither caller may consult `workflow_paths()` for an empty selection.
    # `scan` cannot be discriminated by its result here — the tree has no
    # unguarded site today, so it returns [] either way — so the mechanism is
    # asserted directly.
    original = guard.workflow_paths
    consulted: list[str] = []

    def spy():
        consulted.append("called")
        return original()

    guard.workflow_paths = spy
    try:
        guard.artifact_action_refs([])
        guard.scan([])
        assert consulted == [], (
            f"an empty `paths` consulted workflow_paths() {len(consulted)} "
            f"time(s); it must select nothing instead"
        )
        guard.artifact_action_refs()
        assert consulted == ["called"], (
            f"`paths=None` must consult workflow_paths() exactly once; "
            f"calls={consulted}"
        )
    finally:
        guard.workflow_paths = original


def test_a_real_lane_bumped_to_an_unmeasured_ref_is_reported():
    """The end-to-end control, derived from SHIPPED text rather than a fixture.

    The fabricated-dict cases above test `unmeasured_refs` in isolation; this
    drives the whole path — YAML parse, free-text input detection, selector
    match, ref parse — against a real lane whose only change is the bump. The
    substitution is asserted to have changed the text, so a rename upstream
    cannot leave this silently measuring an unmodified file (L88/#1380 round-one
    lesson: a mutation that changes nothing reads as a weak test).
    """
    source = WORKFLOW_DIR / "201-whmcs-export-domains.yml"
    assert source.exists(), f"{source} is gone — update this control"
    text = source.read_text(encoding="utf-8")
    assert f"actions/upload-artifact@{MEASURED_REF}" in text, (
        f"{source.name} no longer pins actions/upload-artifact@{MEASURED_REF}, "
        f"so this control would measure a file it did not modify"
    )
    bumped = text.replace(
        f"actions/upload-artifact@{MEASURED_REF}", "actions/upload-artifact@v99"
    )
    assert bumped != text, "the bump substitution changed nothing"

    with tempfile.TemporaryDirectory() as tmp:
        target = pathlib.Path(tmp) / source.name
        target.write_text(bumped, encoding="utf-8")
        refs, unreadable = guard.artifact_action_refs([target])
    assert not unreadable, f"the bumped copy would not parse: {unreadable}"
    assert set(refs) == {"v99"}, f"the bumped ref was not collected: {refs}"
    findings = guard.unmeasured_refs(refs)
    assert len(findings) == 1 and source.name in findings[0], (
        f"a real lane bumped to an unmeasured action version was not reported: "
        f"{findings}"
    )


def test_the_measurement_is_recorded_with_its_numbers():
    """The evidence is the value, so deleting it is this failure.

    AC2's remedy is a measurement, and a pin whose evidence has been emptied to
    a bare ref list is the state the issue was filed about: the character list
    reads as arbitrary again.
    """
    measured = guard.MEASURED_UPLOAD_ARTIFACT_REFS
    assert MEASURED_REF in measured, (
        f"{MEASURED_REF} is what the tree pins but it is not in the measured "
        f"set: {sorted(measured)}"
    )
    evidence = measured[MEASURED_REF]
    for token in ("nobrace", "noext", "7.0.2", "0.6.1", "c0e58b24"):
        assert token in evidence, (
            f"the recorded evidence for {MEASURED_REF} does not name {token!r}, "
            f"so it does not say what was measured: {evidence!r}"
        )


def test_the_docstring_records_why_the_glob_class_stops_where_it_does():
    """The written-down half of AC2, asserted so it cannot be quietly dropped."""
    doc = guard.__doc__ or ""
    assert "#1380" in doc, "the checker does not cite the issue the pin comes from"
    for token in (
        "nobrace",
        "noext",
        "implicitDescendants",
        "excludeHiddenFiles",
        "raw.githubusercontent.com",
        "MEASURED_UPLOAD_ARTIFACT_REFS",
    ):
        assert token in doc, (
            f"the checker's docstring does not mention {token!r} — the reason "
            f"the GLOB class stops at `* ? [ ]`, and the recipe for re-measuring "
            f"it, must survive in the file the fact is load-bearing for"
        )


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_")]

# Pure Python over the checker: no pwsh, no network, no npm. The behavioural
# half of the guard set lives in the per-lane modules and is not duplicated.
NEEDS_PWSH: set = set()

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
