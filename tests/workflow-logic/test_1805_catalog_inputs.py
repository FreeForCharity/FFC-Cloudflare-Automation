"""Guard: the catalog publishes each workflow's declared inputs, and `--check`
names the ones that changed (#1805).

WHAT THIS GUARDS, AND WHAT IT CANNOT
    `docs/workflow-safety-and-approvals.md` carries a `guard` cell per workflow,
    and that prose names inputs -- "refuses live sites and sibling-domain repos
    unless `force=true`". The sentence goes stale the moment a workflow moves a
    refusal onto a different input, and nothing read it. #1796 moved 702's
    sibling-domain scan off `force` onto a new `force_sibling` (AC3 of #1538)
    and left both the safety doc and the generated catalog saying `force=true`.
    The run's own `::error::` then told the operator the published doc was
    wrong, on the page served at ffcadmin.org/automation/.

    Two doc guards were green the whole time, because neither asks this
    question: `check-workflow-doc-consistency.py` asks whether the table covers
    the workflow set (it does), and `generate-workflow-catalog.py --check` asks
    whether the catalog matches the doc -- so a wrong row regenerates into a
    consistently wrong build product and the agreement reads as verification.

    The remedy is deliberately indirect. Publishing the input NAMES makes any
    add, remove or rename fail `--check` until the catalog is regenerated, and
    the regeneration diff lands three lines from the `guard` text in the same
    PR that changed the behaviour. It makes the change VISIBLE to the person who
    made it. It does not verify the prose, and a green `--check` must never be
    read as "the safety doc describes the workflow".

WHY A NAME-EXISTENCE CHECK IS NOT HERE
    #1805 measured the obvious mechanical version -- pull every `name=value`
    token out of all 126 `guard` cells, check each name against the workflow's
    declared inputs -- and it returns **0 mismatches**, including on #1796's own
    pre-fix tree. `force` was still a declared input; it had stopped gating the
    refusal the sentence attributed to it. It fails in the reassuring
    direction, which is worse than not existing, so it is not rebuilt here.
"""

from __future__ import annotations

import atexit
import importlib.util
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_extract import REPO_ROOT, WORKFLOWS  # noqa: E402
from wf_report import run_module_tests  # noqa: E402

CATALOG = REPO_ROOT / "docs" / "workflow-catalog.json"
GENERATOR = pathlib.Path("scripts") / "generate-workflow-catalog.py"

# The file the mutation probes edit. 702 is chosen because it is the workflow
# the issue was filed from: it declares BOTH `force` and `force_sibling`, so a
# removal probe against it reproduces the exact #1796 shape rather than a
# synthetic one.
PROBE_WF = "702-ffc-ex-clone-deploy.yml"
PROBE_INPUT = "ffc_probe_input_1805"

# Everything the generator reads. Copied rather than symlinked: this account
# cannot create symlinks at all on the Conductor's Windows host
# ([WinError 1314]), so a symlinked fixture would be a Linux-only test.
FIXTURE_FILES = (
    ".github/workflows/README.md",
    "docs/workflow-safety-and-approvals.md",
    "docs/workflow-catalog.json",
    "config/workflow-decision-guide.json",
    "scripts/generate-workflow-catalog.py",
)

_FIXTURE: pathlib.Path | None = None


def _fixture_repo() -> pathlib.Path:
    """A throwaway copy of the files the generator reads, built once per process.

    A COPY, not the repo. The mutation probes below edit a workflow file and
    then run the generator, which WRITES `docs/workflow-catalog.json` and the
    README catalog section when not passed `--check`. Pointed at the real tree
    that would rewrite tracked files, and restoring them is the trap L182
    records: `git checkout --` restores to HEAD, which silently deletes
    uncommitted work and then reports a clean tree for every later mutation.
    An isolated copy means restore fidelity is never in question.
    """
    global _FIXTURE
    if _FIXTURE is None:
        created = pathlib.Path(tempfile.mkdtemp(prefix="wf-catalog-inputs-"))
        atexit.register(shutil.rmtree, created, ignore_errors=True)
        for rel in FIXTURE_FILES:
            dest = created / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO_ROOT / rel, dest)
        for wf in sorted(WORKFLOWS.glob("*.yml")):
            shutil.copyfile(wf, created / ".github" / "workflows" / wf.name)
        _FIXTURE = created
    return _FIXTURE


def _run_check(root: pathlib.Path) -> subprocess.CompletedProcess:
    """`generate-workflow-catalog.py --check` in `root`, output captured.

    `env` is the inherited environment plus one override, never a built-from-
    nothing dict: a scrubbed env is what made 26 modules unrunnable on Windows
    (#943), and the same rule is why `PYTHONIOENCODING` is layered on top
    rather than passed alone -- workflow titles carry em dashes and arrows, and
    a cp1252 stdout dies on them mid-output.

    The env is written INLINE as `{**os.environ, ...}` rather than built in a
    local variable, and that is load-bearing twice over. Pinning only the
    parent's `encoding=` leaves the CHILD emitting cp1252 on Windows, and the
    decode then raises on subprocess's reader thread: the call still returns,
    `proc.stdout` comes back None, and the traceback blames the caller's own
    arithmetic (#962). `scripts/check-subprocess-encoding.py` enforces the pin
    and reads the call site statically, so a dict assembled a line earlier is a
    pin it cannot prove -- it failed this module on exactly that, which is the
    guard working as designed rather than a style preference.
    """
    return subprocess.run(
        [sys.executable, str(GENERATOR), "--check"],
        cwd=str(root),
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def _declared_inputs(doc) -> list[str]:
    """Declared dispatch/call input names, derived independently of the generator.

    Written out rather than imported from `scripts/generate-workflow-catalog.py`
    on purpose, and the reason is on the record: a check that reuses the code
    under test agrees with it by construction, including when both are wrong.
    That is exactly how `--check` stayed green over the #1084 trigger defect --
    it compares the committed catalog against a fresh run of the same
    generator, so a generator bug is present on both sides and cancels out.
    """
    block = None
    for key in ("on", True):  # `on:` is the boolean True in YAML 1.1
        if isinstance(doc, dict) and key in doc:
            block = doc[key]
            break
    if not isinstance(block, dict):
        return []
    names: set[str] = set()
    for trigger in ("workflow_dispatch", "workflow_call"):
        cfg = block.get(trigger)
        if not isinstance(cfg, dict):
            continue
        inputs = cfg.get("inputs")
        if isinstance(inputs, dict):
            names.update(str(k) for k in inputs)
    return sorted(names)


def _catalog_rows(path: pathlib.Path = CATALOG) -> dict[str, dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return {row["file"]: row for row in data["workflows"]}


def _numbered_workflows() -> list[str]:
    return [
        p.name
        for p in sorted(WORKFLOWS.glob("*.yml"))
        if p.name[:3].isdigit() and p.name[3] == "-"
    ]


def _mutate_add_input(root: pathlib.Path, filename: str, name: str) -> None:
    """Insert one `workflow_dispatch` input into a fixture workflow."""
    path = root / ".github" / "workflows" / filename
    text = path.read_text(encoding="utf-8")
    match = re.search(r"^(\s*)inputs:[ \t]*$", text, re.M)
    assert match, f"{filename} has no `inputs:` block -- the probe cannot mutate it"
    indent = match.group(1)
    block = (
        f"{indent}  {name}:\n"
        f"{indent}    description: inserted by test_1805_catalog_inputs\n"
        f"{indent}    required: false\n"
    )
    cut = match.end() + 1  # just past the newline ending the `inputs:` line
    path.write_text(text[:cut] + block + text[cut:], encoding="utf-8", newline="")


def _mutate_remove_input(root: pathlib.Path, filename: str, name: str) -> None:
    """Delete one input's whole block (its key line plus its indented body)."""
    path = root / ".github" / "workflows" / filename
    text = path.read_text(encoding="utf-8")
    match = re.search(rf"^(\s*){re.escape(name)}:[ \t]*$", text, re.M)
    assert match, (
        f"{filename} no longer declares an input named `{name}`. The probe asserts "
        f"its anchor BEFORE substituting on purpose: a refactor that renamed it must "
        f"fail loudly here rather than silently mutate nothing and report a pass."
    )
    indent = len(match.group(1))
    lines = text.split("\n")
    start = text[: match.start()].count("\n")
    end = start + 1
    while end < len(lines) and (
        not lines[end].strip() or len(lines[end]) - len(lines[end].lstrip()) > indent
    ):
        end += 1
    del lines[start:end]
    path.write_text("\n".join(lines), encoding="utf-8", newline="")


def _restore(root: pathlib.Path, filename: str) -> None:
    shutil.copyfile(WORKFLOWS / filename, root / ".github" / "workflows" / filename)


# --- the published catalog agrees with the workflows ------------------------


def test_every_workflow_publishes_its_real_inputs():
    """The committed catalog's `inputs` must match a second, independent read."""
    rows = _catalog_rows()
    mismatches = []
    for path in sorted(WORKFLOWS.glob("*.yml")):
        row = rows.get(path.name)
        if row is None:
            # A workflow with no `NNN.` name prefix is deliberately uncatalogued.
            continue
        actual = _declared_inputs(yaml.safe_load(path.read_text(encoding="utf-8")))
        published = sorted(str(x) for x in row.get("inputs", []))
        if published != actual:
            mismatches.append(f"{path.name}: catalog={published} actual={actual}")
    assert not mismatches, (
        "docs/workflow-catalog.json misreports which inputs these workflows declare -- "
        "regenerate with `python3 scripts/generate-workflow-catalog.py`:\n  "
        + "\n  ".join(mismatches)
    )


def test_every_numbered_workflow_row_carries_an_inputs_key():
    """A missing field is not an empty one, and the test above cannot tell them apart.

    `row.get("inputs", [])` reads an absent key as "declares no inputs", so
    deleting the field from the generator leaves every assertion above green.
    Require the key, and require that the column is not uniformly empty -- a
    reader that returned [] for everything would also satisfy the comparison.
    """
    rows = _catalog_rows()
    numbered = _numbered_workflows()
    missing_row = [n for n in numbered if n not in rows]
    assert not missing_row, f"numbered workflows with no catalog row: {missing_row}"
    assert len(numbered) >= 100, (
        f"only {len(numbered)} numbered workflows found -- the glob is not reaching "
        f"the workflow directory, so this module proves nothing"
    )
    no_key = [n for n in numbered if "inputs" not in rows[n]]
    assert not no_key, (
        "these catalog rows have no `inputs` key at all, so the comparison above "
        f"silently reads them as input-less (#1805): {no_key[:10]}"
    )
    with_inputs = [n for n in numbered if rows[n].get("inputs")]
    assert len(with_inputs) >= 50, (
        f"only {len(with_inputs)} of {len(numbered)} rows publish any input name. "
        f"An inputs reader that answers [] for everything passes the agreement test "
        f"against a catalog generated by the same broken reader."
    )


def test_the_inputs_reader_discriminates():
    """Positive control: feed the reader each legal shape and require the answer."""
    one = yaml.safe_load(
        "on:\n  workflow_dispatch:\n    inputs:\n      domain:\n        required: true\n"
    )
    assert _declared_inputs(one) == ["domain"]

    # `workflow_call` counts. 729 is a `Writes (live default)` workflow on
    # `github-prod` reached this way, so omitting it would leave the inputs of
    # the workflows whose guard prose matters most untracked (#1084).
    called = yaml.safe_load(
        "on:\n  workflow_call:\n    inputs:\n      repo:\n        required: true\n"
    )
    assert _declared_inputs(called) == ["repo"]

    # Union across both, de-duplicated: an input declared under each trigger is
    # one input, not two.
    both = yaml.safe_load(
        "on:\n"
        "  workflow_dispatch:\n"
        "    inputs:\n"
        "      dry_run:\n        default: 'true'\n"
        "      domain:\n        required: true\n"
        "  workflow_call:\n"
        "    inputs:\n"
        "      dry_run:\n        required: false\n"
        "      repo:\n        required: true\n"
    )
    assert _declared_inputs(both) == ["domain", "dry_run", "repo"]

    # The #1084 defect's shape: a blank line inside the `on:` block. A regex
    # over the raw text stops there; a parsed read must see past it.
    with_blank = yaml.safe_load(
        """
on:
  schedule:
    - cron: '0 7 * * *'

  workflow_dispatch:
    inputs:
      force:
        required: false
"""
    )
    assert _declared_inputs(with_blank) == ["force"], (
        "a blank line inside the on: block must not hide the inputs below it"
    )

    # Shapes that declare a trigger and NO inputs. Each must be [] rather than
    # raising: a bare `workflow_dispatch:` parses to None, and a crash here
    # would take the whole regeneration down for a legal workflow.
    assert _declared_inputs(yaml.safe_load("on:\n  workflow_dispatch:\n")) == []
    assert _declared_inputs(yaml.safe_load("on: workflow_dispatch")) == []
    assert _declared_inputs(yaml.safe_load("on: [workflow_dispatch, push]")) == []
    assert _declared_inputs(yaml.safe_load("on:\n  push:\n    branches: [main]\n")) == []
    assert _declared_inputs({}) == [], "a document with no on: block has no inputs"
    assert _declared_inputs(None) == [], "an unparsed document must not invent inputs"


def test_the_generators_own_reader_keeps_workflow_call_inputs():
    """Direct test of `input_names`, on hand-written documents (#1959 review).

    The test above is a positive control for `_declared_inputs`, this module's
    deliberate reimplementation -- not for the generator. Nothing else here
    calls `input_names`, `trigger_block` or `INPUT_BEARING_TRIGGERS`: the
    generator is only ever run as a subprocess with `--check`, and on this tree
    that cannot see the `workflow_call` branch at all. Every workflow which
    declares `workflow_call` inputs (501, 729, 749) declares the same names
    under `workflow_dispatch`, so the union is byte-identical with the branch
    deleted -- `--check` stays clean, the committed catalog is unchanged, and
    the oracle in `test_every_workflow_publishes_its_real_inputs` has nothing
    to disagree about. Measured: deleting `"workflow_call"` from
    `INPUT_BEARING_TRIGGERS` left this module at 7 PASS / 0 FAIL.

    So the protection is real but LATENT -- it engages the moment a
    `workflow_call`-only input exists. This test makes it engage now, by
    supplying that input itself.

    Importing the generator here does not reintroduce the self-comparison
    `_declared_inputs` warns about. That warning is about deriving the
    EXPECTATION from the code under test over the real tree, where a shared bug
    cancels out on both sides. A hand-written expectation on a hand-written
    document is an ordinary unit test, and it is the only thing in this module
    that fails when the reader loses a trigger.
    """
    spec = importlib.util.spec_from_file_location(
        "ffc_generate_workflow_catalog", REPO_ROOT / GENERATOR
    )
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)

    # The case the real tree cannot produce: an input declared ONLY under
    # `workflow_call`. 729 is reached that way from another workflow (#1084).
    call_only = yaml.safe_load(
        "on:\n"
        "  workflow_dispatch:\n"
        "    inputs:\n"
        "      domain:\n        required: true\n"
        "  workflow_call:\n"
        "    inputs:\n"
        "      upstream_only:\n        required: true\n"
    )
    assert gen.input_names(call_only) == ["domain", "upstream_only"], (
        "the generator dropped a workflow_call-only input; a reusable "
        "workflow's inputs are how another workflow reaches it (#1084). Got: "
        f"{gen.input_names(call_only)}"
    )

    # And with no `workflow_dispatch` at all, so a reader that kept only the
    # dispatch trigger answers [] rather than a short list.
    assert gen.input_names(
        yaml.safe_load("on:\n  workflow_call:\n    inputs:\n      repo:\n        required: true\n")
    ) == ["repo"], "a workflow_call-only workflow must still publish its inputs"

    # The YAML-1.1 key, through the generator rather than through the oracle:
    # `on:` parses to the boolean True, and a reader checking only the string
    # key sees no triggers and no inputs.
    assert gen.input_names({True: {"workflow_dispatch": {"inputs": {"force": {}}}}}) == [
        "force"
    ], "`on:` is the boolean True in YAML 1.1 and the reader must accept it"

    # Same non-mapping shapes the oracle is held to, so the two readers are
    # pinned to the same answer on the legal no-inputs cases rather than only
    # on the interesting one.
    for text in (
        "on:\n  workflow_dispatch:\n",
        "on: workflow_dispatch",
        "on: [workflow_dispatch, push]",
        "on:\n  push:\n    branches: [main]\n",
    ):
        doc = yaml.safe_load(text)
        assert gen.input_names(doc) == _declared_inputs(doc) == [], (
            f"a trigger with no inputs must read as [] in both readers: {text!r}"
        )
    assert gen.input_names(None) == [], "an unparsed document must not invent inputs"


# --- `--check` goes red on an input change, and names it --------------------


def test_check_is_clean_on_an_unmutated_copy():
    """Negative control, and the baseline every mutation below is measured from.

    Without it a `--check` that failed unconditionally would satisfy both
    mutation tests, which is the whole reason the repo requires a guard be
    shown to go green as well as red.
    """
    root = _fixture_repo()
    _restore(root, PROBE_WF)
    result = _run_check(root)
    assert result.returncode == 0, (
        f"`--check` must be clean on an untouched copy of the tree; got rc="
        f"{result.returncode}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    assert "Catalog up to date" in result.stdout, (
        f"expected the up-to-date line, got:\n{result.stdout}"
    )
    assert "#1805" not in result.stdout, (
        f"no input drift must be reported on an untouched tree:\n{result.stdout}"
    )


def test_check_fails_and_names_an_added_input():
    root = _fixture_repo()
    _restore(root, PROBE_WF)
    try:
        _mutate_add_input(root, PROBE_WF, PROBE_INPUT)
        result = _run_check(root)
    finally:
        _restore(root, PROBE_WF)
    # Exit code AND output. A non-zero exit alone cannot tell a detection from
    # a harness that failed to start -- the rule CLAUDE.md records from
    # `test_722_large_blob_guard`, where a broken `bash` returned the same 1
    # the system under test returns for "a violation was found".
    assert result.returncode != 0, (
        f"adding an input must fail `--check`; got rc=0\nstdout:\n{result.stdout}"
    )
    assert PROBE_INPUT in result.stdout, (
        f"the report must NAME the added input, not merely say the catalog "
        f"differs:\n{result.stdout}"
    )
    assert PROBE_WF in result.stdout, (
        f"the report must name the workflow the input was added to:\n{result.stdout}"
    )
    assert "added" in result.stdout, (
        f"the report must say the input was added, not just that it changed:\n{result.stdout}"
    )


def test_check_fails_and_names_a_removed_input():
    """The #1796 shape in reverse: an input the guard prose names, deleted."""
    root = _fixture_repo()
    _restore(root, PROBE_WF)
    try:
        _mutate_remove_input(root, PROBE_WF, "force_sibling")
        result = _run_check(root)
    finally:
        _restore(root, PROBE_WF)
    assert result.returncode != 0, (
        f"removing an input must fail `--check`; got rc=0\nstdout:\n{result.stdout}"
    )
    assert "force_sibling" in result.stdout, (
        f"the report must name the removed input:\n{result.stdout}"
    )
    assert "removed" in result.stdout, (
        f"the report must say the input was removed:\n{result.stdout}"
    )


def test_only_the_mutated_workflow_is_reported():
    """The guard discriminates per workflow, not just per tree.

    A report that listed all 138 workflows whenever any one of them changed
    would pass every assertion above and be useless -- the operator has to know
    WHICH guard sentence to re-read. Assert the unchanged ones stay out of it.
    """
    root = _fixture_repo()
    _restore(root, PROBE_WF)
    try:
        _mutate_add_input(root, PROBE_WF, PROBE_INPUT)
        result = _run_check(root)
    finally:
        _restore(root, PROBE_WF)
    drift_lines = [
        ln for ln in result.stdout.split("\n") if ln.startswith("  - ") and ".yml" in ln
    ]
    assert len(drift_lines) == 1, (
        f"exactly one workflow was mutated, so exactly one drift line is expected; "
        f"got {len(drift_lines)}:\n" + "\n".join(drift_lines[:12])
    )
    assert PROBE_WF in drift_lines[0], f"the one line names the wrong file: {drift_lines[0]}"
    # A specific innocent bystander, named rather than merely counted: 701 also
    # declares `workflow_dispatch` inputs, so if the comparison were per-tree
    # rather than per-workflow it would be in here too.
    assert "701-website-provision.yml" not in result.stdout, (
        f"an unmutated workflow must not be reported:\n{result.stdout}"
    )


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_")]

if __name__ == "__main__":
    sys.exit(1 if run_module_tests(TESTS) else 0)
