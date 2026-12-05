r"""Unit tests for the Dependabot advisory deadlock detector (#1100, wf 755).

THE FINDING THIS MODULE PINS
    `Security Audit` on FFC-IN-freeforcharity.org failed 8 consecutive runs over
    4 days while the fix for every advisory it reported was already open, as two
    Dependabot PRs that could only go green TOGETHER:

        #522  bumps brace-expansion   its own audit still reports  fast-uri
        #523  bumps fast-uri          its own audit still reports  brace-expansion

    The gate audits the whole dependency tree, not the diff, so each PR is held
    red by the advisory the other one fixes and neither can ever go green alone.
    Waiting cannot fix it; "do not merge a PR with a failing required check" is
    what makes it permanent.

THE FIXTURES ARE CAPTURED, NOT WRITTEN
    Every parse assertion here runs against real tool output, because a parser
    tested only against text its own author invented asserts that the author's
    model of the format is self-consistent -- which is true whether or not the
    model is right. Both fixtures were captured on 2026-12-04:

      tests/fixtures/dependabot-deadlock/pnpm-audit-canary-41176609020.txt
        the `pnpm audit --prod --audit-level high` table from FFC-EX-canary's
        `Security Audit` run 41176609020, job 124465359162 (2026-10-31): three
        `next` advisories, each with its own `Vulnerable versions` and
        `Patched versions`.

      tests/fixtures/dependabot-deadlock/npm-audit-brace-expansion-fast-uri.txt
        a real `npm audit --omit=dev --audit-level=high` report, produced in
        this sandbox from a two-package probe. It is structurally the exact
        #522/#523 pair -- same two packages, 8 advisories on one node and 12 on
        the other.

      ...-residual-fast-uri.txt / ...-residual-brace-expansion.txt
        that same report SPLIT into its two package blocks verbatim, which is
        what each PR's own audit sees once the other package is bumped. Nothing
        was retyped; the split is the only edit.

WHAT THE CAPTURED FIXTURE CAUGHT THAT AN INVENTED ONE WOULD NOT
    The two tools count different things, and npm's printed range is a UNION.
    `brace-expansion  3.0.0 - 5.0.11` is one line standing for eight advisories,
    and npm's `2 high severity vulnerabilities` counts package NODES, not
    advisories. The detector's first draft split each npm node per GHSA and
    reconciled both formats against the advisory total; against the real report
    that declared the residual set incomplete (2 vs 20) and would have
    SUPPRESSED the very deadlock this exists to find. Both halves are pinned
    below -- `test_npm_counts_nodes_not_advisories...` and
    `test_an_npm_node_is_one_entry...`.

EVERY UNCERTAINTY MUST FAIL CLOSED
    An unparseable range, an unreadable log, an expired log: none may credit a
    PR with fixing anything, because a false credit MANUFACTURES a deadlock and
    a deadlock report tells a human to close two PRs as superseded. The
    asymmetry is the reason several cases here assert `is False` / `is None`
    rather than falsiness.
"""

from __future__ import annotations

import importlib.util
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_extract import load_workflow  # noqa: E402
from wf_report import harden_report_streams  # noqa: E402

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "audit-dependabot-advisory-deadlock.py"
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "755-dependabot-advisory-deadlock-audit.yml"
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "dependabot-deadlock"

_spec = importlib.util.spec_from_file_location("dependabot_deadlock", SCRIPT)
assert _spec is not None and _spec.loader is not None, (
    f"cannot infer an importer for the #1100 detector at {SCRIPT} "
    f"(exists={SCRIPT.exists()}) — every assertion in this module is stated "
    f"against that script, so name the path rather than failing later on a "
    f"None attribute"
)
dl = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = dl
_spec.loader.exec_module(dl)


def _fixture(name):
    path = FIXTURES / name
    assert path.exists(), (
        f"captured fixture {path} is missing; this module's parse assertions "
        f"are stated against real tool output and must not silently fall back "
        f"to invented text"
    )
    return path.read_text(encoding="utf-8")


PNPM = "pnpm-audit-canary-41176609020.txt"
NPM_BOTH = "npm-audit-brace-expansion-fast-uri.txt"
NPM_FAST_URI = "npm-audit-residual-fast-uri.txt"
NPM_BRACE = "npm-audit-residual-brace-expansion.txt"


# --------------------------------------------------------------------------
# Versions and ranges
# --------------------------------------------------------------------------


def test_versions_compare_numerically_and_not_as_strings():
    assert dl.parse_version("16.4.10") > dl.parse_version("16.4.9"), (
        "'16.4.10' sorts BELOW '16.4.9' as a string, and a lexical comparison "
        "would read a real fix as still vulnerable"
    )
    assert dl.parse_version("16.4") == dl.parse_version("16.4.0"), (
        "a two-part version must pad, or 16.4 and 16.4.0 compare by length"
    )
    assert dl.parse_version("v16.4.1") == dl.parse_version("16.4.1")
    assert dl.parse_version("not-a-version") is None
    assert dl.parse_version("") is None
    assert dl.parse_version(None) is None


def test_a_prerelease_sorts_below_its_own_release():
    """Semver, and it decides a real question.

    A Dependabot bump to `16.4.1-canary.3` must NOT be credited with clearing
    an advisory patched in `>=16.4.1`. Treating the two as equal is the
    flattering direction: it marks a PR as fixing something it does not.
    """
    assert dl.parse_version("16.4.1-rc.1") < dl.parse_version("16.4.1")
    assert (
        dl.satisfies("16.4.1-rc.1", dl.parse_range(">=16.4.1")) is False
    ), "a release candidate was credited with a fix that landed in the release"
    assert dl.satisfies("16.4.1", dl.parse_range(">=16.4.1")) is True


def test_the_printed_range_spellings_both_tools_emit_are_parsed():
    cases = [
        (">=16.4.1", "16.4.1", True),
        (">=16.4.1", "16.4.0", False),
        (">=16.0.0 <=16.4.0", "16.4.0", True),
        (">=16.0.0 <=16.4.0", "16.4.1", False),
        # npm's hyphen range. The spaces around the hyphen are what distinguish
        # it from two bare versions, which would mean something else entirely.
        ("3.0.0 - 5.0.11", "4.0.1", True),
        ("3.0.0 - 5.0.11", "5.0.12", False),
        ("<1.2.3", "1.2.2", True),
        ("<1.2.3", "1.2.3", False),
        ("*", "99.0.0", True),
        (">=1.0.0 <2.0.0 || >=3.0.0 <4.0.0", "3.5.0", True),
        (">=1.0.0 <2.0.0 || >=3.0.0 <4.0.0", "2.5.0", False),
    ]
    for spec, version, expected in cases:
        got = dl.satisfies(version, dl.parse_range(spec))
        assert got is expected, f"satisfies({version!r}, {spec!r}) == {got!r}, want {expected!r}"


def test_an_unreadable_range_is_none_and_never_a_match():
    """"Cannot say" must not collapse into either answer.

    `None` from `satisfies` is what makes `fixes` decline to credit a bump, and
    declining is the only safe direction: a false credit manufactures a
    deadlock, and a deadlock report asks a human to close two PRs.
    """
    assert dl.parse_range("something nobody printed") is None
    assert dl.satisfies("1.0.0", None) is None
    assert dl.satisfies("1.0.0", dl.parse_range("not a range")) is None
    assert dl.satisfies("not a version", dl.parse_range(">=1.0.0")) is None


# --------------------------------------------------------------------------
# Audit-report parsing, against captured output
# --------------------------------------------------------------------------


def test_the_pnpm_table_is_read_from_a_real_job_log():
    advisories, notes = dl.parse_audit_report(_fixture(PNPM))
    assert notes == [], f"the captured pnpm log reconciled with notes: {notes}"
    assert len(advisories) == 3, (
        f"the captured log declares `3 vulnerabilities found` and names three "
        f"GHSA ids; parsed {len(advisories)}"
    )
    ids = sorted(a["ghsa"] for a in advisories)
    assert ids == [
        "GHSA-2464-fhr4-w9xw",
        "GHSA-673q-mjm6-r5xr",
        "GHSA-p3m5-59mp-jv5r",
    ], f"GHSA ids read from the captured log: {ids}"
    for adv in advisories:
        assert adv["package"] == "next", adv
        assert adv["patched"] == ">=16.4.1", adv
        assert adv["vulnerable"] == ">=16.0.0 <=16.4.0", adv
    severities = sorted(a["severity"] for a in advisories)
    assert severities == ["critical", "critical", "high"], severities


def test_the_actions_log_timestamp_prefix_is_stripped():
    """The same parser must read a job log and a local run.

    A job log prefixes every line with an ISO timestamp, so without stripping it
    the table's left border never starts the line and NOTHING parses -- which
    presents as "this PR has no residual advisories", i.e. as a clean PR.
    """
    body = _fixture(PNPM)
    stamped = "\n".join(
        "2026-10-31T06:26:46.4886292Z " + line for line in body.splitlines()
    )
    plain, _ = dl.parse_audit_report(body)
    with_stamps, _ = dl.parse_audit_report(stamped)
    assert [a["key"] for a in with_stamps] == [a["key"] for a in plain], (
        "a timestamped job log parsed differently from the same text without "
        "timestamps; every real input to this script is the timestamped form"
    )
    assert len(with_stamps) == 3


def test_an_npm_node_is_one_entry_because_its_range_is_a_union():
    """The mistake the captured fixture caught.

    npm prints ONE range per vulnerable package node, and that range is the
    union of every advisory on it: `brace-expansion  3.0.0 - 5.0.11` stands for
    eight advisories. Splitting the node per GHSA and testing each against the
    union asks the same question eight times, and none of them is the question
    that decides whether the gate goes green -- `npm audit` reports the node
    until the installed version leaves the WHOLE union.
    """
    advisories, notes = dl.parse_audit_report(_fixture(NPM_BOTH))
    assert notes == [], f"the captured npm report reconciled with notes: {notes}"
    assert len(advisories) == 2, (
        f"the captured report has two vulnerable package nodes carrying 8 and 12 "
        f"advisories; parsed {len(advisories)} entries — per-GHSA splitting is "
        f"the defect this case pins"
    )
    by_pkg = {a["package"]: a for a in advisories}
    assert sorted(by_pkg) == ["brace-expansion", "fast-uri"], sorted(by_pkg)
    assert len(by_pkg["brace-expansion"]["ghsas"]) == 8, by_pkg["brace-expansion"]["ghsas"]
    assert len(by_pkg["fast-uri"]["ghsas"]) == 12, by_pkg["fast-uri"]["ghsas"]
    assert by_pkg["brace-expansion"]["vulnerable"] == "3.0.0 - 5.0.11"
    assert by_pkg["fast-uri"]["vulnerable"] == "3.0.0 - 3.1.8"
    # npm prints no patched range at all, which is why `fixes` has to fall back
    # to "outside the vulnerable range".
    assert by_pkg["fast-uri"]["patched"] is None


def test_npm_counts_nodes_not_advisories_so_reconciliation_uses_the_right_denominator():
    """The other half of the same mistake, asserted on both captured fixtures.

    pnpm's `3 vulnerabilities found` counts advisories; npm's `2 high severity
    vulnerabilities` counts nodes. A self-check that compares both against the
    advisory total fires on every healthy npm report -- and a note here means
    "no coverage claim is made from this log", so it suppresses findings.
    """
    for name in (PNPM, NPM_BOTH, NPM_FAST_URI, NPM_BRACE):
        _, notes = dl.parse_audit_report(_fixture(name))
        assert notes == [], f"{name} produced reconciliation notes: {notes}"


def test_the_reconciliation_note_fires_when_a_block_goes_unread():
    """The self-check has to discriminate, not merely be quiet.

    Doctored by deleting one package block from the captured report while
    leaving its count line alone -- which is what a reformatted report looks
    like from this parser's side.
    """
    body = _fixture(NPM_BOTH)
    marker = "fast-uri  "
    assert marker in body, (
        f"the captured npm fixture no longer contains {marker!r}; this case "
        f"mutates a real block and must not silently mutate nothing"
    )
    head, _, tail = body.partition(marker)
    # Keep the trailing summary (`2 high severity vulnerabilities`) so the
    # declared count still says two nodes while only one remains.
    summary_at = tail.find("2 high severity vulnerabilities")
    assert summary_at != -1, "the captured fixture's summary line moved"
    doctored = head + tail[summary_at:]
    advisories, notes = dl.parse_audit_report(doctored)
    assert len(advisories) == 1, advisories
    assert notes, (
        "a report declaring two vulnerable nodes while only one is readable "
        "produced no note; the residual set was silently short"
    )
    assert any("npm" in n and "incomplete" in n for n in notes), notes


def test_a_log_with_no_audit_output_at_all_is_reported_not_treated_as_clean():
    advisories, notes = dl.parse_audit_report(
        "2026-12-04T00:00:00.0000000Z Run pnpm install --frozen-lockfile\n"
        "2026-12-04T00:00:01.0000000Z ERR_PNPM_OUTDATED_LOCKFILE\n"
    )
    assert advisories == []
    assert notes, "a gate that failed before the audit ran produced no note"


# --------------------------------------------------------------------------
# Dependabot bump parsing, against live PR text
# --------------------------------------------------------------------------


def test_the_single_package_body_form_is_parsed():
    """FFC-EX-canary#20's shape, read live on 2026-12-04."""
    bumps = dl.parse_dependabot_bumps(
        "npm(deps): Bump postcss from 8.5.15 to 8.5.22",
        "Bumps [postcss](https://github.com/postcss/postcss) from 8.5.15 to 8.5.22.\n"
        "<details>\n<summary>Release notes</summary>\n</details>\n",
    )
    assert bumps == {"postcss": "8.5.22"}, bumps


def test_the_grouped_body_form_is_parsed_from_both_the_table_and_the_updates_lines():
    """FFC-EX-canary#49's shape, read live on 2026-12-04.

    Both are parsed because either can be the only complete one: Dependabot
    truncates a long group's table, and the `Updates` lines are per package.
    """
    body = (
        "Bumps the production-dependencies group with 4 updates in the / directory: "
        "[postcss](https://github.com/postcss/postcss), [react](https://github.com/react/react).\n"
        "\n"
        "| Package | From | To |\n"
        "| --- | --- | --- |\n"
        "| [postcss](https://github.com/postcss/postcss) | `8.5.28` | `8.5.29` |\n"
        "| [react](https://github.com/react/react) | `19.2.8` | `19.3.0` |\n"
        "\n"
        "Updates `postcss` from 8.5.28 to 8.5.29\n"
        "Updates `react` from 19.2.8 to 19.3.0\n"
    )
    bumps = dl.parse_dependabot_bumps(
        "npm(deps): bump the production-dependencies group across 1 directory with 4 updates",
        body,
    )
    assert bumps == {"postcss": "8.5.29", "react": "19.3.0"}, bumps


def test_a_quoted_older_bump_in_the_release_notes_cannot_lower_the_target():
    """Highest wins, and the direction matters.

    A grouped body quotes the package's changelog, which routinely names older
    versions of the same package. Taking the LAST match would credit this PR
    with 8.5.20 and then read a 8.5.22-patched advisory as unfixed -- hiding a
    real deadlock member.
    """
    body = (
        "Updates `postcss` from 8.5.15 to 8.5.22\n"
        "<blockquote>\n"
        "Bumps [postcss](https://github.com/postcss/postcss) from 8.5.18 to 8.5.20\n"
        "</blockquote>\n"
    )
    bumps = dl.parse_dependabot_bumps("", body)
    assert bumps == {"postcss": "8.5.22"}, bumps


def test_the_group_tables_header_and_separator_rows_are_not_packages():
    bumps = dl.parse_dependabot_bumps(
        "",
        "| Package | From | To |\n| --- | --- | --- |\n| [jest](https://x) | `30.4.2` | `30.5.2` |\n",
    )
    assert bumps == {"jest": "30.5.2"}, bumps


def test_the_title_alone_is_enough_when_the_body_is_empty():
    """A body can be absent; the title is the fallback and is tested as one."""
    bumps = dl.parse_dependabot_bumps("Bump brace-expansion from 4.0.0 to 5.0.12", "")
    assert bumps == {"brace-expansion": "5.0.12"}, bumps


# --------------------------------------------------------------------------
# fixes(): does a bump actually clear a residual?
# --------------------------------------------------------------------------


def _advisories(name):
    advisories, notes = dl.parse_audit_report(_fixture(name))
    assert notes == [], f"{name}: {notes}"
    return advisories


def test_a_patched_range_is_preferred_and_a_short_bump_is_not_credited():
    """pnpm states `Patched versions`, so use it rather than inferring.

    The captured canary advisories are patched in `>=16.4.1`. A bump to 16.4.0
    is inside the vulnerable range AND below the patch floor, and must not be
    credited -- the fleet sat at `^16.3.8` for weeks believing it was current.
    """
    adv = _advisories(PNPM)[0]
    assert dl.fixes(adv, {"next": "16.4.1"}) is True
    assert dl.fixes(adv, {"next": "16.4.0"}) is False
    assert dl.fixes(adv, {"next": "16.4.2"}) is True


def test_an_npm_node_with_no_patched_range_falls_back_to_leaving_the_vulnerable_one():
    """npm prints no patch floor, so the only sound test is escaping the union.

    Both directions are asserted on the real captured ranges: 4.0.1 is INSIDE
    `3.0.0 - 5.0.11` (so bumping brace-expansion to it clears nothing, which is
    exactly what the live probe's `npm audit fix --force` proposal would have
    left behind), and 5.0.12 is outside it.
    """
    brace = _advisories(NPM_BRACE)[0]
    assert brace["patched"] is None, brace
    assert dl.fixes(brace, {"brace-expansion": "4.0.1"}) is False
    assert dl.fixes(brace, {"brace-expansion": "5.0.12"}) is True


def test_a_bump_to_a_different_package_fixes_nothing():
    brace = _advisories(NPM_BRACE)[0]
    assert dl.fixes(brace, {"fast-uri": "3.1.9"}) is False
    assert dl.fixes(brace, {}) is False


def test_an_advisory_stating_no_readable_range_yields_none_not_a_credit():
    adv = dict(_advisories(NPM_BRACE)[0], vulnerable="whatever npm prints next", patched=None)
    assert dl.fixes(adv, {"brace-expansion": "5.0.12"}) is None, (
        "an unreadable range credited a bump with a fix; that is the direction "
        "that manufactures a deadlock out of nothing"
    )


# --------------------------------------------------------------------------
# find_deadlocks(): the detection rule
# --------------------------------------------------------------------------


def _pr(number, title, residual, bumps=None):
    return {
        "number": number,
        "title": title,
        "url": "https://github.com/FreeForCharity/x/pull/%d" % number,
        "residual": residual,
        "bumps": bumps if bumps is not None else dl.parse_dependabot_bumps(title, ""),
    }


def _the_522_523_pair():
    """The #1100 incident, rebuilt from the captured report's two blocks.

    Target versions are chosen to clear each node's real union range (5.0.12
    escapes `3.0.0 - 5.0.11`, 3.1.9 escapes `3.0.0 - 3.1.8`), which is what
    makes each PR genuinely the other's fix.
    """
    a = _pr(522, "Bump brace-expansion from 4.0.0 to 5.0.12", _advisories(NPM_FAST_URI))
    b = _pr(523, "Bump fast-uri from 3.0.0 to 3.1.9", _advisories(NPM_BRACE))
    return a, b


def test_the_1100_deadlock_is_detected():
    a, b = _the_522_523_pair()
    groups = dl.find_deadlocks([a, b])
    assert len(groups) == 1, f"the #522/#523 pair produced {len(groups)} groups"
    group = groups[0]
    assert [p["number"] for p in group["prs"]] == [522, 523], group["prs"]
    packages = sorted(adv["package"] for adv in group["advisories"])
    assert packages == ["brace-expansion", "fast-uri"], packages
    assert group["union_bumps"] == {
        "brace-expansion": "5.0.12",
        "fast-uri": "3.1.9",
    }, group["union_bumps"]
    assert "ONE PR" in group["remedy"], group["remedy"]


def test_removing_one_member_stops_the_report_ac5():
    """#1100 AC5: prove the detector fails without its input.

    Same fixture, one PR removed. The remaining PR is still red and its
    residual is still real -- it is simply nobody's partner any more, which is
    an ordinary unfixed advisory and deliberately not reported.
    """
    a, b = _the_522_523_pair()
    assert dl.find_deadlocks([a, b]), "control: the pair must be detected first"
    assert dl.find_deadlocks([a]) == [], "a lone failing PR was reported as a deadlock"
    assert dl.find_deadlocks([b]) == []


def test_mutating_the_bump_so_it_no_longer_clears_the_partner_stops_the_report():
    """AC5 from the other side: keep both PRs, break the coverage.

    4.0.1 is inside `brace-expansion`'s real union range, so PR #522 bumping to
    it no longer clears #523's residual and the pair is not a deadlock. This is
    the discrimination that matters -- the detector must key on whether the
    version CLEARS the advisory, not on whether the package names match.
    """
    a, b = _the_522_523_pair()
    assert dl.find_deadlocks([a, b]), "control"
    a_short = dict(a, bumps={"brace-expansion": "4.0.1"})
    assert dl.find_deadlocks([a_short, b]) == [], (
        "a bump that lands INSIDE the vulnerable range was credited with "
        "clearing it, so two PRs that cannot fix each other read as a deadlock"
    )


def test_an_ordinary_unfixed_advisory_is_not_reported_ac3():
    """#1100 AC3, stated as the issue states it.

    A third PR whose residual nobody fixes must not be dragged into the group,
    and must not be reported on its own. Mixing a backlog item into this signal
    is what makes the signal useless -- 793 open Dependabot PRs is the scale.
    """
    a, b = _the_522_523_pair()
    orphan_residual = _advisories(PNPM)  # `next`, which nothing here bumps
    c = _pr(600, "Bump lodash from 4.17.20 to 4.17.21", orphan_residual)
    groups = dl.find_deadlocks([a, b, c])
    assert len(groups) == 1, groups
    assert [p["number"] for p in groups[0]["prs"]] == [522, 523], groups[0]["prs"]
    assert dl.find_deadlocks([c]) == []


def test_a_pr_covered_only_through_a_dropped_pr_is_itself_dropped():
    """Why the rule is a fixpoint and not a pairwise scan.

    C's residual is cleared by B, but B's residual is cleared by nobody. Once B
    goes, C is uncovered too. A single pass over pairs would report {B, C} on
    the strength of the one edge it can see.
    """
    next_adv = _advisories(PNPM)
    brace = _advisories(NPM_BRACE)
    b = _pr(700, "Bump next from 16.3.8 to 16.4.2", brace)  # needs brace-expansion fixed
    c = _pr(701, "Bump brace-expansion from 4.0.0 to 5.0.12", next_adv)  # needs next fixed
    # Control: these two DO cover each other, so they are a deadlock.
    assert len(dl.find_deadlocks([b, c])) == 1, "control pair must be detected"
    # Now break it one way only: c no longer clears b's residual.
    c_short = dict(c, bumps={"brace-expansion": "4.0.1"})
    assert dl.find_deadlocks([b, c_short]) == [], (
        "b is uncovered once c's bump stops clearing its residual, and c is "
        "then covered only through a PR that is no longer in the set"
    )


def test_two_unrelated_deadlocks_in_one_repo_are_two_groups():
    """Connected components, not one bag.

    Reporting them merged would hand a human one remedy that is really two, and
    a combined PR built from the union would carry four bumps where two are
    needed.
    """
    a, b = _the_522_523_pair()
    next_adv = _advisories(PNPM)
    postcss_adv = [
        dict(next_adv[0], package="postcss", vulnerable=">=8.0.0 <=8.5.28", patched=">=8.5.29", key="postcss-x")
    ]
    c = _pr(800, "Bump next from 16.3.8 to 16.4.2", postcss_adv)
    d = _pr(801, "Bump postcss from 8.5.28 to 8.5.29", next_adv)
    groups = dl.find_deadlocks([a, b, c, d])
    assert len(groups) == 2, [[p["number"] for p in g["prs"]] for g in groups]
    members = sorted(tuple(p["number"] for p in g["prs"]) for g in groups)
    assert members == [(522, 523), (800, 801)], members


def test_a_pr_with_no_residual_cannot_be_a_member():
    """A green or unparsed PR has made no claim about what it still needs."""
    a, b = _the_522_523_pair()
    empty = _pr(900, "Bump brace-expansion from 4.0.0 to 5.0.12", [])
    groups = dl.find_deadlocks([empty])
    assert groups == [], groups
    # And its presence does not change the real pair's verdict.
    assert len(dl.find_deadlocks([a, b, empty])) == 1


# --------------------------------------------------------------------------
# The sweep's transport, with an injected request function
# --------------------------------------------------------------------------


class _FakeRequest:
    """Routes by URL substring and records every call.

    The call log is asserted on, because the short-circuit this script depends
    on for its REST budget is a claim about calls NOT made, and that is not
    visible in any return value.
    """

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def __call__(self, url, token, accept=None, raw=False):
        self.calls.append(url)
        for fragment, payload in self.routes.items():
            if fragment in url:
                if isinstance(payload, Exception):
                    raise payload
                return payload
        raise AssertionError(f"the fake transport has no route for {url}")


def test_only_dependabot_prs_are_considered():
    fake = _FakeRequest(
        {
            "/pulls?": [
                {
                    "number": 1,
                    "title": "Bump x from 1 to 2",
                    "body": "",
                    "html_url": "u",
                    "user": {"login": "dependabot[bot]"},
                    "head": {"sha": "a" * 40},
                },
                {
                    "number": 2,
                    "title": "feat: something a human wrote",
                    "body": "",
                    "html_url": "u",
                    "user": {"login": "clarkemoyer"},
                    "head": {"sha": "b" * 40},
                },
            ]
        }
    )
    prs = dl.fetch_open_dependabot_prs("FreeForCharity/x", "t", request=fake)
    assert [p["number"] for p in prs] == [1], prs


def test_a_repo_with_fewer_than_two_dependabot_prs_costs_exactly_one_call():
    """The short-circuit the REST budget depends on.

    #1057 measured 793 open Dependabot PRs across 62 repos on a shared
    5,000/hr budget. A deadlock needs at least two failing PRs in one repo, so
    a repo with fewer than two Dependabot PRs must cost one call and stop.
    Asserted on the call log, because no return value shows a call not made.
    """
    fake = _FakeRequest(
        {
            "/pulls?": [
                {
                    "number": 1,
                    "title": "Bump x from 1 to 2",
                    "body": "",
                    "html_url": "u",
                    "user": {"login": "dependabot[bot]"},
                    "head": {"sha": "a" * 40},
                }
            ]
        }
    )
    result = dl.sweep_repo("FreeForCharity/x", "t", request=fake)
    assert result["dependabot_prs"] == 1, result
    assert result["groups"] == []
    assert len(fake.calls) == 1, fake.calls


def test_the_failing_audit_check_is_selected_and_a_green_or_running_one_is_not():
    runs = {
        "/check-runs": {
            "check_runs": [
                {"name": "Test and Build", "status": "completed", "conclusion": "failure"},
                {"name": "pnpm audit (production)", "status": "completed", "conclusion": "success"},
            ]
        }
    }
    fake = _FakeRequest(runs)
    check, note = dl.fetch_failing_audit_check("o/r", "s" * 40, "t", request=fake)
    assert check is None and note is None, (
        "a non-audit failure was read as the audit gate failing"
    )

    runs["/check-runs"]["check_runs"][1] = {
        "name": "npm audit (production)",
        "status": "in_progress",
        "conclusion": None,
    }
    check, note = dl.fetch_failing_audit_check("o/r", "s" * 40, "t", request=_FakeRequest(runs))
    assert check is None and note is None, "a still-running audit was read as a verdict"

    runs["/check-runs"]["check_runs"][1] = {
        "name": "npm audit (production)",
        "status": "completed",
        "conclusion": "failure",
        "details_url": "https://github.com/o/r/actions/runs/1/job/2",
    }
    check, note = dl.fetch_failing_audit_check("o/r", "s" * 40, "t", request=_FakeRequest(runs))
    assert note is None and check is not None and check["name"] == "npm audit (production)"


def test_unreadable_check_runs_are_a_note_and_never_a_green_gate():
    fake = _FakeRequest({"/check-runs": ValueError("rate limited")})
    check, note = dl.fetch_failing_audit_check("o/r", "s" * 40, "t", request=fake)
    assert check is None
    assert note and "could not be read" in note, note


def test_the_job_log_is_fetched_by_the_actions_job_id_from_details_url():
    """A check run's `id` is not an Actions job id.

    Using it returns somebody else's log or a 404, and the only place the job
    id appears is the check run's own `details_url`.
    """
    fake = _FakeRequest({"/actions/jobs/987654/logs": "# npm audit report\n"})
    check = {
        "name": "npm audit (production)",
        "id": 111,
        "details_url": "https://github.com/o/r/actions/runs/123/job/987654",
    }
    log, note = dl.fetch_check_log("o/r", check, "t", request=fake)
    assert note is None and log == "# npm audit report\n"
    assert fake.calls == ["https://api.github.com/repos/o/r/actions/jobs/987654/logs"], fake.calls


def test_an_expired_log_is_reported_and_contributes_no_deadlock():
    fake = _FakeRequest({"/actions/jobs/2/logs": ValueError("410 Gone")})
    check = {"name": "audit", "details_url": "https://github.com/o/r/actions/runs/1/job/2"}
    log, note = dl.fetch_check_log("o/r", check, "t", request=fake)
    assert log is None
    assert note and "logs expire" in note, note


def test_a_check_with_no_actions_job_in_its_details_url_is_a_note():
    log, note = dl.fetch_check_log("o/r", {"name": "audit", "details_url": ""}, "t")
    assert log is None
    assert note and "no Actions job" in note, note


def test_an_unreadable_pr_listing_raises_incomplete_rather_than_returning_empty():
    fake = _FakeRequest({"/pulls?": ValueError("502")})
    try:
        dl.fetch_open_dependabot_prs("o/r", "t", request=fake)
    except dl.Incomplete as exc:
        assert "cannot list open PRs" in str(exc), exc
    else:
        raise AssertionError(
            "an unreadable PR listing returned normally; a sweep that could not "
            "read its own input must never report a clean repo"
        )


def test_the_org_listing_filters_by_prefix_and_skips_archived():
    fake = _FakeRequest(
        {
            "/repos?type=public": [
                {"name": "FFC-EX-a.org", "archived": False},
                {"name": "FFC-EX-old.org", "archived": True},
                {"name": "FFC-IN-ffcadmin.org", "archived": False},
                {"name": "Some-Other-Repo", "archived": False},
            ]
        }
    )
    names = dl.fetch_repos("FreeForCharity", ["FFC-EX-", "FFC-IN-"], "t", request=fake)
    assert names == [
        "FreeForCharity/FFC-EX-a.org",
        "FreeForCharity/FFC-IN-ffcadmin.org",
    ], names


# --------------------------------------------------------------------------
# Reporting, the rolling issue, and the exit-code contract
# --------------------------------------------------------------------------


def _results_with_one_group():
    a, b = _the_522_523_pair()
    groups = dl.find_deadlocks([a, b])
    assert groups, "control"
    return [
        {
            "repo": "FreeForCharity/FFC-IN-freeforcharity.org",
            "dependabot_prs": 2,
            "failing": 2,
            "groups": groups,
            "unreadable": ["a log that aged out"],
            "candidates": [],
        }
    ]


def test_the_report_names_the_prs_the_advisories_and_the_remedy():
    text = dl.render(_results_with_one_group())
    for needle in ("DEADLOCK", "#522", "#523", "brace-expansion", "fast-uri", "remedy:"):
        assert needle in text, f"the report does not name {needle!r}:\n{text}"


def test_a_vulnerable_range_is_never_rendered_under_the_word_patched():
    """npm prints no patch floor, and mislabelling the fallback inverts it.

    `patched 3.0.0 - 3.1.8` reads as "fixed in 3.1.8" when 3.1.8 is the last
    VULNERABLE version. A reader acting on that bumps to the one version that
    certainly does not help. Asserted in both renderers, because they rendered
    this differently and only one of them was right.
    """
    results = _results_with_one_group()
    for text in (dl.render(results), dl.issue_body(results, "Z")):
        assert "patched 3.0.0 - 3.1.8" not in text, text
        assert "patched `3.0.0 - 3.1.8`" not in text, text
        assert "outside" in text, (
            f"the fallback does not say the range is the vulnerable one:\n{text}"
        )


def test_the_report_distinguishes_unreadable_from_a_finding():
    """A coverage limit must be visible and must not read as a deadlock.

    A monitor that drops what it could not parse reports a clean fleet for a
    reason that has nothing to do with the fleet (#966).
    """
    clean = [
        {
            "repo": "FreeForCharity/FFC-EX-canary",
            "dependabot_prs": 13,
            "failing": 0,
            "groups": [],
            "unreadable": ["the log for FreeForCharity/FFC-EX-canary job 1 is unavailable"],
            "candidates": [],
        }
    ]
    text = dl.render(clean)
    assert "deadlocks: 0" in text, text
    assert "unreadable: 1" in text, text
    assert "not a finding" in text, text
    assert dl.has_findings(clean) is False, (
        "an unreadable log was scored as a finding; an expired Actions log is "
        "not a defect and failing on it reproduces #992's alert loop"
    )


def test_an_npm_nodes_many_advisories_all_appear_in_the_rolling_issue():
    body = dl.issue_body(_results_with_one_group(), "2026-12-04T00:00:00Z")
    assert dl.ROLLING_MARKER in body, body[:200]
    assert "and 9 more" in body or "and 5 more" in body, (
        "a node carrying 12 advisories rendered without saying how many were "
        "elided; the reader cannot tell one advisory from twelve"
    )
    assert "ONE PR" in body
    assert "755." in body, "the rolling issue does not name the workflow that manages it"
    assert "backlog" in body, (
        "the rolling issue does not say what it deliberately omits, so a reader "
        "will read the absence of their red PR as this monitor being broken"
    )


def test_find_rolling_issue_matches_the_marker_and_skips_pull_requests():
    """#980: the caller can CLOSE what this selects, so it must not select a PR."""
    items = [
        {"number": 1, "body": "unrelated"},
        {"number": 2, "body": "a PR quoting " + dl.ROLLING_MARKER, "pull_request": {"url": "x"}},
        {"number": 3, "body": "header\n" + dl.ROLLING_MARKER + "\nbody"},
    ]
    found = dl.find_rolling_issue(items)
    assert found and found["number"] == 3, found
    assert dl.find_rolling_issue([]) is None
    assert dl.find_rolling_issue(None) is None


class _FakeApi:
    def __init__(self, issues):
        self.issues = issues
        self.calls = []

    def __call__(self, method, path, token, payload=None):
        self.calls.append((method, path, payload))
        if method == "GET" and "/issues?" in path:
            return self.issues
        if method == "POST" and path.endswith("/issues"):
            return {"number": 4242}
        return {}


def test_a_clean_sweep_with_no_open_issue_writes_nothing_ac4():
    """#1100 AC4: silent when clean."""
    api = _FakeApi([])
    action = dl.upsert_rolling_issue([], "2026-12-04T00:00:00Z", "t", api=api)
    assert action == "clean/no-issue", action
    writes = [c for c in api.calls if c[0] != "GET"]
    assert writes == [], f"a clean sweep wrote something: {writes}"


def test_a_clean_sweep_closes_an_open_rolling_issue():
    api = _FakeApi([{"number": 77, "body": dl.ROLLING_MARKER}])
    action = dl.upsert_rolling_issue([], "2026-12-04T00:00:00Z", "t", api=api)
    assert action == "closed/#77", action
    methods = [(m, p.split("/")[-1]) for m, p, _ in api.calls if m != "GET"]
    assert ("POST", "comments") in methods, methods
    patches = [p for m, p, pl in api.calls if m == "PATCH" and (pl or {}).get("state") == "closed"]
    assert patches, api.calls


def test_findings_open_a_new_rolling_issue_with_the_triage_labels():
    api = _FakeApi([])
    action = dl.upsert_rolling_issue(
        _results_with_one_group(), "2026-12-04T00:00:00Z", "t", api=api
    )
    assert action == "opened/#4242", action
    created = [pl for m, p, pl in api.calls if m == "POST" and p.endswith("/issues")]
    assert created, api.calls
    assert created[0]["labels"] == list(dl.ROLLING_LABELS), created[0]["labels"]
    assert created[0]["title"] == dl.ROLLING_TITLE


def test_findings_update_an_existing_rolling_issue_and_reconverge_its_labels():
    """An upsert has to converge the labels too, not only the body.

    A stripped triage label is how a rolling issue falls out of the queries
    people watch, which is indistinguishable from the finding having cleared.
    """
    api = _FakeApi([{"number": 88, "body": "old body\n" + dl.ROLLING_MARKER}])
    action = dl.upsert_rolling_issue(
        _results_with_one_group(), "2026-12-04T00:00:00Z", "t", api=api
    )
    assert action == "updated/#88", action
    label_posts = [pl for m, p, pl in api.calls if m == "POST" and p.endswith("/labels")]
    assert label_posts and label_posts[0]["labels"] == list(dl.ROLLING_LABELS), api.calls
    closes = [pl for m, p, pl in api.calls if m == "PATCH" and (pl or {}).get("state")]
    assert not closes, f"an upsert with findings closed the issue: {api.calls}"


def test_main_exits_2_on_findings_and_0_when_clean_and_1_when_blind():
    """The exit-code contract, exercised rather than read off the source.

    2 rather than 1 for findings is what keeps this monitor out of the state
    #992 describes: 740 watches failing scheduled runs, so a monitor that fails
    on every finding becomes the thing 740 alerts about, daily, and the loop
    needed a human to break it twice. 1 stays reserved for "this audit went
    blind", which should alert.
    """
    import os

    saved_sweep = dl.sweep_repo
    saved_token = os.environ.get("GH_TOKEN")
    os.environ["GH_TOKEN"] = "fake"
    try:
        findings = _results_with_one_group()[0]
        dl.sweep_repo = lambda repo, token, **kw: findings
        assert dl.main(["--repo", "o/r", "--generated-at", "Z"]) == 2

        dl.sweep_repo = lambda repo, token, **kw: {
            "repo": repo,
            "dependabot_prs": 0,
            "failing": 0,
            "groups": [],
            "unreadable": [],
            "candidates": [],
        }
        assert dl.main(["--repo", "o/r", "--generated-at", "Z"]) == 0

        def blind(repo, token, **kw):
            raise dl.Incomplete("the PR listing could not be read")

        dl.sweep_repo = blind
        assert dl.main(["--repo", "o/r", "--generated-at", "Z"]) == 1
    finally:
        dl.sweep_repo = saved_sweep
        if saved_token is None:
            os.environ.pop("GH_TOKEN", None)
        else:
            os.environ["GH_TOKEN"] = saved_token


def test_main_refuses_an_empty_repo_set_rather_than_reporting_a_clean_fleet():
    import os

    saved = dl.fetch_repos
    saved_token = os.environ.get("GH_TOKEN")
    os.environ["GH_TOKEN"] = "fake"
    try:
        dl.fetch_repos = lambda *a, **kw: []
        assert dl.main(["--org", "FreeForCharity", "--generated-at", "Z"]) == 1, (
            "an empty repository set exited clean; that reports an unswept "
            "fleet as free of deadlocks"
        )
    finally:
        dl.fetch_repos = saved
        if saved_token is None:
            os.environ.pop("GH_TOKEN", None)
        else:
            os.environ["GH_TOKEN"] = saved_token


def test_the_json_payload_is_json():
    results = _results_with_one_group()
    payload = json.dumps({"generated_at": "Z", "repos": results}, sort_keys=True)
    back = json.loads(payload)
    assert back["repos"][0]["groups"][0]["prs"][0]["number"] == 522, back


# --------------------------------------------------------------------------
# Workflow 755 wiring
# --------------------------------------------------------------------------


def test_the_workflow_exists_and_declares_the_expected_triggers():
    wf = load_workflow(WORKFLOW)
    triggers = wf.get("on") if "on" in wf else wf.get(True)
    assert triggers is not None, f"755 declares no `on:` block: {sorted(wf)}"
    assert "schedule" in triggers, triggers
    assert "workflow_dispatch" in triggers, triggers
    crons = [entry["cron"] for entry in triggers["schedule"]]
    assert crons == ["37 8 * * 2"], crons


def test_the_cron_minute_collides_with_no_other_hub_workflow():
    """Three org-wide readers on one 5,000/hr budget must not contend.

    741 sweeps the same fleet Monday 07:30 and 738 Monday 07:00. A collision
    here does not fail anything visibly -- it just makes one of the three run
    short of budget and report less than it swept, which is the failure this
    repo keeps paying for.
    """
    mine = "37 8 * * 2"
    minute = mine.split()[0]
    collisions = []
    for path in sorted((REPO_ROOT / ".github" / "workflows").glob("*.yml")):
        if path.name == WORKFLOW.name:
            continue
        text = path.read_text(encoding="utf-8")
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped.startswith("- cron:"):
                continue
            spec = stripped.split(":", 1)[1].strip().strip("'\"")
            if spec.split()[0] == minute:
                collisions.append("%s (%s)" % (path.name, spec))
    assert not collisions, (
        f"minute :{minute} is already used by {collisions}; pick another or "
        f"state here why sharing it is safe"
    )


def test_the_workflow_enters_no_environment_and_holds_no_key_vault_credential():
    """A security monitor must not depend on a gate or a rotatable credential.

    744 carries the same reasoning: a monitor that needs the credential whose
    death it reveals goes dark exactly when it is needed, and one that pauses at
    an approval gate reports nothing until somebody approves it.
    """
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "environment:" not in text, (
        "755 declares an environment; an ungated read-only monitor must not"
    )
    for forbidden in ("keyvault", "key-vault", "azure/login", "secrets."):
        assert forbidden not in text.lower().replace("secrets.github_token", ""), (
            f"755 references {forbidden!r}; it is meant to run on the ambient "
            f"GITHUB_TOKEN alone"
        )


def test_the_job_declares_read_contents_and_write_issues_only():
    wf = load_workflow(WORKFLOW)
    assert wf["permissions"] == {"contents": "read", "issues": "write"}, wf["permissions"]


def test_the_job_bounds_its_runtime():
    wf = load_workflow(WORKFLOW)
    timeout = wf["jobs"]["audit"].get("timeout-minutes")
    assert isinstance(timeout, int) and 0 < timeout < 360, (
        f"755's job declares timeout-minutes={timeout!r}; GitHub's default is "
        f"360 minutes and this job walks ~60 repositories over the network"
    )


def test_the_workflow_does_not_fail_the_job_on_a_finding():
    """#1100 AC4 / #992, asserted on the shipped body rather than on the prose.

    The script's exit 2 must be absorbed. If the job failed on it, 740 would
    open a rolling "scheduled workflow failing" alert for every deadlock and
    this monitor would become the thing the alerting layer alerts about.
    """
    body = WORKFLOW.read_text(encoding="utf-8")
    sweep = body[body.index("Sweep for Dependabot advisory deadlocks") :]
    assert "case \"$rc\" in" in sweep, sweep[:400]
    two = sweep.index("2)")
    after_two = sweep[two : sweep.index("*)")]
    assert "exit 0" in after_two, (
        f"exit code 2 (findings) does not end in `exit 0`, so a deadlock would "
        f"fail the run:\n{after_two}"
    )
    assert "exit 1" not in after_two, after_two
    blind = sweep[sweep.index("*)") :]
    assert "exit 1" in blind, (
        f"the catch-all branch does not fail; an audit that went blind would "
        f"report as a clean one:\n{blind}"
    )


def test_the_dispatch_inputs_reach_the_script_through_env_and_not_the_body():
    """#1080: a free-text dispatch input must not be interpolated into `run:`."""
    body = WORKFLOW.read_text(encoding="utf-8")
    run_start = body.index("        run: |")
    run_body = body[run_start:]
    assert "${{ inputs." not in run_body, (
        "a dispatch input is interpolated into the shell body; it must arrive "
        "through `env:` instead"
    )
    assert "INPUT_REPOS" in run_body and "INPUT_REPORT_ISSUE" in run_body, run_body[:400]


def test_the_scheduled_lane_enumerates_the_fleet_the_way_this_repo_already_does():
    """`gh repo list`, not the script's own REST `--org` mode.

    The script has both, and the REST path (`orgs/{org}/repos`) is tested here
    only against an injected transport -- nothing has demonstrated how that
    endpoint behaves under a repo-scoped job token, and a weekly scheduled lane
    is a bad place to find out. 738 and 741 both enumerate this fleet with
    `gh repo list` on the ambient token, so that is the proven mechanism.

    Asserted rather than left to the header comment, because the two spellings
    are one word apart and the failure would be an INCOMPLETE exit on the first
    real run.
    """
    body = WORKFLOW.read_text(encoding="utf-8")
    assert "gh repo list FreeForCharity" in body, (
        "755 does not enumerate the fleet with `gh repo list`; see 738/741"
    )
    assert "--org FreeForCharity" not in body.split("# The fleet is enumerated")[-1].split("fi\n")[0], (
        "755's scheduled path passes --org, which uses the untested REST "
        "enumeration instead of `gh repo list`"
    )


def test_an_empty_fleet_listing_fails_the_run_rather_than_sweeping_nothing():
    """A sweep of zero repos would otherwise exit 0 and read as "no deadlocks"."""
    body = WORKFLOW.read_text(encoding="utf-8")
    assert "${#repos[@]}\" -eq 0" in body, body[body.index("gh repo list") :][:600]
    guard = body[body.index('"${#repos[@]}" -eq 0') :][:400]
    assert "::error::" in guard and "exit 1" in guard, guard


def test_the_workflow_invokes_the_detector_this_module_tests():
    body = WORKFLOW.read_text(encoding="utf-8")
    assert "scripts/audit-dependabot-advisory-deadlock.py" in body, (
        "755 does not run the script this module's assertions are about"
    )


def test_the_safety_table_and_the_catalog_both_carry_755():
    doc = (REPO_ROOT / "docs" / "workflow-safety-and-approvals.md").read_text(encoding="utf-8")
    assert "| 755 " in doc, (
        "755 has no row in docs/workflow-safety-and-approvals.md; "
        "check-workflow-doc-consistency.py fails CI on that, and the row is "
        "what an operator judges a run against"
    )
    catalog = json.loads(
        (REPO_ROOT / "docs" / "workflow-catalog.json").read_text(encoding="utf-8")
    )
    entry = [w for w in catalog["workflows"] if w["number"] == 755]
    assert len(entry) == 1, [w["number"] for w in catalog["workflows"]][-8:]
    assert entry[0]["safetyLevel"] == "Reads", entry[0]
    assert entry[0]["environments"] == [], entry[0]


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_")]

# Every case here is pure Python plus YAML/text reads: no PowerShell host, no
# node, no network. Tool absence cannot turn "could not run" into "everything
# passed" (#1182), and the transport is injected rather than mocked at the
# socket, so no case can accidentally reach GitHub.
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
