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
    assert posts[0][1] == {"reviewers": ["copilot-pull-request-reviewer[bot]"]}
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
