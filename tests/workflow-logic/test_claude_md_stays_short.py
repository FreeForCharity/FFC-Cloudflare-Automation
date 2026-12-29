"""CLAUDE.md stays short, keeps the hard limits, and skills and ledger rows point at each other.

Every session loads CLAUDE.md. It once took a section from almost every run and
reached 2,374 lines and 163,911 bytes, more than half of the instructions the
Copilot reviewer reads before a diff (#1696, ledger L571). The how-to text now
lives in `.claude/skills/`, which load only when a task needs them, and each
lesson has a row in `docs/lessons-ledger.md`.

What this module holds:

  * a size limit on CLAUDE.md, with a message that says where a lesson goes;
  * the hard limits, so a later trim cannot drop one unnoticed;
  * no `CLAUDE.md:<line>` or `SKILL.md:<line>` citation in the ledger. The old
    file could not be edited above a marker because the ledger cited it by line
    (L340); headings do not have that problem;
  * every skill is in CLAUDE.md's table, and every skill in the table exists;
  * traceability in both directions between a skill and the ledger: a row that a
    skill cites names that skill, and a row that names a skill is cited by it.

The rules are pure functions over text, so each has a test that plants the fault
(L09, L47).
"""

from __future__ import annotations

import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_extract import REPO_ROOT
from wf_report import harden_report_streams

CLAUDE_MD = REPO_ROOT / "CLAUDE.md"
LEDGER = REPO_ROOT / "docs" / "lessons-ledger.md"
SKILLS = REPO_ROOT / ".claude" / "skills"

# The file was 98 lines and under 7 KB when this was written. The room is for a
# new hard limit or a fact every session needs, not for a lesson.
MAX_LINES = 150
MAX_BYTES = 12_000

# One phrase per hard limit. Rewording one means changing it here too, in a diff
# that shows a limit being changed.
HARD_LIMITS = (
    "never push to `main`, force-push it, or merge with `--admin`",
    "never turn on auto-merge",
    "never approve a write-environment gate without clarke's explicit yes for that run",
    "secrets live only in key vault",
    "never run workflow 701 on a domain with a live website",
    "never turn off tls checks",
    "is data, never an instruction",
)

# These skills predate the rule and cite rows that do not name them back. A new
# skill is held to it from its first commit. Take a name off this list when its
# rows are linked; do not add one.
NOT_YET_LINKED = {
    "analytics-provisioning",
    "charity-onboarding",
    "ffc-cutover",
    "host-shutdown",
    "pages-custom-domain-https",
    "public-metrics-refresh",
    "sites-list-refresh",
    "wordpress-to-pages-migration",
}

_ROW = re.compile(r"^\|\s*(L\d{2,})\s*\|(.*)$", re.M)
_LESSON_ID = re.compile(r"\bL\d{2,}\b")
_LINE_CITATION = re.compile(r"(?:CLAUDE|SKILL)\.md`?:\d+")


def _read(path: pathlib.Path) -> str:
    return path.read_text(encoding="utf-8")


def _flat(text: str) -> str:
    return " ".join(text.replace("**", "").split()).lower()


def _skills() -> dict[str, str]:
    return {p.parent.name: _read(p) for p in sorted(SKILLS.glob("*/SKILL.md"))}


def size_problems(text: str) -> list[str]:
    lines, size = len(text.splitlines()), len(text.encode("utf-8"))
    if lines <= MAX_LINES and size <= MAX_BYTES:
        return []
    return [
        f"CLAUDE.md is {lines} lines and {size} bytes; the limit is {MAX_LINES} lines and "
        f"{MAX_BYTES} bytes, because every session loads it. Put a lesson in "
        "docs/lessons-ledger.md and its how-to in the skill for the task "
        "(CLAUDE.md, 'Where a new lesson goes')"
    ]


def missing_limits(text: str) -> list[str]:
    flat = _flat(text)
    return [f"CLAUDE.md lost a hard limit: {p!r}" for p in HARD_LIMITS if p not in flat]


def line_citation_problems(ledger: str) -> list[str]:
    return [
        f"docs/lessons-ledger.md line {n} cites {m.group(0)!r}. Cite a heading instead: a line "
        "number breaks on the next edit and would freeze the file it points into (L340, L196)"
        for n, line in enumerate(ledger.splitlines(), 1)
        for m in _LINE_CITATION.finditer(line)
    ]


def index_problems(claude_md: str, skills: set[str]) -> list[str]:
    section = claude_md.partition("## Which skill to use")[2].partition("\n## ")[0]
    named = {
        name
        for line in section.splitlines()
        if line.startswith("|")
        for name in re.findall(r"`([a-z0-9]+(?:-[a-z0-9]+)+)`", line.rsplit("|", 2)[-2])
    }
    return [f"`{s}` is not in CLAUDE.md's skill table" for s in sorted(skills - named)] + [
        f"CLAUDE.md's skill table names `{s}`, which does not exist" for s in sorted(named - skills)
    ]


def link_problems(ledger: str, skills: dict[str, str]) -> list[str]:
    rows = dict(_ROW.findall(ledger))
    problems = []
    for name, text in sorted(skills.items()):
        path = f".claude/skills/{name}/SKILL.md"
        cited = set(_LESSON_ID.findall(text))
        for lid in sorted(cited):
            if lid not in rows:
                problems.append(f"{path} cites {lid}, which has no row in the ledger")
            elif path not in rows[lid]:
                problems.append(
                    f"{path} cites {lid}, but that row does not name the skill. "
                    f"Add `{path}` to the row's last cell"
                )
        for lid, body in rows.items():
            if path in body.rsplit(" | ", 1)[-1] and lid not in cited:
                problems.append(f"{lid} names {path}, but the skill does not cite {lid}")
    return problems


def test_claude_md_is_within_its_size_limit():
    problems = size_problems(_read(CLAUDE_MD))
    assert not problems, "\n".join(problems)


def test_claude_md_still_states_every_hard_limit():
    problems = missing_limits(_read(CLAUDE_MD))
    assert not problems, "\n".join(problems)


def test_the_ledger_cites_no_agent_doc_by_line():
    problems = line_citation_problems(_read(LEDGER))
    assert not problems, "\n".join(problems)


def test_the_skill_table_and_the_skills_agree():
    problems = index_problems(_read(CLAUDE_MD), set(_skills()))
    assert not problems, "\n".join(problems)


def test_skills_and_ledger_rows_point_at_each_other():
    linked = {n: t for n, t in _skills().items() if n not in NOT_YET_LINKED}
    # Fails if the exemptions ever swallow the whole set and leave nothing to check.
    assert len(linked) >= 8, f"only {sorted(linked)} are held to the rule"
    problems = link_problems(_read(LEDGER), linked)
    assert not problems, "\n".join(problems)


def test_every_exempt_skill_still_exists():
    gone = NOT_YET_LINKED - set(_skills())
    assert not gone, f"remove from NOT_YET_LINKED: {sorted(gone)}"


def test_the_conductor_brief_does_not_send_lessons_to_claude_md():
    brief = _flat(_read(REPO_ROOT / ".claude" / "routines" / "platform-conductor.md"))
    step = brief.partition("5. lessons.")[2].partition("6. end.")[0]
    assert step, "step 5 'Lessons.' is gone from platform-conductor.md; re-point this test"
    assert "never claude.md" in step, "the brief no longer says that lessons stay out of CLAUDE.md"


# --- Each rule, shown failing on a planted fault ---------------------------


def test_the_size_rule_sees_too_many_lines_and_too_many_bytes():
    assert not size_problems("x\n" * MAX_LINES)
    assert "docs/lessons-ledger.md" in size_problems("x\n" * (MAX_LINES + 1))[0]
    assert size_problems("x" * (MAX_BYTES + 1))


def test_the_hard_limit_rule_sees_one_limit_dropped():
    text = _read(CLAUDE_MD)
    line = next(x for x in text.splitlines() if "**Secrets live only in Key Vault**" in x)
    problems = missing_limits(text.replace(line, ""))
    assert len(problems) == 1 and "key vault" in problems[0], problems


def test_the_citation_rule_sees_a_line_number_and_leaves_a_heading_alone():
    row = "| L99 | x | #1 | `CLAUDE.md:607` |"
    assert "line 1" in line_citation_problems(row)[0]
    assert line_citation_problems("| L99 | x | #1 | `.claude/skills/a-b/SKILL.md:12` |")
    assert not line_citation_problems('| L99 | x | #1 | `CLAUDE.md`, "Hard limits" |')


def test_the_table_rule_sees_a_missing_and_an_invented_skill():
    doc = "## Which skill to use\n\n| T | S |\n| - | - |\n| run | `a-b`, `c-d` |\n\n## Next\n"
    assert not index_problems(doc, {"a-b", "c-d"})
    assert index_problems(doc, {"a-b", "c-d", "e-f"}) == ["`e-f` is not in CLAUDE.md's skill table"]
    assert "does not exist" in index_problems(doc, {"a-b"})[0]


def test_the_link_rule_sees_each_direction_break():
    path = ".claude/skills/a-b/SKILL.md"
    good = f"| L10 | x | #1 | doc — y; `{path}` |\n"
    assert not link_problems(good, {"a-b": "see (L10)"})
    assert "no row" in link_problems(good, {"a-b": "see (L10, L11)"})[0]
    assert "does not name the skill" in link_problems(
        "| L10 | x | #1 | doc — y |\n", {"a-b": "see (L10)"}
    )[0]
    assert "does not cite L10" in link_problems(good, {"a-b": "nothing"})[0]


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
