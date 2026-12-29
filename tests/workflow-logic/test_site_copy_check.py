"""The copy check (scripts/check-site-copy.mjs) and the one home for cutover lessons.

Why these exist. On 2026-12-06 four sites were switched on a 121 READY and
reverted the same night, because READY says nothing about the copy (#1892). Two
weeks later the same faults were still being found by hand on site after site,
while the lessons sat in six places and the skill a site session opens had not
changed. So this pins two things:

  * the check runs, runs beside 121's plumbing verdict, and stays ungated;
  * the `ffc-cutover` skill keeps the parts that were missed, and the files that
    used to carry their own copy keep pointing at it.
"""

from __future__ import annotations

import pathlib
import re
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_extract import load_workflow  # noqa: E402
from wf_report import harden_report_streams  # noqa: E402

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "check-site-copy.mjs"
SKILLS = REPO_ROOT / ".claude" / "skills"
SKILL = SKILLS / "ffc-cutover" / "SKILL.md"
WORKFLOW = "121-fleet-cutover-preflight.yml"


def flat(path: pathlib.Path) -> str:
    """The file with its line wraps undone, so a reflow cannot break an anchor."""
    return re.sub(r"\s+", " ", path.read_text(encoding="utf-8"))


def test_the_scripts_own_self_test_passes():
    proc = subprocess.run(
        ["node", str(SCRIPT), "--self-test"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(REPO_ROOT),
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "self-test OK" in proc.stdout, proc.stdout


def test_a_copy_that_cannot_be_checked_exits_red():
    """Offline or online, a copy that isn't there must never end green."""
    proc = subprocess.run(
        ["node", str(SCRIPT), "--domain=no-such-copy.example", "--no-live"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(REPO_ROOT),
        timeout=180,
    )
    assert proc.returncode == 1, proc.stdout + proc.stderr
    src = SCRIPT.read_text(encoding="utf-8")
    for wired in ("heldCheck: heldOnPages", "mailCheck: acceptsMail", "result.unread > 0"):
        assert wired in src, f"no longer wired in: {wired}"


def test_a_clean_result_never_reads_as_a_match():
    """The wording is the guard: READY was read as "the site is right" once."""
    assert "NOT a match" in SCRIPT.read_text(encoding="utf-8")
    preflight = (REPO_ROOT / "scripts" / "preflight-cutover.mjs").read_text(encoding="utf-8")
    assert "READY TO CUT OVER" not in preflight, "121 must not call plumbing 'ready to cut over'"


def test_121_runs_the_copy_check_without_a_gate_or_a_secret():
    wf = load_workflow(WORKFLOW)
    job = wf["jobs"]["copy-check"]
    assert "environment" not in job, "a read-only check must not cost Clarke a tap"
    step = next(s for s in job["steps"] if "check-site-copy.mjs" in (s.get("run") or ""))
    assert not step.get("continue-on-error"), "a broken copy must turn the run red"
    assert step["run"].rstrip().endswith('check-site-copy.mjs "${args[@]}"'), step["run"]
    text = (REPO_ROOT / ".github" / "workflows" / WORKFLOW).read_text(encoding="utf-8")
    assert "secrets." not in text
    assert not job.get("continue-on-error"), "a broken copy must turn the run red"


def test_the_skill_keeps_what_was_missed():
    text = flat(SKILL).lower()
    for phrase in (
        "github pages default url",
        "naked domain",
        "every script",
        "press play",
        "made-up address",
        "new round from the top",
        "manage this site",
        "dry_run=false",
        "legacy_apex_ip",
        "skip_cname=true",
        "takeover",
        "another repository already hold the domain",
        "where does mail land today",
        "delete the staging record first",
        "a new lesson goes in the same day",
    ):
        assert phrase in text, f"ffc-cutover lost: {phrase}"


def test_the_other_entry_points_lead_to_the_skill():
    for rel in (
        "AGENTS.md",  # CLAUDE.md imports it
        "docs/ffc-repo-map.md",
        "docs/runbooks/host-shutdown-playbook.md",
        "docs/ffc-ex-static-clone-runbook.md",
        ".claude/skills/host-shutdown/SKILL.md",
        ".claude/skills/wordpress-to-pages-migration/SKILL.md",
        ".claude/skills/charity-onboarding/SKILL.md",
    ):
        assert "ffc-cutover" in (REPO_ROOT / rel).read_text(encoding="utf-8"), rel


def test_every_skill_named_in_a_doc_exists():
    """The migration skill sent people to an `ffc-cutover` skill for months before one existed."""
    names = {p.parent.name for p in SKILLS.glob("*/SKILL.md")}
    files = [REPO_ROOT / "AGENTS.md", REPO_ROOT / "CLAUDE.md", *SKILLS.glob("*/SKILL.md")]
    files += (REPO_ROOT / "docs" / "runbooks").glob("*.md")
    missing = []
    for f in files:
        for name in re.findall(r"`([a-z0-9]+(?:-[a-z0-9]+)+)`\]?(?:\([^)]*\))? skill\b", flat(f)):
            if name not in names:
                missing.append(f"{f.relative_to(REPO_ROOT)}: {name}")
        for target in re.findall(r"\]\((\.\./[a-z0-9-]+/SKILL\.md)\)", f.read_text(encoding="utf-8")):
            if not (f.parent / target).is_file():
                missing.append(f"{f.relative_to(REPO_ROOT)}: {target}")
    assert not missing, missing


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
