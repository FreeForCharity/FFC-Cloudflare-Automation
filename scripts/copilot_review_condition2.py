#!/usr/bin/env python3
"""Decide AGENTS.md merge condition 2: has Copilot really reviewed this head?

Canonical implementation of the clause in AGENTS.md "Who merges" -> "The merge
condition" -> item 2. Anything that needs the answer (a landing sweep, the
condition-2 check #1648 wants in `audit-open-pr-readiness.py`) calls this rather
than re-deriving the body test, because the body test is the part that has
already been wrong twice in opposite directions.

Why this is a module and not three lines at each call site
----------------------------------------------------------
The rule used to read "its body must open with `<!-- ccr-overview-v2 -->`".
Copilot began prefixing genuine, complete reviews with a tier banner:

    > [!NOTE]
    > Copilot was unable to complete this review at the selected tier due to
    > model policy or plan restrictions.

    <!-- ccr-overview-v2 -->

    ### 🟢 Approval recommended

The marker is still there, at offset 119 instead of 0. A `startswith` test calls
that a refusal. Measured on 2026-11-06 (#1721) it was wrong on **2 of 12** open
`agentic-os` PRs, both of them 🟢 `Approval recommended` with every thread
resolved -- i.e. it blocked exactly the PRs that were ready. Re-measured on
2026-11-09 the banner was on **10 of 10** reviewed PRs in the same cohort, so the
defect went from occasional to total in three days.

The failure direction is what makes it expensive rather than noisy:

1. It holds landable PRs, reporting "not reviewed -- do not enqueue".
2. It spends the capped re-request budget (#1645 caps it at 3/run) on PRs that
   need nothing.
3. A re-request on a PR that already holds a real review can REPLACE it with a
   refusal, so the false negative can destroy the asset it was trying to obtain.

So the body test is `contains`, never `startswith`, and the check run -- not the
prose -- is what decides refusal.

The check run is the primary signal
-----------------------------------
`AGENTS.md` already names the `copilot-pull-request-reviewer` check run on the
head SHA as the read that distinguishes "not armed" from "wait" from "done",
because `requested_reviewers` is empty both before arming and after delivery.
This module keeps that precedence: a `failure`/`absent` check run is a refusal
whatever the body says, and a `success` check run is never overridden by prose
that merely looks like an error. On the 12-PR cohort of #1721 the check-run
conclusion agreed with the true state **12/12**; `startswith` on the body
disagreed on 2.

Pure functions, no network, no `gh`, no `subprocess` -- so the tests run
offline and on the Conductor's Windows host, where the bash-invoking modules in
`tests/workflow-logic/` are red for platform reasons (#1119). `main()` is the
only thing that touches the network.

Re-requesting, and why the POST's status code is not the answer
---------------------------------------------------------------
AGENTS.md's recovery for a head with no usable review is to re-request the
reviewer. It used to read "**Re-requesting works**", measured on #1589. On
2026-12-08 (#1971) and again on 2026-12-10 the same POST returned
``201 Created`` with ``requested_reviewers: []`` and nothing was ever armed --
because this endpoint answers ``201`` for a reviewer it cannot resolve at all. A
control on the same route proves the asymmetry: ``reviewers[]=<the PR author>``
is rejected ``422``, and ``reviewers[]=zzz-no-such-user-zzz`` is accepted
``201``. So:

    a >= 400 status IS evidence (the request was rejected, and it says why)
    a 2xx status is NOT evidence (it is returned for an unresolvable reviewer)

``--rerequest`` therefore sends the POST and then decides on the head's
``copilot-pull-request-reviewer`` check run, exactly as ``classify`` does -- the
same "check the state, never the status code" rule CLAUDE.md records for
``PATCH {"draft": false}``, which answers ``200`` with ``"draft": true`` in the
body.

It also refuses to re-request a head that already holds a usable review or has
one in flight: a re-request can REPLACE a real review with a refusal, so the
destructive case is guarded rather than documented.

Usage
-----
    python3 scripts/copilot_review_condition2.py --pr 1720
    python3 scripts/copilot_review_condition2.py --pr 1720 --json
    python3 scripts/copilot_review_condition2.py --pr 1720 --rerequest

Exit codes: 0 condition 2 is satisfied, 1 it is not (including "wait"). With
``--rerequest``: 0 when the reviewer is armed (or was already), 1 otherwise.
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

#: The login a delivered Copilot review AUTHOR carries -- what
#: ``reviews[].user.login`` holds. **Matching only.** GitHub does not resolve
#: this spelling on the ``requested_reviewers`` route.
REVIEW_AUTHOR_LOGIN = "copilot-pull-request-reviewer[bot]"

#: The login the ``requested_reviewers`` route resolves. The same bot as above
#: (``id 175728472``, ``node_id BOT_kgDOCnlnWA`` on both), surfaced under a
#: second spelling by a second endpoint -- and only this one is requestable.
#: Posting the author spelling lands in the same bucket as a login that does
#: not exist: ``201 Created``, ``requested_reviewers: []``, no timeline event,
#: nothing armed. That is the very #1971 defect this module reports, so sending
#: it would have guaranteed the ``UNARMED`` it was written to detect.
#:
#: Measured 2026-12-17 against the live API: ``octocat`` (a real non-collaborator)
#: is refused ``422``, which proves the endpoint does resolve and enforce real
#: logins, while both ``zzz-no-such-user-zzz-ffc`` and the author spelling
#: answer ``201`` and create nothing. Every successful arming in this repository
#: names ``Copilot`` -- six on #2059 between 2026-12-16T20:50Z and
#: 2026-12-17T03:05Z, each followed by a real review 11-13 minutes later.
REQUESTABLE_REVIEWER_LOGIN = "Copilot"

#: The marker a real Copilot review body carries. It is tested for with
#: ``in``, never ``startswith`` -- see the module docstring.
OVERVIEW_MARKER = "<!-- ccr-overview-v2 -->"

#: Substrings that identify Copilot's genuine refusal bodies, matched
#: case-insensitively. These are a SECONDARY signal only: a refusal also shows
#: up as a ``failure`` or absent check run, which is what this module decides
#: on. They are kept so that a refusal arriving with an unexpectedly ``success``
#: check run is still caught, and so the reported reason names the cause.
#:
#: Each is anchored on "Copilot" on purpose. An earlier draft matched the bare
#: fragment ``"encountered an error"``, which a *real* review can say in its own
#: prose -- a review of error-handling code especially -- and that would have
#: turned a genuine review into a refusal. Anchoring costs nothing: every
#: refusal body measured on this repo names Copilot as the subject.
REFUSAL_SUBSTRINGS = (
    "copilot wasn't able to review",
    "copilot was not able to review",
    "copilot encountered an error",
)

#: The tier-degradation banner, matched case-insensitively. Its presence means
#: the review ran at a lower effort tier -- it does NOT mean the review is
#: missing. Recorded so that a caller can surface the degradation without
#: treating it as a refusal.
TIER_NOTICE_SUBSTRING = "unable to complete this review at the selected tier"

# Verdicts.
SATISFIED = "SATISFIED"  # a real review on the head; condition 2 holds
WAIT = "WAIT"  # queued / in_progress -- not an answer yet
NOT_ARMED = "NOT_ARMED"  # no check run on this head
REFUSED = "REFUSED"  # check run failure, or a refusal body
NO_REVIEW = "NO_REVIEW"  # check run success but no usable review body

# Re-request outcomes (``--rerequest``).
ARMED = "ARMED"  # a check run exists on the head: the reviewer took the request
UNARMED = "UNARMED"  # the window elapsed with no check run -- the POST did nothing
PENDING = "PENDING"  # no check run yet, but the window has not elapsed
REJECTED = "REJECTED"  # the POST itself was refused (>= 400)
SKIPPED = "SKIPPED"  # re-requesting would risk a usable review; nothing sent

#: How long to wait for a check run before calling a re-request a no-op. On
#: #1589 the check run appeared 4m43s after the POST and the verdict 8m47s
#: after it, so AGENTS.md says "allow ~10 minutes before concluding anything".
REREQUEST_WINDOW_SECONDS = 600


def _says(body, substring):
    """Case-insensitive substring test, so capitalisation drift cannot flip a
    verdict. The marker itself is never matched this way -- it is an HTML
    comment emitted by a machine, and an exact match is correct for it."""
    return bool(body) and substring in body.casefold()


def body_is_refusal(body):
    """True when ``body`` is one of Copilot's refusal bodies.

    Only meaningful when the marker is ABSENT. Every refusal measured on this
    repo -- the prompt-size refusal (#1596, 18x) and the generic error body
    (#1589) -- carries no ``<!-- ccr-overview-v2 -->``, so the marker's presence
    is the stronger signal and ``body_is_real_review`` does not consult this.
    """
    return any(_says(body, s) for s in REFUSAL_SUBSTRINGS)


def body_is_real_review(body):
    """True when ``body`` is a real Copilot review body.

    ``contains``, not ``startswith``: the tier banner legitimately precedes the
    marker.

    The marker alone decides. An earlier draft also required that no refusal
    phrase appear, which inverts the evidence: a refusal body has no marker, so
    the conjunction only ever fired on a *real* review that happened to discuss
    an error in its prose. The marker is machine-emitted and a refusal never
    carries it, so its presence is sufficient. Raised by Copilot on #1725.
    """
    return bool(body) and OVERVIEW_MARKER in body


def body_is_tier_degraded(body):
    """True when the review ran at a reduced effort tier. Not a refusal."""
    return _says(body, TIER_NOTICE_SUBSTRING)


def classify(check_status, check_conclusion, body):
    """Return ``(verdict, reason)`` for one head SHA.

    ``check_status`` is the ``copilot-pull-request-reviewer`` check run's status
    on the head SHA, or ``None`` when no such check run exists. The check run is
    the primary signal; ``body`` is consulted only once it reports success.
    """
    if check_status is None:
        return NOT_ARMED, "no copilot-pull-request-reviewer check run on this head"
    if check_status != "completed":
        return WAIT, f"check run is {check_status}"
    if check_conclusion != "success":
        return REFUSED, f"check run concluded {check_conclusion}"
    # Check run says success. Only now does the body matter, and only to confirm
    # a usable review is actually attached.
    if body_is_real_review(body):
        if body_is_tier_degraded(body):
            return SATISFIED, "real review on head (degraded effort tier)"
        return SATISFIED, "real review on head"
    if body_is_refusal(body):
        return REFUSED, "refusal body despite a success check run"
    return NO_REVIEW, f"success check run but no {OVERVIEW_MARKER} body on this head"


def rerequest_is_safe(verdict):
    """Return ``(safe, reason)`` for re-requesting a head at ``verdict``.

    A re-request can REPLACE a real review with a refusal, so the two verdicts
    that mean "there is something here worth keeping" are refused outright:

    * ``SATISFIED`` -- a usable review is already on the head. Re-requesting
      spends the #1645 cap to put the only asset condition 2 recognises at
      risk, which is the failure the #1721 false-refusal defect caused twice.
    * ``WAIT`` -- a review is in flight. The request that is already running is
      the one that will answer; a second one can only disturb it.

    ``NOT_ARMED``, ``REFUSED`` and ``NO_REVIEW`` all mean the head holds no
    usable review, so there is nothing a re-request can destroy.
    """
    if verdict == SATISFIED:
        return False, "the head already holds a usable review -- a re-request can replace it"
    if verdict == WAIT:
        return False, "a review is already in flight on this head"
    return True, f"verdict {verdict}: the head holds no usable review"


def rerequest_outcome(http_status, check_present, window_elapsed, detail=None):
    """Decide whether a re-request took, WITHOUT reading success off the POST.

    ``http_status`` is the status the POST returned (or ``None`` when it could
    not be sent), ``window_elapsed`` says whether
    :data:`REREQUEST_WINDOW_SECONDS` has passed since the POST, and ``detail``
    is the response body on a refusal (the one case where the body says why).

    ``check_present`` means **a check run this POST produced** -- a run that was
    not on the head before it, or the same run in a state it was not in. It
    does NOT mean "a check run exists". Presence alone is vacuous on two of the
    three verdicts a re-request is permitted on: ``REFUSED`` is a ``failure``
    check run and ``NO_REVIEW`` is a ``success`` one, so both already have a run
    on the head by definition, and crediting it would return ``ARMED`` on the
    first poll having proved nothing about the POST. ``REFUSED`` is the case
    re-requesting exists for (an error body arrives with a ``failure`` run), so
    that false ``ARMED`` is what the documented remedy produced, not an edge
    case -- the same defect this module exists to fix, one signal over.
    :func:`check_run_identity` is what the caller compares.

    The asymmetry is the whole point and is asserted in the tests:

    * a status **>= 400** is evidence -- the request was rejected, and the body
      says why (the ``422`` author control on #1971 proves the route parses and
      enforces the payload);
    * a **2xx** status is **not** evidence -- this endpoint answers
      ``201 Created`` for a reviewer it cannot resolve, so a ``201`` with no
      check run after the window is a silent no-op, not an arming.

    Only the check run can say the reviewer took the request, which is the same
    precedence ``classify`` applies and the same reason ``requested_reviewers``
    is useless here (empty both before arming and after delivery).
    """
    if http_status is None:
        return REJECTED, "the re-request could not be sent"
    if http_status >= 400:
        said = f": {detail}" if detail else ""
        return REJECTED, f"the re-request was refused: HTTP {http_status}{said}"
    if check_present:
        return ARMED, f"HTTP {http_status} and a new check run appeared on the head"
    if window_elapsed:
        return (
            UNARMED,
            f"HTTP {http_status} but no copilot-pull-request-reviewer check run "
            f"after {REREQUEST_WINDOW_SECONDS}s, and no review_requested event: the "
            f"status code confirmed nothing. A 2xx here covers BOTH a reviewer the "
            f"route cannot resolve AND a request the reviewer rule does not apply "
            f"to, so check bypass_actors on the rulesets carrying "
            f"copilot_code_review before retrying (#1971)",
        )
    return PENDING, f"HTTP {http_status}; no check run yet, still inside the window"


# --------------------------------------------------------------------------
# Live read (the only part that touches the network)
# --------------------------------------------------------------------------


def select_check_run(runs):
    """Pick the run that represents the state of the reviewer, or ``None``.

    A run that has not completed WINS, because "a review is in flight" is the
    answer whenever one is. Sorting by ``started_at`` and taking the last is
    wrong twice over: a queued run has ``started_at: null``, which sorts to the
    FRONT, so the newest run is discarded and an older ``completed/success``
    beside it is reported as the state -- `SATISFIED` while a review is still
    running, which is the one verdict that lets a PR be enqueued too early.
    Raised by Copilot on #1725 and reproduced before the fix.
    """
    mine = [c for c in runs if c.get("name") == "copilot-pull-request-reviewer"]
    if not mine:
        return None
    pending = [c for c in mine if c.get("status") != "completed"]
    if pending:
        # Any in-flight run is the answer; among several, report the newest.
        return max(pending, key=lambda c: c.get("started_at") or "")
    return max(
        mine, key=lambda c: (c.get("completed_at") or "", c.get("started_at") or "")
    )


def poll_budget(window_seconds, poll_seconds):
    """How many times :func:`rerequest_pr` may read the head's check runs.

    The cap is computed up front so a zero or negative ``poll_seconds`` cannot
    spin forever against a shared API budget, and it is deliberately **one poll
    beyond the window**: the last iteration is entered with
    ``waited >= window_seconds``, so the wait ends on the window rather than on
    exhaustion. The earlier bound (``window // poll + 1``) was one short -- with
    the defaults it entered its last iteration at ``waited = 585 < 600``, so no
    iteration ever saw the window elapse and the loop always fell through to a
    branch commented as unreachable and marked ``no cover``.

    The invariant ``(poll_budget(w, p) - 1) * p >= w`` is what makes that branch
    genuinely dead; it is asserted over a grid of inputs in the tests.
    """
    poll_seconds = max(1, int(poll_seconds))
    return max(1, window_seconds // poll_seconds + 2)


def check_run_identity(runs):
    """Identify the reviewer's check run on a head, or ``None`` if there is none.

    This exists so a re-request is confirmed by a **change**, never by a
    presence (see :func:`rerequest_outcome`). The identity carries the run's
    ``id`` and its state, so both ways the reviewer can answer a POST count:

    * a brand new run (a different ``id``), and
    * the same run moved on -- re-queued, started, or completed with a new
      conclusion.

    Anything that leaves all of those untouched is the run that was already
    there, which says nothing about this POST.
    """
    run = select_check_run(runs)
    if run is None:
        return None
    return (
        run.get("id"),
        run.get("status"),
        run.get("conclusion"),
        run.get("started_at"),
        run.get("completed_at"),
    )


def review_commit_is_acceptable(reviewed_sha, head_sha, pr_commits, is_base_ancestor):
    """Does a review on ``reviewed_sha`` still count for ``head_sha``?

    AGENTS.md condition 2 accepts a review whose ``commit_id`` is the head **or
    an earlier commit when everything since is merges of `main`**. Requiring an
    exact head match drops that clause, and the clause is the common case in
    this repo: a PR updated with ``update-branch`` gains a merge commit and
    keeps a perfectly good review, so an exact-match reading reports
    ``NO_REVIEW`` on a PR whose review is valid per the rule this module claims
    to implement. Raised by Copilot on #1725.

    ``pr_commits`` is the PR's commits oldest-first, each ``{"sha", "parents"}``.
    ``is_base_ancestor(sha)`` says whether ``sha`` is contained in the base
    branch -- that is what makes a merge commit a merge *of `main`* rather than
    of some other branch, which would carry code the review never saw.
    """
    if reviewed_sha == head_sha:
        return True, "review is on the head"
    shas = [c["sha"] for c in pr_commits]
    if reviewed_sha not in shas:
        return False, "the reviewed commit is not in this PR's history"
    for commit in pr_commits[shas.index(reviewed_sha) + 1 :]:
        parents = [
            p["sha"] if isinstance(p, dict) else p for p in commit.get("parents", [])
        ]
        if len(parents) < 2:
            return False, f"{commit['sha'][:8]} after the review is not a merge commit"
        # EVERY non-first parent must be contained in the base branch, not just
        # one of them. `any()` credits an octopus merge -- parents
        # [prev, base, feature] -- because the base parent satisfies it, while
        # the feature parent brought code the review never saw. That is the
        # exact hole this function exists to close, and the docstring already
        # said "merges of the base branch". Raised by Copilot on #1725.
        outside = [p for p in parents[1:] if not is_base_ancestor(p)]
        if outside:
            return (
                False,
                f"{commit['sha'][:8]} merges {outside[0][:8]}, which is not in the base branch",
            )
    return True, "review predates only merges of the base branch"


def _get(path, token):
    req = urllib.request.Request(API + path)
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    with urllib.request.urlopen(req, timeout=60) as fh:
        return json.loads(fh.read().decode("utf-8"))


def _post(path, token, payload):
    """POST ``payload`` and return ``(status, detail)``.

    On a 2xx the body is deliberately discarded (``detail`` is ``None``): it is
    the PR object and says nothing about whether a reviewer was requested
    (``requested_reviewers`` comes back ``[]`` both before arming and after
    delivery). On a ``>= 400`` the body is the one informative case -- it says
    *why* the route refused -- so it is read and returned, which is the rule
    this module states and ledger L42 (never discard the ``4xx`` that carries
    the reason). An ``HTTPError`` is a status too, so it is returned rather
    than raised.
    """
    req = urllib.request.Request(
        API + path, data=json.dumps(payload).encode("utf-8"), method="POST"
    )
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=60) as fh:
            return fh.status, None
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode("utf-8", "replace").strip()[:500] or None
        except OSError:  # pragma: no cover - the body was already consumed
            detail = None
        return e.code, detail
    except urllib.error.URLError:
        return None, None


def _split_post_result(result):
    """Normalise a ``post`` return into ``(status, detail)``.

    :func:`_post` returns both, but an injected ``post`` -- in a test, or in a
    caller written against the earlier contract -- may return a bare status.
    """
    if isinstance(result, tuple):
        status, detail = (list(result) + [None, None])[:2]
        return status, detail
    return result, None


def head_check_run_identity(token, head, owner=OWNER, repo=REPO, get=_get):
    """The identity of the ``copilot-pull-request-reviewer`` run on ``head``.

    ``None`` when the head carries no such run. Compare two readings of this to
    tell "the reviewer answered my POST" from "a run was already here" -- the
    distinction :func:`rerequest_outcome`'s ``check_present`` is about.
    """
    runs = get(
        f"/repos/{owner}/{repo}/commits/{head}/check-runs?per_page=100", token
    ).get("check_runs", [])
    return check_run_identity(runs)


def rerequest_pr(
    number,
    token,
    owner=OWNER,
    repo=REPO,
    get=_get,
    post=_post,
    sleep=None,
    window_seconds=REREQUEST_WINDOW_SECONDS,
    poll_seconds=45,
):
    """Re-request the reviewer on one PR and report what actually happened.

    Returns the ``evaluate_pr`` dict for the head, plus ``rerequest`` (one of
    :data:`ARMED`, :data:`UNARMED`, :data:`PENDING`, :data:`REJECTED`,
    :data:`SKIPPED`), ``rerequest_reason``, ``post_status``, ``post_detail``
    (the refusal body, when there was one) and ``waited_seconds``. ``sleep`` is
    injected so the tests never wait.

    ``ARMED`` requires the head's check run to have **changed** across the
    POST, never merely to exist: see :func:`rerequest_outcome` and
    :func:`check_run_identity`.
    """
    if sleep is None:  # pragma: no cover - trivial default
        import time

        sleep = time.sleep

    before = evaluate_pr(number, token, owner=owner, repo=repo, get=get)
    safe, why = rerequest_is_safe(before["verdict"])
    if not safe:
        return dict(
            before,
            rerequest=SKIPPED,
            rerequest_reason=why,
            post_status=None,
            waited_seconds=0,
        )

    # The run that was on the head BEFORE the POST. `evaluate_pr` already read
    # the endpoint, so this costs no request -- and a refused POST must add
    # none, which is why it is taken here rather than by a second read.
    was = before.get("check_run_identity")

    status, detail = _split_post_result(
        post(
            f"/repos/{owner}/{repo}/pulls/{number}/requested_reviewers",
            token,
            {"reviewers": [REQUESTABLE_REVIEWER_LOGIN]},
        )
    )

    waited = 0
    outcome, reason = rerequest_outcome(status, False, False, detail)
    if outcome == REJECTED:
        # A >= 400 status is the one case the status code answers on its own, so
        # there is nothing to poll for.
        return dict(
            before,
            rerequest=outcome,
            rerequest_reason=reason,
            post_status=status,
            post_detail=detail,
            waited_seconds=0,
        )

    # A bounded loop, structurally -- see `poll_budget` for why the cap is one
    # poll beyond the window and what that buys.
    poll_seconds = max(1, int(poll_seconds))
    for _ in range(poll_budget(window_seconds, poll_seconds)):
        now = head_check_run_identity(
            token, before["head"], owner=owner, repo=repo, get=get
        )
        # A CHANGE, not a presence: `REFUSED` and `NO_REVIEW` heads already
        # carry a run, and crediting it would report an arming the POST never
        # produced (the #1971 defect, one signal over).
        armed = now is not None and now != was
        outcome, reason = rerequest_outcome(
            status, armed, waited >= window_seconds, detail
        )
        if outcome != PENDING:
            break
        sleep(poll_seconds)
        waited += poll_seconds
    else:  # pragma: no cover - unreachable: the cap is one poll past the window
        outcome, reason = rerequest_outcome(status, False, True, detail)

    return dict(
        before,
        rerequest=outcome,
        rerequest_reason=reason,
        post_status=status,
        post_detail=detail,
        waited_seconds=waited,
    )


def evaluate_pr(number, token, owner=OWNER, repo=REPO, get=_get):
    """Classify condition 2 for one open PR, reading only REST."""
    pr = get(f"/repos/{owner}/{repo}/pulls/{number}", token)
    head = pr["head"]["sha"]
    base_ref = pr["base"]["ref"]

    runs = get(
        f"/repos/{owner}/{repo}/commits/{head}/check-runs?per_page=100", token
    ).get("check_runs", [])
    chosen = select_check_run(runs)
    status = chosen["status"] if chosen else None
    conclusion = chosen.get("conclusion") if chosen else None
    # Kept so `rerequest_pr` has the PRE-POST identity without a second read of
    # this endpoint -- a re-request is confirmed by a change, not a presence.
    identity = check_run_identity(runs)

    # The PR's own commits, oldest-first, for the "everything since is merges of
    # `main`" clause. 250 is GitHub's cap on this endpoint.
    pr_commits, page = [], 1
    while page <= 3:
        batch = get(
            f"/repos/{owner}/{repo}/pulls/{number}/commits?per_page=100&page={page}",
            token,
        )
        if not batch:
            break
        pr_commits.extend(batch)
        if len(batch) < 100:
            break
        page += 1

    _ancestor_cache = {}

    def is_base_ancestor(sha):
        """Is ``sha`` contained in the base branch? `compare` answers it: a
        base...sha comparison of `identical` or `behind` means sha is reachable
        from the base ref."""
        if sha not in _ancestor_cache:
            try:
                cmp = get(f"/repos/{owner}/{repo}/compare/{base_ref}...{sha}", token)
                _ancestor_cache[sha] = cmp.get("status") in ("identical", "behind")
            except urllib.error.HTTPError:
                # Cannot say -> do not credit the merge. Failing closed costs a
                # re-review; failing open credits a merge of an arbitrary
                # branch whose code the review never saw.
                _ancestor_cache[sha] = False
        return _ancestor_cache[sha]

    # Reviews are paginated and the history on a long-lived PR exceeds one page;
    # a single-page read understates it (#1596 recorded exactly that). Collect
    # every Copilot review, then take the newest ACCEPTABLE one.
    found, page = [], 1
    while page <= 10:
        batch = get(
            f"/repos/{owner}/{repo}/pulls/{number}/reviews?per_page=100&page={page}",
            token,
        )
        if not batch:
            break
        for r in batch:
            if r.get("user", {}).get("login") == REVIEW_AUTHOR_LOGIN:
                found.append((r.get("commit_id"), r.get("body") or ""))
        if len(batch) < 100:
            break
        page += 1

    body, on_commit, why_commit = None, None, "no Copilot review on this PR"
    # The newest review's REJECTION reason, kept so that "there are reviews but
    # none of them counts" does not render as "there are no reviews". The
    # verdict is the same either way; the stated reason is not, and a false
    # reason beside a correct verdict is the combination that costs a session --
    # it sends the reader to re-request a reviewer that has already answered.
    newest_rejection = None
    for sha, candidate in reversed(found):
        ok, why = review_commit_is_acceptable(sha, head, pr_commits, is_base_ancestor)
        if ok:
            body, on_commit, why_commit = candidate, sha, why
            break
        if newest_rejection is None:
            newest_rejection = (
                f"newest of {len(found)} Copilot review(s) is on "
                f"{(sha or '????????')[:8]}, which does not count: {why}"
            )
    else:
        if newest_rejection is not None:
            why_commit = newest_rejection

    verdict, reason = classify(status, conclusion, body)
    return {
        "pr": number,
        "head": head,
        "review_commit": on_commit,
        "review_commit_basis": why_commit,
        "check_status": status,
        "check_conclusion": conclusion,
        "check_run_identity": identity,
        "tier_degraded": body_is_tier_degraded(body),
        "verdict": verdict,
        "reason": reason,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--pr", type=int, required=True, help="pull request number")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument(
        "--rerequest",
        action="store_true",
        help="re-request the reviewer, then confirm from the head's check run "
        "(never from the POST's status code -- see the module docstring)",
    )
    ap.add_argument(
        "--window-seconds",
        type=int,
        default=REREQUEST_WINDOW_SECONDS,
        help=f"how long to wait for a check run (default {REREQUEST_WINDOW_SECONDS})",
    )
    ap.add_argument("--owner", default=OWNER)
    ap.add_argument("--repo", default=REPO)
    args = ap.parse_args(argv)

    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        print("GH_TOKEN (or GITHUB_TOKEN) must be set", file=sys.stderr)
        return 1

    try:
        if args.rerequest:
            result = rerequest_pr(
                args.pr,
                token,
                owner=args.owner,
                repo=args.repo,
                window_seconds=args.window_seconds,
            )
        else:
            result = evaluate_pr(args.pr, token, owner=args.owner, repo=args.repo)
    except urllib.error.HTTPError as e:
        print(f"HTTP {e.code} reading PR #{args.pr}: {e.reason}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(f"PR #{result['pr']}  head {result['head'][:8]}")
        print(f"  check run: {result['check_status']}/{result['check_conclusion']}")
        rc = result["review_commit"]
        print(f"  review on: {rc[:8] if rc else '-'} ({result['review_commit_basis']})")
        if result["tier_degraded"]:
            print("  tier:      DEGRADED (a notice, not a refusal)")
        print(f"  condition 2: {result['verdict']} -- {result['reason']}")
        if "rerequest" in result:
            print(
                f"  re-request:  {result['rerequest']} -- {result['rerequest_reason']}"
            )

    if "rerequest" in result:
        # SKIPPED is only ever returned for a head that already holds a usable
        # review or has one in flight, so it is not a failure of this call.
        return 0 if result["rerequest"] in (ARMED, SKIPPED) else 1
    return 0 if result["verdict"] == SATISFIED else 1


if __name__ == "__main__":
    sys.exit(main())
