#!/usr/bin/env python3
"""Is merge condition 2 *reachable* for this PR's author, or is NOT_ARMED terminal? (#1971)

`scripts/copilot_review_condition2.py` answers "has Copilot reviewed this head?"
and reports `NOT_ARMED` when no `copilot-pull-request-reviewer` check run exists.
That verdict is correct and it is **two different situations wearing one word**:

  * *not armed yet* -- the reviewer will get to it; AGENTS.md says allow ~10
    minutes, and a re-request is the documented remedy.
  * *not armed, ever* -- the PR's author is exempt from the ruleset rule that
    requests the review, so no amount of waiting or re-requesting will produce
    one. The remedy is a ruleset change, which only @clarkemoyer can make.

Those call for opposite actions, and the repo has spent real time taking the
first branch while in the second. Measured 2026-12-22: six open `agentic-os`
PRs, 11-18 days old, every one `NOT_ARMED`, with #1971 recording that the
documented re-request remedy answers `201 Created` and does nothing. Read as
"not armed yet", that is an outage with a remedy that mysteriously fails. Read
as "not armed, ever", it is a one-line configuration fact.

⚠️ **"ever" is about the present configuration, not about all of history, and the
distinction changes the remedy.** The exemption can be proven to exist from here
and cannot be dated: both rulesets report `updated_at = 2026-12-06`, and
`rulesets/{id}/history` is `403` for a sandbox token. Against that, **#1825 --
authored by the same `clarkemoyer` login that is exempt today -- carries a real
Copilot review at 2026-11-30T08:33:32Z**, so the exemption is not something that
has always been true. A standing configuration fact invites "amend the
condition"; a change dated after the last successful review invites "find out
what changed on 12-06 and whether it was meant". Both remedies are
@clarkemoyer's and they are not the same remedy. The verdict below is unaffected
-- `UNREACHABLE` is a claim about now, which is what a run needs. Narrowed by
review on this PR 2026-12-22.

Why a bypass actor is the thing to look at
------------------------------------------
AGENTS.md already states the mechanism, in the clause that defines condition 2:

    A ruleset that carries `copilot_code_review` (or another gate rule) only
    enforces it for actors not covered by a bypass actor; bypass actors are
    part of the gate definition, not a detail of it (workflow 726 audits them).

So a `copilot_code_review` rule plus an always-bypass covering the author is a
rule that cannot fire. Workflow 726 reports such a bypass as drift org-wide --
it has done since #2062 landed -- but 726 answers "is this repo configured as we
intended?", which is a different question from "should this run keep waiting on
Copilot for *this* PR?". Nothing connected the two, so every landing sweep
re-derived it or, more often, did not.

What this script does NOT claim
-------------------------------
It reads configuration, not behaviour. A `REACHABLE` verdict means "no bypass
exempts this author", never "Copilot is healthy" -- the reviewer can still be
down, rate-limited or slow, and condition 2 remains the thing to read for that.
The useful direction is the other one: `UNREACHABLE` means a wait cannot
succeed, which is the conclusion that saves a run.

Role coverage is inferred conservatively, and the inference is sound in the
direction that matters. An organization owner necessarily holds `admin` on an
organization repository, so an author whose repository permission is *below*
`admin` cannot be an `OrganizationAdmin` and is definitely **not** covered by
that bypass. The converse is weaker -- `admin` on the repo does not prove org
ownership -- so a covered verdict is reported with the permission it rests on,
and anything the mapping cannot place reports `UNVERIFIED` rather than
`REACHABLE`. "Could not tell" must never render as "safe", the same rule
`classify-merge-lane.py` and `check-environment-protection.py` already follow.

Pure functions, no network, no `gh`, no `subprocess`, so the tests run offline
and on hosts where the bash-invoking modules in `tests/workflow-logic/` are red
for platform reasons (#1119). `main()` is the only thing that touches the
network.

Usage
-----
    python3 scripts/check-copilot-review-reachability.py --pr 1874
    python3 scripts/check-copilot-review-reachability.py --pr 1874 --json

Exit codes: 0 reachable, 1 unreachable, 2 could not evaluate. Both 1 and 2 mean
"do not read `NOT_ARMED` as transient and do not spend the re-request cap here".
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

API = "https://api.github.com"
OWNER = "FreeForCharity"
REPO = "FFC-Cloudflare-Automation"

#: The ruleset rule that asks Copilot for a review.
COPILOT_RULE = "copilot_code_review"

#: Only an ``active`` ruleset enforces anything. ``evaluate`` and ``disabled``
#: rulesets are reported by 726 but they do not request a review, so a repo
#: whose only copilot ruleset is inactive is NOT "reachable" -- it is a repo
#: where nothing requests the review at all.
ACTIVE = "active"

#: Bypass modes that exempt the actor's pull requests from the rule. Anything
#: outside this set is unrecognised, and an unrecognised mode is not evidence of
#: safety -- it reports UNKNOWN.
EXEMPTING_BYPASS_MODES = frozenset({"always", "pull_request"})

#: Actor types that cannot be the author of a pull request, so their bypass
#: says nothing about whether the author is exempt.
NON_AUTHOR_ACTOR_TYPES = frozenset({"Integration", "DeployKey"})

#: Actor types that resolve to "an administrator of this repository".
ADMIN_ACTOR_TYPES = frozenset({"OrganizationAdmin"})

#: ``RepositoryRole`` actor id for the built-in admin role, as 726 documents it.
ADMIN_REPOSITORY_ROLE_ID = "5"

#: The permission strings GitHub's collaborator-permission endpoint returns.
KNOWN_PERMISSIONS = frozenset({"none", "read", "triage", "write", "maintain", "admin"})
ADMIN_PERMISSION = "admin"

# Per-bypass-actor coverage.
COVERS = "COVERS"      # this bypass exempts the author
EXCLUDED = "EXCLUDED"  # this bypass definitely does not exempt the author
UNKNOWN = "UNKNOWN"    # could not place it -- never read as EXCLUDED

# Overall verdicts.
REACHABLE = "REACHABLE"
UNREACHABLE = "UNREACHABLE"
UNVERIFIED = "UNVERIFIED"


def rule_types(ruleset):
    """The rule type strings on a ruleset *detail* payload.

    The list endpoint (`/rulesets`) carries no `rules` key at all, so a caller
    that feeds it in gets an empty list and no candidate rulesets -- which
    surfaces as UNVERIFIED, not as a clean bill of health.
    """
    return [r.get("type") for r in (ruleset.get("rules") or []) if isinstance(r, dict)]


def is_candidate(ruleset):
    """An active ruleset that carries the Copilot review rule."""
    return ruleset.get("enforcement") == ACTIVE and COPILOT_RULE in rule_types(ruleset)


def bypass_coverage(actor_type, actor_id, bypass_mode, author_permission):
    """Does one bypass actor exempt an author holding ``author_permission``?

    Returns COVERS, EXCLUDED or UNKNOWN. Fails to UNKNOWN on anything it cannot
    place, so a bypass shape nobody anticipated can never be scored as safe.
    """
    if bypass_mode not in EXEMPTING_BYPASS_MODES:
        return UNKNOWN
    if actor_type in NON_AUTHOR_ACTOR_TYPES:
        return EXCLUDED

    is_admin_actor = actor_type in ADMIN_ACTOR_TYPES or (
        actor_type == "RepositoryRole" and str(actor_id) == ADMIN_REPOSITORY_ROLE_ID
    )
    if not is_admin_actor:
        return UNKNOWN

    if author_permission == ADMIN_PERMISSION:
        return COVERS
    if author_permission in KNOWN_PERMISSIONS:
        # An organization owner necessarily holds `admin` on an organization
        # repository, so anything below `admin` cannot be covered by an
        # admin-shaped bypass.
        return EXCLUDED
    return UNKNOWN


def ruleset_exempts(ruleset, author_permission):
    """Does ``ruleset`` exempt this author from its Copilot review rule?"""
    actors = ruleset.get("bypass_actors")
    if not isinstance(actors, list):
        # Absent, `null`, or a shape nobody anticipated -- all UNKNOWN.
        #
        # `null` is the dangerous one and it is what the obvious spelling gets
        # wrong. `ruleset.get("bypass_actors") or []` turns `null` into an empty
        # list, an empty list means "no bypass actors", no bypass actors means
        # the rule enforces, and the verdict comes out REACHABLE -- a false green
        # in the one direction this module exists to forbid. An absent key was
        # already UNKNOWN; a `null` value reached the opposite answer, and the
        # two are the same statement from the API's point of view. Checking the
        # TYPE rather than the key covers absent, `null` and non-list in one
        # test. Reported by review on this PR 2026-12-22.
        return UNKNOWN
    saw_unknown = False
    for actor in actors:
        if not isinstance(actor, dict):
            saw_unknown = True
            continue
        coverage = bypass_coverage(
            actor.get("actor_type"),
            actor.get("actor_id"),
            actor.get("bypass_mode"),
            author_permission,
        )
        if coverage == COVERS:
            return COVERS
        if coverage == UNKNOWN:
            saw_unknown = True
    return UNKNOWN if saw_unknown else EXCLUDED


def assess(rulesets, author_permission):
    """Decide whether a Copilot review can be requested for this author.

    ``rulesets`` is a list of ruleset *detail* payloads, or ``None`` when they
    could not be read. Returns ``(verdict, findings)``.

    Rulesets are additive: a bypass in one ruleset exempts the actor from that
    ruleset's rules only. So a single ruleset that still enforces the rule for
    this author is enough to make the review reachable, and UNREACHABLE requires
    *every* candidate ruleset to exempt them.
    """
    if rulesets is None:
        return UNVERIFIED, [
            "rulesets could not be read -- the reachability of condition 2 "
            "cannot be reported from configuration that was not measured"
        ]

    candidates = [rs for rs in rulesets if is_candidate(rs)]
    if not candidates:
        return UNVERIFIED, [
            f"no ACTIVE ruleset carries {COPILOT_RULE}; automatic review is not "
            "governed by a ruleset here, so its absence proves nothing either way"
        ]

    findings, per_ruleset = [], []
    for ruleset in candidates:
        verdict = ruleset_exempts(ruleset, author_permission)
        per_ruleset.append(verdict)
        name = ruleset.get("name", "?")
        if verdict == COVERS:
            actors = "; ".join(
                f"{a.get('actor_type')}/{a.get('actor_id')}/{a.get('bypass_mode')}"
                for a in (ruleset.get("bypass_actors") or [])
                if isinstance(a, dict)
            )
            findings.append(
                f"{name}: exempts this author from {COPILOT_RULE} "
                f"(bypass: {actors or 'none'})"
            )
        elif verdict == UNKNOWN:
            findings.append(
                f"{name}: carries {COPILOT_RULE} but its bypass actors could not "
                "be placed against this author -- reported as unverified, not safe"
            )
        else:
            findings.append(f"{name}: enforces {COPILOT_RULE} for this author")

    if any(v == EXCLUDED for v in per_ruleset):
        return REACHABLE, findings
    if all(v == COVERS for v in per_ruleset):
        return UNREACHABLE, findings
    return UNVERIFIED, findings


def _get(path, token):
    req = urllib.request.Request(f"{API}{path}")
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    with urllib.request.urlopen(req, timeout=60) as fh:
        return json.loads(fh.read().decode("utf-8"))


#: Page size for the ruleset listing. The walk below terminates only on a page
#: SHORTER than this, which is the only evidence the server offers that nothing
#: follows it -- the same contract as `scripts/gh_paginate.py`.
_RULESETS_PER_PAGE = 100

#: Refuse rather than walk forever if the server keeps returning full pages.
_RULESETS_MAX_PAGES = 10


class RulesetListingTruncated(RuntimeError):
    """The ruleset listing could not be shown to be complete."""


def _list_rulesets(owner, repo, token, get):
    """Every ruleset on the repo, or raise rather than return a prefix.

    A single `?per_page=100` read feeds a NEGATIVE conclusion here -- "no active
    ruleset carries `copilot_code_review`", and "no bypass exempts this author"
    -- so a silently truncated listing is exactly the false-absence shape
    `AGENTS.md` mandates `--paginate` for. The failure direction is worth being
    precise about: a missed ruleset can only ADD a candidate, so truncation
    yields a false UNREACHABLE (cautious) rather than a false REACHABLE. That is
    the safer error and still a wrong answer, and on a repo that grows rulesets
    it stops being theoretical.

    Termination requires a short final page. No short page, no return value --
    the partial list is discarded rather than handed back, because a prefix that
    looks like a whole is the defect, not the remedy. Reported as a nit by two
    separate reviews on this PR (2026-12-22, 2026-12-23).
    """
    out, page = [], 1
    while page <= _RULESETS_MAX_PAGES:
        batch = get(
            f"/repos/{owner}/{repo}/rulesets"
            f"?per_page={_RULESETS_PER_PAGE}&page={page}",
            token,
        )
        if not isinstance(batch, list):
            raise RulesetListingTruncated(
                f"ruleset listing page {page} was not a list"
            )
        out.extend(batch)
        if len(batch) < _RULESETS_PER_PAGE:
            return out
        page += 1
    raise RulesetListingTruncated(
        f"ruleset listing never returned a short page in {_RULESETS_MAX_PAGES} "
        f"pages; {len(out)} rulesets read and discarded"
    )


def evaluate_pr(number, token, owner=OWNER, repo=REPO, get=_get):
    """Read the PR's author, their permission and the repo's rulesets."""
    pr = get(f"/repos/{owner}/{repo}/pulls/{number}", token)
    author = (pr.get("user") or {}).get("login")

    permission = None
    if author:
        try:
            permission = get(
                f"/repos/{owner}/{repo}/collaborators/{author}/permission", token
            ).get("permission")
        except urllib.error.HTTPError:
            permission = None

    rulesets = None
    try:
        listing = _list_rulesets(owner, repo, token, get)
        details = []
        for entry in listing:
            rid = entry.get("id")
            if rid is None:
                continue
            details.append(get(f"/repos/{owner}/{repo}/rulesets/{rid}", token))
        rulesets = details
    except (urllib.error.HTTPError, RulesetListingTruncated):
        # `None` here means "could not read the rulesets", which `assess` turns
        # into UNVERIFIED. A truncated listing belongs in exactly that bucket:
        # it is a read that did not complete, not a shorter set of rulesets.
        rulesets = None

    verdict, findings = assess(rulesets, permission)
    return {
        "pr": number,
        "author": author,
        "author_permission": permission,
        "verdict": verdict,
        "findings": findings,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--pr", type=int, required=True, help="pull request number")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--owner", default=OWNER)
    ap.add_argument("--repo", default=REPO)
    args = ap.parse_args(argv)

    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        print("GH_TOKEN (or GITHUB_TOKEN) must be set", file=sys.stderr)
        return 2

    try:
        # `get=_get` is passed explicitly rather than left to `evaluate_pr`'s
        # default, which is bound at def time and therefore not substitutable.
        # Resolving it here, in `main`'s body, keeps the network the only thing
        # a test has to replace -- and a test that cannot replace it is a test
        # that silently makes live API calls. Found that way twice on this PR:
        # a probe that set the module attribute and called `main` read live
        # rulesets while looking hermetic.
        result = evaluate_pr(
            args.pr, token, owner=args.owner, repo=args.repo, get=_get
        )
    except urllib.error.HTTPError as e:
        print(f"HTTP {e.code} reading PR #{args.pr}: {e.reason}", file=sys.stderr)
        return 2
    # `HTTPError` subclasses `URLError`, so it must be caught FIRST (above) or a
    # server response would be reported as a transport failure. The order here
    # is load-bearing, not stylistic.
    #
    # Without this clause a timeout, DNS failure or connection reset left the
    # exception uncaught, and Python exits **1** for an uncaught exception --
    # which this module defines as `UNREACHABLE`: "NOT_ARMED is terminal, the
    # remedy is a ruleset change, escalate to @clarkemoyer". So a read that
    # never happened rendered as an org-level configuration finding. `2` and
    # `1` are not interchangeable here, and this module exists to keep "could
    # not tell" from rendering as an answer -- in either direction.
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        print(
            f"transport failure reading PR #{args.pr} ({type(e).__name__}: {e})",
            file=sys.stderr,
        )
        return 2
    # A malformed body -- not valid UTF-8, or truncated JSON -- raises
    # `UnicodeDecodeError` / `json.JSONDecodeError` out of `_get`. Both subclass
    # `ValueError`, and neither is an `OSError`, so the clause above does not
    # reach them.
    except ValueError as e:
        print(
            f"unreadable response body for PR #{args.pr} ({type(e).__name__}: {e})",
            file=sys.stderr,
        )
        return 2
    # Backstop, and the clause that actually makes the contract hold.
    #
    # Enumerating exception types is whack-a-mole: every new type `_get` can
    # raise is another silent exit 1, and exit 1 is this module's word for a
    # verdict. A verdict must be reachable ONLY from an evaluation that
    # completed, and a list of types cannot guarantee that -- inverting the
    # default can. The specific clauses above stay because they produce better
    # messages, not because they are load-bearing. A test asserts this property
    # over an arbitrary exception type so a future reader is not tempted to
    # "tighten" it back into a list. Same rule as `review_threads_rest.py`.
    except Exception as e:  # noqa: BLE001 -- see above: 2 is the safe default
        print(
            f"could not evaluate PR #{args.pr} ({type(e).__name__}: {e})",
            file=sys.stderr,
        )
        return 2

    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(f"PR #{result['pr']}  author {result['author']} "
              f"(repo permission: {result['author_permission']})")
        for line in result["findings"]:
            print(f"  - {line}")
        print(f"  condition 2 reachability: {result['verdict']}")
        if result["verdict"] == UNREACHABLE:
            print("  => NOT_ARMED is TERMINAL here. Waiting and re-requesting "
                  "cannot produce a review; the remedy is a ruleset change "
                  "(@clarkemoyer). Do not spend the re-request cap on this PR.")
    return {REACHABLE: 0, UNREACHABLE: 1}.get(result["verdict"], 2)


if __name__ == "__main__":
    sys.exit(main())
