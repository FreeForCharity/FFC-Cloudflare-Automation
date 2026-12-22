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

import importlib.util
import pathlib
import sys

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
