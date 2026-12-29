"""AGENTS.md and CLAUDE.md stay short, keep the rules in one place, and skills and ledger rows
point at each other.

Every agent loads AGENTS.md, and CLAUDE.md imports it, so both are in every session. They once
took a section from almost every run: CLAUDE.md reached 2,374 lines and AGENTS.md 1,460, together
274,000 bytes and most of what the Copilot reviewer reads before a diff (#1696, ledger L571 and
L572). The how-to text now lives in `.claude/skills/`, which load only when a task needs them, and
each lesson has a row in `docs/lessons-ledger.md`.

What this module holds:

  * a size limit on each file, with a message that says where a lesson goes;
  * the hard limits and the merge rules in AGENTS.md, so a later trim cannot drop one unnoticed;
  * CLAUDE.md imports AGENTS.md and repeats none of its limits, so the two cannot disagree (L198);
  * no `AGENTS.md:<line>`, `CLAUDE.md:<line>` or `SKILL.md:<line>` citation in the ledger. The old
    file could not be edited above a marker because the ledger cited it by line (L340);
  * every section of AGENTS.md that a skill, a runbook or a ledger row names is really there;
  * every skill is in AGENTS.md's table, and every skill in the table exists;
  * traceability in both directions between a skill and the ledger: a row that a skill cites names
    that skill, and a row that names a skill is cited by it.

The rules are pure functions over text, so each has a test that plants the fault (L09, L47).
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

AGENTS_MD = REPO_ROOT / "AGENTS.md"

# (lines, bytes). The files were about 280 lines / 19 KB and 25 lines / 1.5 KB when this was
# written. The room is for a new rule or a fact every session needs, not for a lesson.
MAX_SIZE = {"AGENTS.md": (330, 23_000), "CLAUDE.md": (60, 5_000)}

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

# The merge rules are Clarke's (AGENTS.md, "Merge categories", 7). One phrase for each rule whose
# loss would let more through than he approved.
MERGE_RULES = (
    "every review thread resolved",
    "wherever it runs, never enqueues, except a data-only pr",
    "environment gates and the clarke lanes below stay with @clarkemoyer",
    "ci is green and the pr is conflict-free",
    "copilot has reviewed the current head",
    "asks for a decision that has not been made",
    "has a test that would fail without it",
    "a copilot `failure` (a refusal) is not covered: report it",
    "2 = could not evaluate, which counts as clarke",
    "in a workflow that holds no write credential",
    "changes that delete no line",
    "any edit to a workflow that holds a write credential",
    "and these merge rules, including the checker itself",
    "an agent verdict is necessary, not sufficient",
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
_LINE_CITATION = re.compile(r"(?:AGENTS|CLAUDE|SKILL)\.md`?:\d+")


def _read(path: pathlib.Path) -> str:
    return path.read_text(encoding="utf-8")


def _flat(text: str) -> str:
    return " ".join(text.replace("**", "").split()).lower()


def _skills() -> dict[str, str]:
    return {p.parent.name: _read(p) for p in sorted(SKILLS.glob("*/SKILL.md"))}


def size_problems(name: str, text: str) -> list[str]:
    max_lines, max_bytes = MAX_SIZE[name]
    lines, size = len(text.splitlines()), len(text.encode("utf-8"))
    if lines <= max_lines and size <= max_bytes:
        return []
    return [
        f"{name} is {lines} lines and {size} bytes; the limit is {max_lines} lines and "
        f"{max_bytes} bytes, because every session loads it. Put a lesson in "
        "docs/lessons-ledger.md and its how-to in the skill for the task "
        "(AGENTS.md, 'Where a new lesson goes')"
    ]


def missing_rules(text: str, phrases=HARD_LIMITS + MERGE_RULES) -> list[str]:
    flat = _flat(text)
    return [f"AGENTS.md lost a rule: {p!r}" for p in phrases if p not in flat]


def import_problems(claude_md: str) -> list[str]:
    """CLAUDE.md must load AGENTS.md, and must not state a limit a second time.

    Claude Code expands `@path` only outside code spans and fenced blocks, so the import has to
    stand on a line of its own.
    """
    prose = re.sub(r"^```.*?^```", "", claude_md, flags=re.M | re.S)
    problems = []
    if "@AGENTS.md" not in (line.strip() for line in prose.splitlines()):
        problems.append("CLAUDE.md has no `@AGENTS.md` line, so Claude sessions lose every rule")
    flat = _flat(claude_md)
    return problems + [f"CLAUDE.md repeats a limit: {p!r}" for p in HARD_LIMITS if p in flat]


def section_problems(agents_md: str, sources: dict[str, str]) -> list[str]:
    """Every `AGENTS.md`, "Name" pointer must match a heading or a bold lead-in there."""
    names = re.findall(r"^#+ (.+)$", agents_md, re.M) + re.findall(r"\*\*(.+?)\*\*", agents_md, re.S)
    flat_names = [_flat(n) for n in names]
    return [
        f"{where} points to AGENTS.md, {name!r}, which is not there"
        for where, text in sorted(sources.items())
        for name in re.findall(r"AGENTS\.md`?,\s+[\"“]([^\"”]+?)[,.]?[\"”]", " ".join(text.split()))
        if not any(n.startswith(_flat(name)) for n in flat_names)
    ]


def line_citation_problems(ledger: str) -> list[str]:
    return [
        f"docs/lessons-ledger.md line {n} cites {m.group(0)!r}. Cite a heading instead: a line "
        "number breaks on the next edit and would freeze the file it points into (L340, L196)"
        for n, line in enumerate(ledger.splitlines(), 1)
        for m in _LINE_CITATION.finditer(line)
    ]


def index_problems(agents_md: str, skills: set[str]) -> list[str]:
    section = agents_md.partition("## Which skill to use")[2].partition("\n## ")[0]
    named = {
        name
        for line in section.splitlines()
        if line.startswith("|")
        for name in re.findall(r"`([a-z0-9]+(?:-[a-z0-9]+)+)`", line.rsplit("|", 2)[-2])
    }
    return [f"`{s}` is not in AGENTS.md's skill table" for s in sorted(skills - named)] + [
        f"AGENTS.md's skill table names `{s}`, which does not exist" for s in sorted(named - skills)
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


def test_both_files_are_within_their_size_limits():
    problems = size_problems("AGENTS.md", _read(AGENTS_MD)) + size_problems(
        "CLAUDE.md", _read(CLAUDE_MD)
    )
    assert not problems, "\n".join(problems)


def test_agents_md_still_states_every_limit_and_merge_rule():
    problems = missing_rules(_read(AGENTS_MD))
    assert not problems, "\n".join(problems)


def test_claude_md_imports_agents_md_and_repeats_no_limit():
    problems = import_problems(_read(CLAUDE_MD))
    assert not problems, "\n".join(problems)


def test_every_section_of_agents_md_that_a_doc_names_is_there():
    files = [CLAUDE_MD, LEDGER, *SKILLS.glob("*/SKILL.md")]
    files += (REPO_ROOT / "docs" / "runbooks").glob("*.md")
    files += (REPO_ROOT / ".claude" / "routines").glob("*.md")
    sources = {str(p.relative_to(REPO_ROOT)): _read(p) for p in files}
    problems = section_problems(_read(AGENTS_MD), sources)
    assert not problems, "\n".join(problems)


def test_the_ledger_cites_no_agent_doc_by_line():
    problems = line_citation_problems(_read(LEDGER))
    assert not problems, "\n".join(problems)


def test_the_skill_table_and_the_skills_agree():
    problems = index_problems(_read(AGENTS_MD), set(_skills()))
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


def test_the_conductor_brief_does_not_send_lessons_to_the_agent_docs():
    brief = _flat(_read(REPO_ROOT / ".claude" / "routines" / "platform-conductor.md"))
    step = brief.partition("5. lessons.")[2].partition("6. end.")[0]
    assert step, "step 5 'Lessons.' is gone from platform-conductor.md; re-point this test"
    assert "never agents.md or claude.md" in step, (
        "the brief no longer says that lessons stay out of AGENTS.md and CLAUDE.md"
    )


# --- Each rule, shown failing on a planted fault ---------------------------


def test_the_size_rule_sees_too_many_lines_and_too_many_bytes():
    for name, (max_lines, max_bytes) in MAX_SIZE.items():
        assert not size_problems(name, "x\n" * max_lines)
        assert "docs/lessons-ledger.md" in size_problems(name, "x\n" * (max_lines + 1))[0]
        assert size_problems(name, "x" * (max_bytes + 1))


def test_the_rule_check_sees_one_rule_dropped():
    text = _read(AGENTS_MD)
    line = next(x for x in text.splitlines() if "**Secrets live only in Key Vault**" in x)
    problems = missing_rules(text.replace(line, ""))
    assert len(problems) == 1 and "key vault" in problems[0], problems
    # And a reworded merge rule, not only a deleted line.
    loosened = text.replace("changes that delete no line", "changes that delete few lines")
    assert loosened != text
    assert len(missing_rules(loosened)) == 1, missing_rules(loosened)


def test_the_import_rule_sees_a_missing_a_hidden_and_a_doubled_file():
    assert not import_problems("# Notes\n\n@AGENTS.md\n\nmore\n")
    assert "no `@AGENTS.md` line" in import_problems("Read `@AGENTS.md` first\n")[0]
    assert import_problems("```text\n@AGENTS.md\n```\n")
    doubled = "@AGENTS.md\n\n- **Never turn on auto-merge** here\n"
    assert "repeats a limit" in import_problems(doubled)[0]


def test_the_section_rule_sees_a_renamed_heading():
    doc = "## Merging\n\n- **Who merges (Clarke): a live\n  session.** text\n"
    good = {"a.md": 'see `AGENTS.md`, "Merging" and `AGENTS.md`,\n"Who merges"'}
    assert not section_problems(doc, good)
    assert "'Rate budget'" in section_problems(doc, {"a.md": 'see `AGENTS.md`, "Rate budget"'})[0]


def test_the_citation_rule_sees_a_line_number_and_leaves_a_heading_alone():
    row = "| L99 | x | #1 | `CLAUDE.md:607` |"
    assert "line 1" in line_citation_problems(row)[0]
    assert line_citation_problems("| L99 | x | #1 | `.claude/skills/a-b/SKILL.md:12` |")
    assert line_citation_problems("| L99 | x | #1 | `AGENTS.md:40` |")
    assert not line_citation_problems('| L99 | x | #1 | `AGENTS.md`, "Hard limits" |')


def test_the_table_rule_sees_a_missing_and_an_invented_skill():
    doc = "## Which skill to use\n\n| T | S |\n| - | - |\n| run | `a-b`, `c-d` |\n\n## Next\n"
    assert not index_problems(doc, {"a-b", "c-d"})
    assert index_problems(doc, {"a-b", "c-d", "e-f"}) == ["`e-f` is not in AGENTS.md's skill table"]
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
