"""A `201 Created` from `requested_reviewers` is not an arming (#1971).

`AGENTS.md` § **Who merges** recorded, measured on #1589, that
`POST pulls/<n>/requested_reviewers` naming `copilot-pull-request-reviewer[bot]`
re-arms the reviewer. On 2026-12-08 (#1971) and again on 2026-12-10 the same
POST returned **`201 Created` with `requested_reviewers: []`** and nothing was
ever armed: no check run on the head, no `review_requested` timeline event,
7.5 minutes and then 10 minutes later.

The route is not broken and the payload does reach GitHub -- two controls on it
in the same session prove the asymmetry this module encodes:

| `reviewers[]`             | status                        |
| ------------------------- | ----------------------------- |
| the PR's own author       | `422` (parsed and enforced)   |
| `zzz-no-such-user-zzz`    | **`201 Created`**, nothing created |

So **a `>= 400` status is evidence** (the request was refused, and it says why)
while **a `2xx` status is not** -- this endpoint answers `201` for a reviewer it
cannot resolve. That is the same self-contradicting-response shape `CLAUDE.md`
records one route over for `PATCH {"draft": false}`: `HTTP 200`, and `"draft":
true` in the body of the same response.

The failure direction is what makes it worth a guard rather than a paragraph: a
run that reads the `201` as success reports the reviewer armed, stops, and the
PR waits. It cost #1971's session a step and it cost the 2026-12-10 run another,
both following `AGENTS.md` exactly.

Every test below fails against an implementation that credits a 2xx, that polls
after a `422`, or that re-requests a head already holding a review.

Pure Python against the module's own helpers -- no `gh`, no network, no
`subprocess`, and the sleep is injected, so this runs offline and on the
Conductor's Windows host too (#1119).
"""

from __future__ import annotations

import importlib.util
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_report import harden_report_streams

_ROOT = pathlib.Path(__file__).resolve().parents[2]
_SCRIPT = _ROOT / "scripts" / "copilot_review_condition2.py"
_spec = importlib.util.spec_from_file_location("_cond2_rerequest", _SCRIPT)
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)

rerequest_outcome = _mod.rerequest_outcome
rerequest_is_safe = _mod.rerequest_is_safe
rerequest_pr = _mod.rerequest_pr
check_run_identity = _mod.check_run_identity
poll_budget = _mod.poll_budget
split_post_result = _mod._split_post_result

ARMED = _mod.ARMED
UNARMED = _mod.UNARMED
PENDING = _mod.PENDING
REJECTED = _mod.REJECTED
SKIPPED = _mod.SKIPPED
WINDOW = _mod.REREQUEST_WINDOW_SECONDS

SATISFIED = _mod.SATISFIED
WAIT = _mod.WAIT
NOT_ARMED = _mod.NOT_ARMED
REFUSED = _mod.REFUSED
NO_REVIEW = _mod.NO_REVIEW

MARKER = _mod.OVERVIEW_MARKER
REVIEW_AUTHOR_LOGIN = _mod.REVIEW_AUTHOR_LOGIN
REQUESTABLE_LOGIN = _mod.REQUESTABLE_REVIEWER_LOGIN
evaluate_pr = _mod.evaluate_pr
HEAD = "4b70b61cc7548041e4d75af8b7a1c08cd65def07"


# ---------------------------------------------------------------------------
# The asymmetry: a 2xx is not evidence, a >= 400 is
# ---------------------------------------------------------------------------


def test_a_2xx_with_no_check_run_after_the_window_is_unarmed():
    """The #1971 observation, stated as the module's contract."""
    for status in (200, 201, 202, 204):
        outcome, _ = rerequest_outcome(status, False, True)
        assert outcome == UNARMED, (
            f"HTTP {status} with no check run after the window must be UNARMED, "
            f"got {outcome} -- this endpoint answers 2xx for an unresolvable reviewer"
        )


def test_a_2xx_with_a_check_run_is_armed():
    """The check run is the only thing that can say the reviewer took it."""
    outcome, reason = rerequest_outcome(201, True, False)
    assert outcome == ARMED, outcome
    assert "check run" in reason


def test_inside_the_window_a_missing_check_run_is_pending_not_unarmed():
    """On #1589 the check run appeared 4m43s after the POST, so a missing one
    at t+45s is 'not yet', not 'never'. Calling it UNARMED early would report a
    working re-request as a no-op."""
    outcome, _ = rerequest_outcome(201, False, False)
    assert outcome == PENDING, outcome


def test_a_4xx_or_5xx_is_evidence_of_rejection():
    """The one case the status code answers on its own. The 422 on the author
    control is what proved the route parses and enforces the payload."""
    for status in (403, 404, 422, 500, 503):
        outcome, reason = rerequest_outcome(status, False, False)
        assert outcome == REJECTED, f"HTTP {status} must be REJECTED, got {outcome}"
        assert str(status) in reason, reason


def test_a_rejection_wins_over_a_check_run_that_is_already_there():
    """A pre-existing check run must not launder a refused POST into an arming:
    the run belongs to an earlier request, not to this one."""
    outcome, _ = rerequest_outcome(422, True, False)
    assert outcome == REJECTED, outcome


def test_a_post_that_could_not_be_sent_is_rejected_not_unarmed():
    """`None` means the request never left (a URLError), which is a different
    fact from 'it was accepted and did nothing' -- and a different remedy."""
    outcome, reason = rerequest_outcome(None, False, True)
    assert outcome == REJECTED, outcome
    assert "could not be sent" in reason


def test_the_unarmed_reason_explains_that_the_status_code_confirmed_nothing():
    """The reason is what a run pastes into a PR comment, so it has to carry the
    finding, not just the verdict."""
    _, reason = rerequest_outcome(201, False, True)
    assert "status code confirmed nothing" in reason, reason
    assert "#1971" in reason, reason
    assert "check run" in reason, reason


def test_the_unarmed_reason_does_not_assert_an_unresolvable_reviewer_as_the_cause():
    """`UNARMED` must not name ONE cause, because it has two and they differ in
    remedy.

    The reason used to read "this endpoint answers 2xx for a reviewer it cannot
    resolve". Measured 2026-12-17 on #1973 with the **resolvable** login
    (`Copilot`, the spelling `requested_reviewers` accepts): `201`, **no
    `review_requested` event at all**, nothing armed after the full window — on
    a PR authored by `clarkemoyer`. On #2059, authored by `mmatchyn2`, the same
    login on the same endpoint in the same repository produced **seven**
    `review_requested -> Copilot` events, each followed by a real review 11-13
    minutes later. Same request, same reviewer, different author: the reviewer
    was resolvable throughout, so "cannot resolve" was the wrong cause and would
    send a reader to fix the login they had already fixed.

    The second cause is a rule that does not apply to this author at all --
    both rulesets carrying `copilot_code_review` are bypassed `always` by
    `OrganizationAdmin`, and every agent here authenticates as an org owner.
    The reason therefore states the observation and names the **diagnostic**,
    not the configuration: a bypass that is narrowed tomorrow must not turn this
    string into a false claim (the stale-enumeration failure of L261).
    """
    _, reason = rerequest_outcome(201, False, True)
    assert "bypass_actors" in reason, reason
    assert "copilot_code_review" in reason, reason
    assert "BOTH" in reason, "the reason must present two causes, not one"
    # ...and must no longer assert the single wrong one.
    assert "answers 2xx for a reviewer it cannot resolve" not in reason, reason


# ---------------------------------------------------------------------------
# Never destroy a usable review
# ---------------------------------------------------------------------------


def test_a_satisfied_head_is_never_rerequested():
    """A re-request can replace a real review with a refusal, so the verdict
    that means 'there is an asset here' refuses the call outright."""
    safe, reason = rerequest_is_safe(SATISFIED)
    assert not safe
    assert "already holds a usable review" in reason


def test_a_head_with_a_review_in_flight_is_never_rerequested():
    safe, reason = rerequest_is_safe(WAIT)
    assert not safe
    assert "in flight" in reason


def test_the_three_empty_verdicts_are_safe_to_rerequest():
    """`NOT_ARMED`, `REFUSED` and `NO_REVIEW` all mean the head holds no usable
    review, so there is nothing a re-request can destroy."""
    for verdict in (NOT_ARMED, REFUSED, NO_REVIEW):
        safe, _ = rerequest_is_safe(verdict)
        assert safe, f"{verdict} must be re-requestable"


# ---------------------------------------------------------------------------
# End to end, with the network and the clock injected
# ---------------------------------------------------------------------------


def _fake_api(check_run_sequence, reviews=()):
    """Build a `get` that serves one PR, and a log of what it was asked.

    `check_run_sequence` is consulted once per check-runs read, the last entry
    repeating -- so a test can say "absent, absent, then present".
    """
    calls = []
    state = {"i": 0}

    def get(path, token):
        calls.append(path)
        if path.endswith(f"/pulls/{1959}"):
            return {"head": {"sha": HEAD}, "base": {"ref": "main"}}
        if "/check-runs" in path:
            i = min(state["i"], len(check_run_sequence) - 1)
            state["i"] += 1
            present = check_run_sequence[i]
            if not present:
                return {"check_runs": []}
            status, conclusion = present
            return {
                "check_runs": [
                    {
                        "name": "copilot-pull-request-reviewer",
                        "status": status,
                        "conclusion": conclusion,
                        "started_at": "2026-12-10T00:30:00Z",
                        "completed_at": "2026-12-10T00:35:00Z",
                    }
                ]
            }
        if "/commits?" in path:
            return []
        if "/reviews?" in path:
            return list(reviews)
        raise AssertionError(f"unexpected path {path}")

    return get, calls


def test_a_201_that_arms_nothing_reports_unarmed_and_waits_the_whole_window():
    """The #1971 episode, end to end: the POST is accepted and the head never
    gets a check run."""
    get, _ = _fake_api([False])
    posts, slept = [], []

    def post(path, token, payload):
        posts.append((path, payload))
        return 201

    result = rerequest_pr(
        1959,
        "tok",
        get=get,
        post=post,
        sleep=slept.append,
        poll_seconds=45,
    )
    assert result["rerequest"] == UNARMED, result["rerequest"]
    assert result["post_status"] == 201
    assert result["waited_seconds"] >= WINDOW, result["waited_seconds"]
    assert len(posts) == 1, "exactly one POST per call -- the #1645 cap counts calls"
    assert posts[0][1] == {"reviewers": [REQUESTABLE_LOGIN]}
    assert slept, "it must actually wait before concluding the re-request did nothing"


def test_it_polls_until_the_check_run_appears_and_then_stops():
    """On #1589 the run appeared at +4m43s, so the loop has to outlast two
    polls and must not keep waiting once it has its answer.

    The first element is consumed by `evaluate_pr`'s own check-runs read for the
    verdict, before any POST is sent; the loop sees the rest.
    """
    get, _ = _fake_api([False, False, False, ("in_progress", None)])
    result = rerequest_pr(
        1959,
        "tok",
        get=get,
        post=lambda *a: 201,
        sleep=lambda s: None,
        poll_seconds=45,
    )
    assert result["rerequest"] == ARMED, result["rerequest"]
    assert result["waited_seconds"] == 90, result["waited_seconds"]


def test_a_head_that_already_holds_a_review_is_skipped_and_no_post_is_sent():
    """The guard has to hold at the call boundary, not only in `rerequest_is_safe`
    -- a SKIPPED verdict with a POST already sent would have destroyed the
    review it was protecting."""
    get, _ = _fake_api(
        [("completed", "success")],
        reviews=[
            {
                "user": {"login": "copilot-pull-request-reviewer[bot]"},
                "commit_id": HEAD,
                "body": f"{MARKER}\n\n### 🟢 Approval recommended",
            }
        ],
    )
    posts = []

    result = rerequest_pr(
        1959,
        "tok",
        get=get,
        post=lambda *a: posts.append(a) or 201,
        sleep=lambda s: None,
    )
    assert result["verdict"] == SATISFIED, result["verdict"]
    assert result["rerequest"] == SKIPPED, result["rerequest"]
    assert posts == [], "a satisfied head must not be re-requested at all"


def test_a_rejected_post_does_not_poll_the_check_runs_at_all():
    """A 422 is answered by the status code, so burning the window and ten reads
    on it is wrong twice -- slow, and it invites reading a stale run as success."""
    get, calls = _fake_api([("completed", "success")])
    result = rerequest_pr(
        1959,
        "tok",
        get=get,
        post=lambda *a: 422,
        sleep=lambda s: None,
    )
    assert result["rerequest"] == REJECTED, result["rerequest"]
    assert result["waited_seconds"] == 0
    # evaluate_pr reads check-runs once for the verdict; the re-request must not
    # add any read of its own after a refusal.
    assert sum(1 for c in calls if "/check-runs" in c) == 1, calls


# ---------------------------------------------------------------------------
# A PRE-EXISTING check run is not an arming either (the same defect, one
# signal over). `rerequest_is_safe` permits three verdicts, and two of them
# carry a check run on the head by definition: REFUSED is a `failure` run and
# NO_REVIEW is a `success` one. Confirming by PRESENCE credits that run on the
# first poll and reports ARMED having proved nothing about the POST -- and
# REFUSED is the case re-requesting exists for, so it is the documented remedy
# that produces the false positive, not misuse.
# ---------------------------------------------------------------------------


def _run(run_id, status, conclusion, started="2026-12-10T00:30:00Z", completed=None):
    return {
        "name": "copilot-pull-request-reviewer",
        "id": run_id,
        "status": status,
        "conclusion": conclusion,
        "started_at": started,
        "completed_at": completed,
    }


def _api_with_runs(number, run_pages, reviews=()):
    """A `get` serving one PR whose check-runs reads walk `run_pages`.

    Each element is the whole list of check runs to return for one read, the
    last repeating. Unlike `_fake_api` this can hold a STALE run CONSTANT
    across the POST, which is the state these tests are about: the first read
    is `evaluate_pr`'s, every later one is a poll.
    """
    calls = []
    state = {"i": 0}

    def get(path, token):
        calls.append(path)
        if path.endswith(f"/pulls/{number}"):
            return {"head": {"sha": HEAD}, "base": {"ref": "main"}}
        if "/check-runs" in path:
            i = min(state["i"], len(run_pages) - 1)
            state["i"] += 1
            return {"check_runs": list(run_pages[i])}
        if "/commits?" in path:
            return []
        if "/reviews?" in path:
            return list(reviews)
        raise AssertionError(f"unexpected path {path}")

    return get, calls


def _rerequest(run_pages, post=lambda *a: 201, reviews=()):
    get, calls = _api_with_runs(1973, run_pages, reviews=reviews)
    slept = []
    result = rerequest_pr(
        1973,
        "tok",
        get=get,
        post=post,
        sleep=slept.append,
        poll_seconds=45,
    )
    return result, slept, calls


def test_a_stale_failure_check_run_is_not_credited_as_an_arming():
    """REFUSED: the head holds a `failure` run from an earlier request. A `201`
    that arms nothing must still come out UNARMED -- confirming by presence
    returns ARMED on the first poll, which is #1971 with the check run
    supplying the false positive instead of the status code."""
    stale = [_run(111, "completed", "failure", completed="2026-12-10T00:35:00Z")]
    result, slept, _ = _rerequest([stale])
    assert result["verdict"] == REFUSED, result["verdict"]
    assert result["rerequest"] == UNARMED, (
        f"a pre-existing failure run was credited as an arming: "
        f"{result['rerequest']} -- {result['rerequest_reason']}"
    )
    assert result["waited_seconds"] >= WINDOW, result["waited_seconds"]
    assert slept, "it must wait out the window rather than credit the stale run"


def test_a_stale_success_check_run_is_not_credited_as_an_arming():
    """NO_REVIEW: a `success` run with no usable review body. Same shape as
    REFUSED -- the run is already there, so presence proves nothing."""
    stale = [_run(222, "completed", "success", completed="2026-12-10T00:35:00Z")]
    result, slept, _ = _rerequest([stale])
    assert result["verdict"] == NO_REVIEW, result["verdict"]
    assert result["rerequest"] == UNARMED, (
        f"a pre-existing success run was credited as an arming: "
        f"{result['rerequest']} -- {result['rerequest_reason']}"
    )
    assert result["waited_seconds"] >= WINDOW, result["waited_seconds"]


def test_a_new_run_beside_a_stale_one_IS_an_arming():
    """The discrimination half: the fix must not simply stop returning ARMED.
    A run the POST produced, arriving beside the stale one, is an arming."""
    stale = _run(111, "completed", "failure", completed="2026-12-10T00:35:00Z")
    fresh = _run(999, "queued", None, started=None)
    result, slept, _ = _rerequest([[stale], [stale], [stale, fresh]])
    assert result["rerequest"] == ARMED, result["rerequest_reason"]
    assert result["waited_seconds"] == 45, result["waited_seconds"]
    assert len(slept) == 1, slept


def test_the_same_run_moving_on_after_the_post_IS_an_arming():
    """The reviewer can answer by re-queueing the run it already has, so the
    identity carries the state too -- not only the id. Without that, a poll
    that catches the new run already completed with the same conclusion reads
    as 'unchanged' and the real arming is reported as a no-op."""
    stale = _run(111, "completed", "failure", completed="2026-12-10T00:35:00Z")
    requeued = _run(111, "queued", None, started=None)
    result, _, _ = _rerequest([[stale], [requeued]])
    assert result["rerequest"] == ARMED, result["rerequest_reason"]
    assert result["waited_seconds"] == 0, result["waited_seconds"]


def test_check_run_identity_separates_a_new_run_from_the_one_already_there():
    """The pure half, so the comparison is checkable without the loop."""
    stale = _run(111, "completed", "failure", completed="2026-12-10T00:35:00Z")
    assert check_run_identity([]) is None
    assert check_run_identity([{"name": "other-check", "status": "completed"}]) is None
    assert check_run_identity([stale]) == check_run_identity([dict(stale)]), (
        "the same run read twice must compare equal, or every poll looks like "
        "an arming"
    )
    for changed in (
        dict(stale, id=112),
        dict(stale, status="queued"),
        dict(stale, conclusion="success"),
        dict(stale, started_at="2026-12-10T09:00:00Z"),
        dict(stale, completed_at="2026-12-10T09:05:00Z"),
    ):
        assert check_run_identity([changed]) != check_run_identity([stale]), changed


# ---------------------------------------------------------------------------
# The wait ends on the WINDOW, not on exhausting the budget
# ---------------------------------------------------------------------------


def test_the_poll_budget_always_reaches_past_the_window():
    """The loop's cap must be one poll BEYOND the window, so its last iteration
    is entered with `waited >= window_seconds`. The earlier bound was one
    short, which meant the window never elapsed inside the loop and the answer
    always came from the `for ... else` -- a branch commented as unreachable
    and marked `no cover`, i.e. coverage was suppressed on the only path the
    default configuration ever took."""
    for window in (0, 1, 10, 45, 90, 300, 600, 601, 3600):
        for poll in (1, 5, 45, 60, 700, 0, -5):
            budget = poll_budget(window, poll)
            effective = max(1, int(poll))
            assert budget >= 1, (window, poll, budget)
            assert (budget - 1) * effective >= window, (
                f"window={window} poll={poll}: the last of {budget} iterations "
                f"is entered at waited={(budget - 1) * effective}, still inside "
                f"the window -- the wait would end by exhaustion instead"
            )


def test_the_old_bound_is_what_made_the_else_branch_load_bearing():
    """Why the bound changed, stated as a measurement rather than a claim: with
    the shipped defaults the previous formula's last iteration began at 585s of
    a 600s window."""
    assert (WINDOW // 45) * 45 < WINDOW, (
        "this test is stale: the old bound no longer falls short for "
        f"window={WINDOW} poll=45"
    )


# ---------------------------------------------------------------------------
# A >= 400 says WHY, and that is the half worth keeping
# ---------------------------------------------------------------------------


def test_a_refusal_carries_its_body_into_the_reason():
    """The rule this module states is that a `>= 400` "is evidence -- and it
    says why". Dropping the body leaves `REJECTED: HTTP 422` and discards the
    one informative response (ledger L42)."""
    said = "Reviews may not be requested from the pull request author."
    _, reason = rerequest_outcome(422, False, False, said)
    assert said in reason, reason

    result, _, _ = _rerequest(
        [[_run(111, "completed", "failure", completed="2026-12-10T00:35:00Z")]],
        post=lambda *a: (422, said),
    )
    assert result["rerequest"] == REJECTED, result["rerequest"]
    assert said in result["rerequest_reason"], result["rerequest_reason"]
    assert result["post_detail"] == said


def test_a_post_returning_a_bare_status_is_still_understood():
    """`_post` returns `(status, detail)`, but an injected or older `post` may
    return the status alone. Both shapes have to work, or the back-compatible
    call sites fail open on `None`."""
    assert split_post_result(201) == (201, None)
    assert split_post_result((201, None)) == (201, None)
    assert split_post_result((422, "boom")) == (422, "boom")
    assert split_post_result(None) == (None, None)


# ---------------------------------------------------------------------------
# The doc claim that caused this
# ---------------------------------------------------------------------------


def test_agents_md_no_longer_states_that_re_requesting_works():
    """`AGENTS.md` asserted "**Re-requesting works.**" as a settled fact. It was
    measured false twice, nine days apart, and the sentence is what both runs
    acted on. The claim must be qualified by how to confirm it -- so the bare
    assertion is not allowed back."""
    text = (_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "**Re-requesting works.**" not in text, (
        "AGENTS.md states the re-request as unconditional; #1971 measured a "
        "201 Created that armed nothing. Say what confirms it instead."
    )
    assert "--rerequest" in text, (
        "AGENTS.md must point at the canonical implementation "
        "(copilot_review_condition2.py --rerequest) rather than a raw POST recipe"
    )


# ---------------------------------------------------------------------------
# The two spellings of one bot (2026-12-17)
# ---------------------------------------------------------------------------


def test_the_two_reviewer_spellings_are_distinct_constants():
    """One constant cannot serve both endpoints.

    `reviews[].user.login` carries `copilot-pull-request-reviewer[bot]`;
    `requested_reviewers` resolves only `Copilot`. While a single constant did
    both jobs, this module concluded "a 2xx is not evidence" and then posted the
    input that guarantees the 2xx -- so its own `UNARMED` path was unreachable
    by construction rather than merely untested.
    """
    assert REVIEW_AUTHOR_LOGIN == "copilot-pull-request-reviewer[bot]"
    assert REQUESTABLE_LOGIN == "Copilot"
    assert REVIEW_AUTHOR_LOGIN != REQUESTABLE_LOGIN, (
        "the author spelling and the requestable spelling are different strings; "
        "collapsing them back into one constant reintroduces #1971"
    )


def test_the_rerequest_post_never_names_the_review_author_spelling():
    """The regression guard for the defect itself.

    The offline tests inject the transport, so any string reaches the fake
    `post` and no assertion on behaviour can catch a wrong login. Only the
    payload itself can, which is why this asserts on it directly.
    """
    get, _ = _fake_api([False])
    posts = []

    rerequest_pr(
        1959,
        "tok",
        get=get,
        post=lambda path, token, payload: (posts.append(payload), 201)[1],
        sleep=lambda s: None,
        poll_seconds=45,
    )
    assert len(posts) == 1, posts
    assert posts[0] == {"reviewers": [REQUESTABLE_LOGIN]}, posts[0]
    assert REVIEW_AUTHOR_LOGIN not in posts[0]["reviewers"], (
        "posting the review-author spelling answers 201 and arms nothing -- "
        "measured on #1959 and #1874 on 2026-12-17"
    )


def test_no_doc_recipe_tells_a_READER_to_post_the_review_author_spelling():
    """The guard above covers the script; nothing covered the prose beside it.

    `--rerequest` was fixed to send `Copilot`, and the same commit left two
    hand-run recipes naming `copilot-pull-request-reviewer[bot]` as the
    `reviewers[]` value -- in `AGENTS.md` and in the Copilot review-cycle
    runbook, the two files this change edits. A reader following either one
    reproduces #1971 exactly: `201 Created`, nothing armed. That the module
    cannot post the wrong login is no protection at all for someone typing the
    documented call by hand, and the docs are the interface most of this
    repository's agents actually read.

    Asserted on the `reviewers[]=` / "naming <login>" PAYLOAD position only, so
    the docs stay free to name the author spelling when describing what a
    delivered review carries -- which both of them legitimately do.
    """
    offenders = []
    for rel in (
        "AGENTS.md",
        "docs/ai-management/agents/copilot-review-cycle.md",
    ):
        text = (_ROOT / rel).read_text(encoding="utf-8")
        for n, line in enumerate(text.splitlines(), 1):
            if "reviewers[]=" not in line:
                continue
            value = line.split("reviewers[]=", 1)[1]
            if REVIEW_AUTHOR_LOGIN.split("[", 1)[0] in value:
                offenders.append(f"{rel}:{n}: {line.strip()}")
    assert not offenders, (
        "a documented requested_reviewers recipe names the review-AUTHOR "
        "spelling as the reviewers[] value; that login is unresolvable on this "
        "route and answers 201 while arming nothing (#1971). Name "
        f"{REQUESTABLE_LOGIN!r} instead:\n  " + "\n  ".join(offenders)
    )


def test_agents_md_names_the_requestable_login_for_the_raw_call():
    """The positive half, so the fix cannot be satisfied by deleting the recipe.

    `AGENTS.md` keeps a raw-call fallback for when the script is unavailable;
    it has to name the spelling the route resolves.
    """
    text = (_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "requested_reviewers` naming" in text, (
        "AGENTS.md no longer describes the raw call; keep the fallback and name "
        "the requestable login in it"
    )
    head, _, tail = text.partition("requested_reviewers` naming")
    window = tail[:400]
    assert f"`{REQUESTABLE_LOGIN}`" in window, (
        "the raw-call sentence must name the requestable login "
        f"({REQUESTABLE_LOGIN!r}); found instead:\n" + window[:200]
    )


def test_reviews_that_all_fail_the_commit_test_are_not_reported_as_no_reviews():
    """A PR holding Copilot reviews, none of them on an acceptable commit, must
    say so -- not "no Copilot review on this PR".

    The verdict is NO_REVIEW either way and that part was always right. The
    stated reason was not: it kept its initial default because the loop only
    ever replaced it on acceptance, so a PR carrying real reviews read as a PR
    carrying none. `--rerequest`'s SKIPPED guard reads the same field.
    """
    stale = "deadbeefdeadbeefdeadbeefdeadbeefdeadbeef"
    get, _ = _fake_api(
        [False],
        reviews=[
            {
                "user": {"login": REVIEW_AUTHOR_LOGIN},
                "commit_id": stale,
                "body": f"{MARKER}\n\n### 🟢 Approval recommended",
            }
        ],
    )
    result = evaluate_pr(1959, "tok", get=get)

    basis = result["review_commit_basis"]
    assert result["review_commit"] is None, result["review_commit"]
    assert basis != "no Copilot review on this PR", (
        "this PR has a Copilot review; the reason must say why it does not "
        f"count, not deny it exists (got {basis!r})"
    )
    assert stale[:8] in basis, basis
    assert "not in this PR's history" in basis, basis


def test_a_review_on_the_head_still_reports_the_acceptance_reason():
    """The rejection-tracking must not displace the accepting reason."""
    get, _ = _fake_api(
        [False],
        reviews=[
            {
                "user": {"login": REVIEW_AUTHOR_LOGIN},
                "commit_id": HEAD,
                "body": f"{MARKER}\n\n### 🟢 Approval recommended",
            }
        ],
    )
    result = evaluate_pr(1959, "tok", get=get)
    assert result["review_commit"] == HEAD, result["review_commit"]
    assert result["review_commit_basis"] == "review is on the head"


def test_a_pr_with_genuinely_no_reviews_keeps_the_plain_reason():
    """The default is still correct when it is actually true."""
    get, _ = _fake_api([False], reviews=[])
    result = evaluate_pr(1959, "tok", get=get)
    assert result["review_commit"] is None
    assert result["review_commit_basis"] == "no Copilot review on this PR"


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
