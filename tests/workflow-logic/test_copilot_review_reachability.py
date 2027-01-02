"""A `copilot_code_review` rule an author bypasses is a rule that cannot fire (#1971).

`copilot_review_condition2.py` reports `NOT_ARMED` for "no check run on this
head". That one word covers two states whose remedies are opposites -- *not yet*
(wait ~10 minutes, re-request) and *not ever* (the author is exempt; only a
ruleset change helps). `check-copilot-review-reachability.py` separates them.

The fixtures are the hub's real configuration, read 2026-12-22:

  * `FFC Branch Protection - Default Branch` [active] -- carries
    `copilot_code_review`, bypass `OrganizationAdmin/None/always`
  * `Protect Main` [active] -- carries `copilot_code_review`, same bypass
  * `Merge Queue + Branch Up-to-Date` [active] -- `RepositoryRole/5/always`,
    carries no copilot rule
  * `FFC Repo Protection` [active] -- carries no copilot rule

and the two author permissions that discriminate: `clarkemoyer` is `admin`
(every agent authenticates as him) and `mmatchyn2` is `read`.

That pair is the whole point, and it is why these tests are not a restatement of
the implementation. On this one configuration the verdict must come out
UNREACHABLE for the admin author and REACHABLE for the read author -- so an
implementation that ignores the author, or that reads a bypass as a property of
the repository rather than of the actor, fails `..._reachable_for_a_read_...`
while passing everything else. The behavioural record agrees: across the 100
most recent pull requests, the 98 authored by `clarkemoyer` carry no Copilot
review since 2026-11-30, while #2059 -- the single `mmatchyn2` PR, opened
2026-12-16, inside the window #1971 describes as a total outage -- drew six
genuine `<!-- ccr-overview-v2 -->` reviews.

Every "could not tell" case asserts UNVERIFIED rather than REACHABLE. That is
the direction that matters: a false REACHABLE sends a run back to waiting and
re-requesting against a rule that will never fire, which is the 22-day failure
this script exists to end.

Pure Python against the module's own helpers -- no `gh`, no network, no
`subprocess`, so this runs on the Conductor's Windows host too (#1119).
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import pathlib
import sys
import urllib.error

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_report import harden_report_streams

_SCRIPT = (
    pathlib.Path(__file__).resolve().parents[2]
    / "scripts"
    / "check-copilot-review-reachability.py"
)
_spec = importlib.util.spec_from_file_location("_copilot_reachability", _SCRIPT)
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)

assess = _mod.assess
bypass_coverage = _mod.bypass_coverage
ruleset_exempts = _mod.ruleset_exempts
is_candidate = _mod.is_candidate

REACHABLE = _mod.REACHABLE
UNREACHABLE = _mod.UNREACHABLE
UNVERIFIED = _mod.UNVERIFIED
COVERS = _mod.COVERS
EXCLUDED = _mod.EXCLUDED
UNKNOWN = _mod.UNKNOWN

ORG_ADMIN_ALWAYS = {
    "actor_type": "OrganizationAdmin",
    "actor_id": None,
    "bypass_mode": "always",
}


def _ruleset(name, rules, bypass, enforcement="active"):
    return {
        "name": name,
        "enforcement": enforcement,
        "rules": [{"type": t} for t in rules],
        "bypass_actors": list(bypass),
    }


# The hub's real rulesets, read 2026-12-22.
BRANCH_PROTECTION = _ruleset(
    "FFC Branch Protection - Default Branch",
    [
        "deletion",
        "non_fast_forward",
        "pull_request",
        "copilot_code_review",
        "code_quality",
        "required_status_checks",
    ],
    [ORG_ADMIN_ALWAYS],
)
PROTECT_MAIN = _ruleset(
    "Protect Main",
    [
        "deletion",
        "non_fast_forward",
        "pull_request",
        "code_scanning",
        "code_quality",
        "copilot_code_review",
    ],
    [ORG_ADMIN_ALWAYS],
)
MERGE_QUEUE = _ruleset(
    "Merge Queue + Branch Up-to-Date",
    ["merge_queue", "required_status_checks"],
    [{"actor_type": "RepositoryRole", "actor_id": 5, "bypass_mode": "always"}],
)
REPO_PROTECTION = _ruleset(
    "FFC Repo Protection",
    ["repository_delete", "repository_transfer", "repository_name"],
    [ORG_ADMIN_ALWAYS],
)

HUB_RULESETS = [BRANCH_PROTECTION, REPO_PROTECTION, MERGE_QUEUE, PROTECT_MAIN]


def test_the_measured_hub_configuration_is_unreachable_for_an_admin_author():
    """Every agent authenticates as an admin, so no agent PR can draw a review."""
    verdict, findings = assess(HUB_RULESETS, "admin")
    assert verdict == UNREACHABLE, f"expected UNREACHABLE for an admin author, got {verdict}"
    joined = " | ".join(findings)
    assert "FFC Branch Protection - Default Branch" in joined, joined
    assert "Protect Main" in joined, joined


def test_the_same_configuration_is_reachable_for_a_read_permission_author():
    """The #2059 control: identical rulesets, non-admin author, review reachable.

    An implementation that treats a bypass as a property of the repository
    rather than of the actor returns UNREACHABLE here and is wrong -- #2059
    really did draw six reviews from exactly this configuration.
    """
    verdict, _ = assess(HUB_RULESETS, "read")
    assert verdict == REACHABLE, f"expected REACHABLE for a read author, got {verdict}"


def test_a_ruleset_carrying_no_copilot_rule_is_not_a_candidate():
    """The merge-queue and repo-protection rulesets bypass admins too.

    Scoring those as candidates would make the verdict UNREACHABLE for reasons
    that have nothing to do with code review.
    """
    assert is_candidate(BRANCH_PROTECTION)
    assert is_candidate(PROTECT_MAIN)
    assert not is_candidate(MERGE_QUEUE)
    assert not is_candidate(REPO_PROTECTION)


def test_an_inactive_ruleset_carrying_the_rule_is_not_protection():
    """`evaluate`/`disabled` rulesets request nothing, so they are not candidates."""
    for enforcement in ("evaluate", "disabled"):
        inactive = _ruleset(
            "Protect Main", ["copilot_code_review"], [], enforcement=enforcement
        )
        assert not is_candidate(inactive), enforcement
        verdict, _ = assess([inactive], "read")
        assert verdict == UNVERIFIED, (
            f"an only-{enforcement} copilot ruleset must be UNVERIFIED, got {verdict}"
        )


def test_no_candidate_ruleset_reports_unverified_rather_than_reachable():
    """Nothing requesting the review is not the same as the review being available."""
    verdict, findings = assess([MERGE_QUEUE, REPO_PROTECTION], "admin")
    assert verdict == UNVERIFIED, f"expected UNVERIFIED, got {verdict}"
    assert any("copilot_code_review" in f for f in findings), findings


def test_unreadable_rulesets_report_unverified_rather_than_reachable():
    """`None` means the read failed; a failed read must never render as safe."""
    verdict, findings = assess(None, "admin")
    assert verdict == UNVERIFIED, f"expected UNVERIFIED, got {verdict}"
    assert any("could not be read" in f for f in findings), findings


def test_a_missing_bypass_actors_key_is_unknown_not_clean():
    """A truncated payload must not be read as "no bypass actors"."""
    truncated = {
        "name": "Protect Main",
        "enforcement": "active",
        "rules": [{"type": "copilot_code_review"}],
    }
    assert ruleset_exempts(truncated, "admin") == UNKNOWN
    verdict, _ = assess([truncated], "admin")
    assert verdict == UNVERIFIED, f"expected UNVERIFIED, got {verdict}"


def test_a_null_bypass_actors_value_is_unknown_not_clean():
    """`bypass_actors: null` must not read as "no bypass actors".

    The key is PRESENT and the value is `null`, which is a shape GitHub can
    return and which the absent-key check does not catch. The obvious spelling,
    `ruleset.get("bypass_actors") or []`, turns it into an empty list -> no
    bypass actors -> the rule enforces -> **REACHABLE**: a false green in the one
    direction this module forbids, and the module's own docstring says so.

    Measured on this PR before the fix: `ruleset_exempts(..., "admin")` returned
    `EXCLUDED` and `assess` returned `REACHABLE`. Reported by review 2026-12-22.
    """
    nulled = {
        "name": "Protect Main",
        "enforcement": "active",
        "rules": [{"type": "copilot_code_review"}],
        "bypass_actors": None,
    }
    assert ruleset_exempts(nulled, "admin") == UNKNOWN, (
        "a null bypass_actors is a payload we did not understand, not an absence"
    )
    verdict, _ = assess([nulled], "admin")
    assert verdict == UNVERIFIED, (
        f"null bypass_actors must be UNVERIFIED, got {verdict} -- REACHABLE here "
        "is a false green"
    )


def test_a_non_list_bypass_actors_value_is_unknown():
    """Any non-list shape is 'could not tell', never 'safe'.

    Asserted over types no clause enumerates so the guard cannot be narrowed
    back into a check for `None` alone.
    """
    for shape in ("OrganizationAdmin", 5, {"actor_type": "OrganizationAdmin"}):
        odd = {
            "name": "Protect Main",
            "enforcement": "active",
            "rules": [{"type": "copilot_code_review"}],
            "bypass_actors": shape,
        }
        assert ruleset_exempts(odd, "admin") == UNKNOWN, repr(shape)


def test_an_empty_bypass_actors_list_enforces_the_rule():
    """The distinction the test above rests on: absent key != empty list."""
    clean = _ruleset("Protect Main", ["copilot_code_review"], [])
    assert ruleset_exempts(clean, "admin") == EXCLUDED
    verdict, _ = assess([clean], "admin")
    assert verdict == REACHABLE, f"expected REACHABLE, got {verdict}"


def test_one_enforcing_ruleset_makes_the_review_reachable():
    """Rulesets are additive: a bypass exempts the actor from that ruleset only."""
    enforcing = _ruleset("Second Gate", ["copilot_code_review"], [])
    verdict, _ = assess([BRANCH_PROTECTION, enforcing], "admin")
    assert verdict == REACHABLE, (
        f"a ruleset that still enforces the rule must make it reachable, got {verdict}"
    )


def test_unreachable_requires_every_candidate_to_exempt_the_author():
    """Both of the hub's candidates exempt admins -- that is why it is UNREACHABLE."""
    assert ruleset_exempts(BRANCH_PROTECTION, "admin") == COVERS
    assert ruleset_exempts(PROTECT_MAIN, "admin") == COVERS
    verdict, _ = assess([BRANCH_PROTECTION, PROTECT_MAIN], "admin")
    assert verdict == UNREACHABLE, f"expected UNREACHABLE, got {verdict}"


def test_an_exempting_ruleset_beside_an_unplaceable_one_is_unverified():
    """COVERS + UNKNOWN cannot settle to UNREACHABLE: the unknown one may enforce.

    This is the only shape that distinguishes `all(COVERS)` from `any(COVERS)`.
    With any EXCLUDED ruleset present the function returns REACHABLE before the
    question arises, so a COVERS/EXCLUDED mix does not exercise it -- a mutation
    run found this gap, which is why the case is written out rather than assumed.
    Scoring it UNREACHABLE would report a terminal verdict on a configuration
    that was never measured.
    """
    unplaceable = _ruleset(
        "Custom Gate",
        ["copilot_code_review"],
        [{"actor_type": "Team", "actor_id": 42, "bypass_mode": "always"}],
    )
    assert ruleset_exempts(unplaceable, "admin") == UNKNOWN
    verdict, _ = assess([BRANCH_PROTECTION, unplaceable], "admin")
    assert verdict == UNVERIFIED, (
        f"COVERS beside UNKNOWN must be UNVERIFIED, not UNREACHABLE, got {verdict}"
    )


def test_an_unrecognised_bypass_mode_is_not_evidence_of_safety():
    """A mode nobody anticipated reports UNKNOWN, never EXCLUDED."""
    assert bypass_coverage("OrganizationAdmin", None, "someday", "admin") == UNKNOWN
    odd = _ruleset(
        "Protect Main",
        ["copilot_code_review"],
        [{"actor_type": "OrganizationAdmin", "actor_id": None, "bypass_mode": "someday"}],
    )
    verdict, _ = assess([odd], "admin")
    assert verdict == UNVERIFIED, f"expected UNVERIFIED, got {verdict}"


def test_pull_request_bypass_mode_exempts_as_surely_as_always():
    """`pull_request` mode exempts the actor's PRs, which is the whole population."""
    assert bypass_coverage("OrganizationAdmin", None, "pull_request", "admin") == COVERS


def test_an_integration_bypass_does_not_cover_a_human_author():
    """An app cannot author these PRs, so its bypass says nothing about the author."""
    assert bypass_coverage("Integration", 15368, "always", "admin") == EXCLUDED
    assert bypass_coverage("DeployKey", None, "always", "admin") == EXCLUDED


def test_repository_role_five_is_an_admin_bypass():
    """726 documents actor id 5 as the built-in admin role; string or int."""
    assert bypass_coverage("RepositoryRole", 5, "always", "admin") == COVERS
    assert bypass_coverage("RepositoryRole", "5", "always", "admin") == COVERS
    assert bypass_coverage("RepositoryRole", 5, "always", "read") == EXCLUDED


def test_a_permission_below_admin_is_definitely_not_an_org_owner():
    """The sound half of the inference: an org owner always holds repo admin."""
    for permission in ("none", "read", "triage", "write", "maintain"):
        assert bypass_coverage("OrganizationAdmin", None, "always", permission) == EXCLUDED, (
            permission
        )


def test_an_unreadable_author_permission_reports_unknown():
    """A permission read that failed must not resolve to "not an admin"."""
    assert bypass_coverage("OrganizationAdmin", None, "always", None) == UNKNOWN
    verdict, _ = assess([BRANCH_PROTECTION, PROTECT_MAIN], None)
    assert verdict == UNVERIFIED, f"expected UNVERIFIED, got {verdict}"


def test_an_unknown_actor_type_reports_unknown():
    """A Team or a custom role cannot be placed, so it is not scored as safe."""
    assert bypass_coverage("Team", 42, "always", "admin") == UNKNOWN
    assert bypass_coverage("RepositoryRole", 2, "always", "admin") == UNKNOWN


def test_a_non_dict_bypass_actor_is_unknown_not_skipped():
    """A malformed entry is a payload we did not understand, not an absence."""
    malformed = {
        "name": "Protect Main",
        "enforcement": "active",
        "rules": [{"type": "copilot_code_review"}],
        "bypass_actors": ["OrganizationAdmin"],
    }
    assert ruleset_exempts(malformed, "admin") == UNKNOWN


def test_the_ruleset_list_endpoint_shape_yields_no_candidates():
    """`/rulesets` carries no `rules` key; feeding it in must not read as clean.

    This is the likeliest caller mistake -- the list endpoint is the obvious
    thing to fetch, and it returns id/name/target/enforcement only.
    """
    listing_shape = [
        {"id": 16767884, "name": "FFC Branch Protection - Default Branch",
         "target": "branch", "enforcement": "active"},
        {"id": 9977936, "name": "Protect Main",
         "target": "branch", "enforcement": "active"},
    ]
    assert not any(is_candidate(rs) for rs in listing_shape)
    verdict, _ = assess(listing_shape, "admin")
    assert verdict == UNVERIFIED, (
        f"the list-endpoint shape must be UNVERIFIED, got {verdict}"
    )


# ---------------------------------------------------------------------------
# `main()`'s exit contract: a read that never happened must not render as a
# verdict. Exit 1 is this module's word for UNREACHABLE -- "NOT_ARMED is
# terminal, the remedy is a ruleset change, escalate to @clarkemoyer" -- and
# Python exits 1 for an uncaught exception, so every way `evaluate_pr` can fail
# to complete has to land on 2 instead. Found by review on this PR.


@contextlib.contextmanager
def _seam(fake_get):
    """Replace the module's network reader and neutralise its base URL.

    Two things, deliberately. `_get` is what `main` must resolve at call time;
    pointing `API` at a closed local port is a second line of defence, so that
    if the seam ever regresses to the def-time default this test still cannot
    reach the network. A test that silently makes live API calls is exactly the
    defect being fixed here -- asserting it is not enough, it has to be
    impossible.
    """
    saved_get, saved_api = _mod._get, _mod.API
    saved_token = os.environ.get("GH_TOKEN")
    _mod._get, _mod.API = fake_get, "http://127.0.0.1:1"
    os.environ["GH_TOKEN"] = "dummy-token-for-an-offline-test"
    try:
        yield
    finally:
        _mod._get, _mod.API = saved_get, saved_api
        if saved_token is None:
            os.environ.pop("GH_TOKEN", None)
        else:
            os.environ["GH_TOKEN"] = saved_token


def _raiser(exc):
    calls = []

    def fake_get(path, token):
        calls.append(path)
        raise exc

    return fake_get, calls


def _exit_code(argv):
    """Call `main` and report an escaping exception as a value, not a crash.

    This matters for how the failure *reads*, which is the whole point of the
    contract under test. With the fix reverted, `main` lets the exception
    propagate -- and this harness catches only `AssertionError`, so the module
    dies partway through its roster and prints **no `FAIL` line at all**. A
    reader grepping `FAIL` scores that as a passing module (ledger L194); only
    `run_all.py`'s roster guard catches it. Converting the escape into a
    sentinel turns the same defect into a named, legible failure here.
    """
    try:
        return _mod.main(argv)
    except BaseException as exc:  # noqa: BLE001 -- the escape IS the finding
        return f"ESCAPED {type(exc).__name__}: {exc}"


def _exit_code_and_stderr(argv):
    """`_exit_code`, plus what `main` wrote to stderr.

    The exit code alone cannot tell a specific clause from the backstop: both
    answer 2, so deleting the transport or malformed-body clause leaves every
    exit-code assertion green. A mutation run measured exactly that -- those two
    deletions were the only ones of seven not caught. CLAUDE.md already states
    the rule ("a test that asserts a failure exit code must also assert
    something about stdout/stderr, or it cannot distinguish the system under
    test from its harness"); here the indistinguishable thing is the backstop
    rather than a harness, which is the same shape one layer in.

    The message is not cosmetic. `2` tells a caller only "could not evaluate",
    and the operator reading it has to decide whether to retry (a reset), fix a
    feed (a truncated body) or look at something new (an unenumerated type).
    That distinction lives solely in this text.
    """
    buf = io.StringIO()
    with contextlib.redirect_stderr(buf):
        rc = _exit_code(argv)
    return rc, buf.getvalue()


def test_main_resolves_the_network_seam_at_call_time_so_a_test_can_replace_it():
    """`main` must pass `get=_get`, not leave `evaluate_pr`'s def-time default.

    A default argument is bound when the `def` executes, so replacing the
    module attribute cannot reach it. The assertion that discriminates is that
    the substitute was *called* -- not the exit code, which is 2 either way
    (unfixed, a real request to a dummy token answers 401 and that is also 2).
    Without the fix this records zero calls while quietly reading live
    rulesets, which is how the defect was found: twice, by probes that looked
    hermetic.
    """
    fake_get, calls = _raiser(urllib.error.URLError("connection reset"))
    with _seam(fake_get):
        rc = _exit_code(["--pr", "1874"])
    assert calls, (
        "main() never called the substituted reader -- the network seam is "
        "still bound at def time, so a test cannot replace it and this module "
        "makes live API calls while appearing offline"
    )
    assert rc == 2, f"expected exit 2 from a failed read, got {rc}"


def test_a_transport_failure_is_exit_2_not_the_unreachable_verdict():
    """A reset/timeout/DNS failure must not exit 1 (= UNREACHABLE).

    `1` says *NOT_ARMED is terminal, change the ruleset*; `2` says *could not
    evaluate*. A caller branching on the status -- which the docstring invites
    by assigning the codes meanings -- would turn a connection reset into an
    org-level configuration escalation.
    """
    for exc in (
        urllib.error.URLError("connection reset"),
        TimeoutError("timed out"),
        ConnectionResetError("reset by peer"),
    ):
        fake_get, _ = _raiser(exc)
        with _seam(fake_get):
            rc, err = _exit_code_and_stderr(["--pr", "1874"])
        assert rc == 2, (
            f"{type(exc).__name__} must exit 2 (could not evaluate), got {rc}"
            + (" -- 1 is UNREACHABLE, a verdict" if rc == 1 else "")
        )
        # The exit code is 2 from the backstop too, so it cannot show that THIS
        # clause ran. Deleting the clause is caught only here.
        assert "transport failure" in err, (
            f"{type(exc).__name__} exited 2 but was not reported as a transport "
            f"failure -- the backstop caught it, so the clause is gone: {err!r}"
        )


def test_an_unreadable_response_body_is_exit_2():
    """A truncated or non-UTF-8 body raises out of `_get` as a `ValueError`.

    `UnicodeDecodeError` and `json.JSONDecodeError` both subclass `ValueError`
    and neither is an `OSError`, so the transport clause does not reach them.
    """
    for exc in (
        json.JSONDecodeError("Expecting value", "", 0),
        UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte"),
    ):
        fake_get, _ = _raiser(exc)
        with _seam(fake_get):
            rc, err = _exit_code_and_stderr(["--pr", "1874"])
        assert rc == 2, f"{type(exc).__name__} must exit 2, got {rc}"
        assert "unreadable response body" in err, (
            f"{type(exc).__name__} exited 2 but was not reported as an "
            f"unreadable body -- the backstop caught it, clause gone: {err!r}"
        )


def test_an_unexpected_exception_type_is_exit_2_not_a_verdict():
    """The backstop, asserted over a type no clause enumerates.

    The specific clauses were each added for a separate review finding, which
    is the shape of whack-a-mole: every new exception type `_get` can raise is
    another silent exit 1, and exit 1 is a verdict. This asserts the structural
    property -- anything that stops `evaluate_pr` completing is 2 -- so that a
    future reader is not tempted to tighten the backstop into a list.
    """

    class SomethingNobodyEnumerated(Exception):
        pass

    fake_get, _ = _raiser(SomethingNobodyEnumerated("new failure mode"))
    with _seam(fake_get):
        rc, err = _exit_code_and_stderr(["--pr", "1874"])
    assert rc == 2, (
        "an exception type no clause names must still exit 2 (could not "
        f"evaluate), got {rc} -- 1 would render a failed read as UNREACHABLE"
    )
    # Names the type, so an operator can see what the new failure mode was
    # rather than only that the evaluation did not finish.
    assert "SomethingNobodyEnumerated" in err, (
        f"the backstop must name the exception type it caught: {err!r}"
    )


def _paged_get(pages):
    """A reader that serves `pages` in order to the ruleset listing."""
    seen = []

    def fake_get(path, token):
        seen.append(path)
        if "/rulesets?" in path:
            idx = len(seen) - 1
            return pages[idx] if idx < len(pages) else []
        raise AssertionError(f"unexpected read: {path}")

    return fake_get, seen


def test_the_ruleset_listing_walks_until_a_short_page():
    """A full page means "maybe more"; only a short page proves the end.

    Same contract as `scripts/gh_paginate.py`. A single `?per_page=100` read
    feeds the negative conclusions this module draws, so a silently truncated
    listing is the false-absence shape AGENTS.md mandates pagination for.
    """
    full = [{"id": i} for i in range(100)]
    fake_get, seen = _paged_get([full, [{"id": 999}]])
    out = _mod._list_rulesets("o", "r", "t", fake_get)
    assert len(out) == 101, f"expected both pages, got {len(out)}"
    assert len(seen) == 2, f"expected 2 listing reads, got {len(seen)}: {seen}"
    assert "page=2" in seen[1], seen[1]


def test_a_single_short_page_is_one_request():
    """The common case must not pay for a second call."""
    fake_get, seen = _paged_get([[{"id": 1}, {"id": 2}]])
    assert len(_mod._list_rulesets("o", "r", "t", fake_get)) == 2
    assert len(seen) == 1, f"expected 1 read, got {len(seen)}"


def test_a_listing_that_never_ends_is_refused_not_truncated():
    """No short page, no return value -- the prefix is discarded.

    Handing back what was read would be the defect: a prefix that looks like a
    whole set is precisely what makes a truncated read dangerous.
    """
    always_full = [[{"id": i} for i in range(100)]] * 12
    fake_get, _ = _paged_get(always_full)
    try:
        _mod._list_rulesets("o", "r", "t", fake_get)
    except _mod.RulesetListingTruncated as exc:
        assert "discarded" in str(exc), str(exc)
    else:
        raise AssertionError(
            "a listing that never returned a short page must raise, not return "
            "a prefix"
        )


def test_a_truncated_listing_reports_unverified_not_a_verdict():
    """The refusal has to reach the verdict as UNVERIFIED, not as a crash.

    `evaluate_pr` catches it beside `HTTPError`, because a listing that could
    not be shown complete is a read that did not complete -- not a smaller set
    of rulesets.
    """
    calls = []

    def fake_get(path, token):
        calls.append(path)
        if path.endswith("/pulls/2084"):
            return {"user": {"login": "clarkemoyer"}}
        if "/collaborators/" in path:
            return {"permission": "admin"}
        if "/rulesets?" in path:
            return [{"id": i} for i in range(100)]  # never short
        raise AssertionError(f"unexpected read: {path}")

    result = _mod.evaluate_pr(2084, "t", owner="o", repo="r", get=fake_get)
    assert result["verdict"] == UNVERIFIED, (
        f"a truncated ruleset listing must be UNVERIFIED, got {result['verdict']}"
    )
    assert any("could not be read" in f for f in result["findings"]), result["findings"]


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
            print(f"  FAIL {t.__name__}: {str(e)[:500]}")
    sys.exit(1 if failures else 0)
