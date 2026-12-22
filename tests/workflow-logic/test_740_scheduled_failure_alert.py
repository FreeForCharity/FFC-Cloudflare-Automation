"""Unit tests for the 740 scheduled-workflow rolling failure-alert github-script.

740 is the hub's single failure alerter for every scheduled workflow (726 drift
audit, 734 janitor, 738 smoke drift, Google 502 + 504, …). It exists
because a gated daily workflow can fail and nothing tells anyone: 726 failed at
2026-07-24 13:33Z and sat unnoticed for ~8.5 hours (#832). Silence read as green.

**It is a POLL, not a `workflow_run` watcher (#843).** The event-driven version
never fired even once — `?event=workflow_run` returned total_count 0 for this
repo all time, while sibling repos showed hundreds — so the alerting layer was
dead for six days and nothing could reveal it, because a `workflow_run` watcher
cannot be run on demand. The poll can, and `workflow_dispatch` is therefore part
of the contract, not a convenience. 732 (the Google-lane twin, equally dead) is
retired into this file.

The state machine is unchanged by that conversion and needs the same guarantees —
never a duplicate issue, never a missed close — plus the ones specific to 740:

  - `cancelled` is REPORTABLE, not ignored. The 13:33Z run was cancelled before
    it reached a runner, executed zero steps, and the run-level conclusion
    (failure) disagreed with the job-level one (cancelled). Filtering to
    `failure` alone would still have missed half the incident.
  - **A declined approval gate is not an outage.** Watched workflow 703 is
    gated on `github-prod` (726 and 735 moved to the ungated `github-prod-read`
    lane in #834, leaving 703 the only gated one), and a declined or expired gate
    surfaces as run-level `failure` with its jobs `cancelled` — identical to a
    real fault in the run object. #834 measured 8 of 21 scheduled runs on that
    lane ending that way, so without the job-level discriminator the alerter's
    dominant output would be "a human said no", and it would be ignored by its
    second week. The negative control (a genuinely failed job, run 29826157099)
    must still alert; an unreadable job list must alert too, never stay quiet.
  - **One rolling issue PER WATCHED WORKFLOW.** The marker is keyed by workflow
    name, so a success only closes the alert for the workflow that recovered.
    With a dozen workflows watched, a shared marker would let 739's weekly green
    run silently close 726's daily outage — the alert would clear itself while
    the thing it is watching is still broken (found by Copilot on PR #833).
  - **The marker keys on the WORKFLOW name, never `run.name`.** The runs API
    returns the rendered `run-name:` when a workflow sets one, which would
    scatter one workflow's alerts across a new marker on every run. Only the
    poll shape can get this wrong, so it is tested explicitly.
  - **The watch list must be resolved past `per_page`.** The repo has >100
    workflows and `per_page` caps at 100; an unpaginated lookup silently drops
    the tail, which already produced one false "740 is not registered" reading
    while diagnosing #843.
  - **A watched name that matches no workflow fails LOUD.** An entry matching
    nothing never fires and never errors — that silence is precisely #832's
    failure mode, and #832's own draft got two of three names wrong.
  - **The watch list is scheduled workflows only.** Polling "the latest run" of
    a dispatch-only workflow reports whatever a human last ran by hand: a stale
    red would alert forever and a stale green would mean nothing. This is why
    501 (dispatch/`workflow_call` only) is excluded even though retired 732
    watched it, while 502 and 504 are absorbed.

Refs #843, #832, #752 (process assurance), AGENTS.md §"Adding or changing a workflow".
"""

from __future__ import annotations

import datetime
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_extract import (  # noqa: E402
    WORKFLOWS,
    child_env,
    find_step,
    load_workflow,
    step_github_script,
)
from wf_report import harden_report_streams  # noqa: E402

WORKFLOW = "740-scheduled-workflow-failure-alert.yml"
JOB = "alert"
STEP = "Upsert or close rolling alert issue"
MARKER_PREFIX = "<!-- scheduled-workflow-failure-alert:"
# 732's marker and labels. 732 is deleted, but a stray issue carrying them must
# never be adopted or closed by 740 — and 740 must never reuse the identifiers.
LEGACY_GOOGLE_MARKER = "<!-- google-workflow-failure-alert -->"
HARNESS = pathlib.Path(__file__).resolve().parent / "harness" / "issues_api_shim.mjs"
NODE = shutil.which("node") or "node"

WATCHED_NAME = "726. Repo - Rulesets + Settings Drift Audit [Org]"
OTHER_WATCHED_NAME = "739. Repo - Process Health Metrics Report [GH]"
MARKER = f"{MARKER_PREFIX}{WATCHED_NAME} -->"
OTHER_MARKER = f"{MARKER_PREFIX}{OTHER_WATCHED_NAME} -->"

# A run object's `name` is the rendered `run-name:`, not the workflow's `name:`.
# Every fixture uses a distinct value so any accidental use of it is visible.
RUN_DISPLAY_NAME = "Drift audit: nightly"


def _step() -> dict:
    return find_step(load_workflow(WORKFLOW), JOB, STEP)


def _watched() -> list:
    """The shipped watch list, read out of the step's `env:` block.

    Kept in YAML rather than inside the script so these guards read the list that
    actually ships instead of parsing JavaScript.
    """
    raw = _step()["env"]["WATCHED_WORKFLOWS"]
    return [line.strip() for line in raw.split("\n") if line.strip()]


def _run(
    conclusion,
    *,
    open_issues=None,
    name=WATCHED_NAME,
    head_branch="main",
    jobs=None,
    jobs_throw=False,
    last_green=None,
    success_runs_throw=None,
    watched=None,
    registered=None,
    filler_workflows=0,
    runs_throw=None,
    extra_runs=None,
    event="schedule",
    last_green_event="schedule",
    older_runs=None,
    run_created_at=None,
):
    """Drive one poll sweep in which `name` has `conclusion` as its latest run.

    Every other watched workflow has no completed run, so the assertions stay
    about the one workflow under test. `jobs` is the fixture returned by
    actions.listJobsForWorkflowRun — the only place the run can be told apart
    from a declined gate. It defaults to a single failed job so the ordinary
    failure cases still alert.

    `filler_workflows` pads the repo inventory ahead of the watched ones, so a
    caller that fails to paginate cannot resolve them. `registered` is the set of
    names the repo actually declares — pass a narrower list than `watched` to
    model a workflow that was renamed out from under the watch list.

    `last_green` is how many days ago this workflow last SUCCEEDED, appended to
    its run list behind the latest run (the API returns newest first). `None`
    means it has never gone green. It is what separates a gate declined once from
    a gate nobody has answered in weeks.

    `event` / `last_green_event` are the triggering events of those two runs, and
    `older_runs` seeds further run objects behind them, newest-first. All three
    exist for #1440: the fixture has to be able to carry runs of MORE THAN ONE
    event, because that is the only shape in which "which run does 740 judge?"
    has a visible answer. Both default to `schedule`, which is what every fixture
    written before #1440 meant — 740 watches cron-driven workflows only.

    `run_created_at` stamps the LATEST run with a `created_at`, which is what
    #1447's selection sorts on. It is absent by default, and that absence is
    load-bearing rather than lazy: no fixture written before #1447 carried the
    field, so `newestRun` falls back to array order for all of them and they go
    on meaning exactly what they were written to mean. A test about a stale page
    must therefore stamp BOTH runs out loud, which is precisely the case under
    test.
    """
    script = step_github_script(WORKFLOW, JOB, STEP)
    watched = _watched() if watched is None else watched
    registered = watched if registered is None else registered
    context = {
        "repo": {"owner": "FreeForCharity", "repo": "FFC-Cloudflare-Automation"},
        "payload": {"repository": {"default_branch": "main"}},
    }
    # Repo inventory: optional filler, then one entry per watched name.
    inventory = [{"id": 900000 + i, "name": f"{i}. Filler [X]"} for i in range(filler_workflows)]
    ids = {}
    for i, wf_name in enumerate(registered):
        wf_id = 100 + i
        ids[wf_name] = wf_id
        inventory.append({"id": wf_id, "name": wf_name})

    runs = dict(extra_runs or {})
    if name in ids:
        latest = {
            "id": 30116967112,
            "name": RUN_DISPLAY_NAME,
            "conclusion": conclusion,
            "event": event,
            "run_number": 42,
            "head_branch": head_branch,
            "html_url": "https://github.com/x/y/actions/runs/999",
        }
        if run_created_at is not None:
            latest["created_at"] = run_created_at
        runs[str(ids[name])] = [latest]
        if last_green is not None:
            green_at = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(
                days=last_green
            )
            runs[str(ids[name])].append(
                {
                    "id": 30116960000,
                    "name": RUN_DISPLAY_NAME,
                    "conclusion": "success",
                    "event": last_green_event,
                    "run_number": 41,
                    "head_branch": head_branch,
                    "updated_at": green_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "html_url": "https://github.com/x/y/actions/runs/998",
                }
            )
        runs[str(ids[name])].extend(older_runs or [])
    if jobs is None:
        jobs = [{"name": "audit", "conclusion": "failure"}]

    env = child_env(pathlib.Path(NODE).parent, WATCHED_WORKFLOWS="\n".join(watched))
    with tempfile.TemporaryDirectory() as td:
        tdp = pathlib.Path(td)
        (tdp / "script.js").write_text(script, encoding="utf-8")
        (tdp / "context.json").write_text(json.dumps(context), encoding="utf-8")
        (tdp / "open.json").write_text(json.dumps(open_issues or []), encoding="utf-8")
        (tdp / "jobs.json").write_text(json.dumps(jobs), encoding="utf-8")
        (tdp / "workflows.json").write_text(json.dumps(inventory), encoding="utf-8")
        (tdp / "runs.json").write_text(json.dumps(runs), encoding="utf-8")
        env["TEST_SCRIPT_FILE"] = str(tdp / "script.js")
        env["TEST_CONTEXT_FILE"] = str(tdp / "context.json")
        env["TEST_OPEN_ISSUES_FILE"] = str(tdp / "open.json")
        env["TEST_RUN_JOBS_FILE"] = str(tdp / "jobs.json")
        env["TEST_REPO_WORKFLOWS_FILE"] = str(tdp / "workflows.json")
        env["TEST_WORKFLOW_RUNS_FILE"] = str(tdp / "runs.json")
        if jobs_throw:
            env["TEST_JOBS_THROW"] = "1"
        if runs_throw:
            env["TEST_RUNS_THROW"] = json.dumps([str(ids[n]) for n in runs_throw])
        if success_runs_throw:
            env["TEST_SUCCESS_RUNS_THROW"] = json.dumps(
                [str(ids[n]) for n in success_runs_throw]
            )
        proc = subprocess.run(
            [NODE, str(HARNESS)],
            env=env,
            capture_output=True,
            text=True, encoding="utf-8",
            timeout=60,
        )
    if proc.returncode != 0:
        raise AssertionError(f"harness crashed: {proc.stderr}")
    result = json.loads(proc.stdout.strip().splitlines()[-1])
    result["_ids"] = ids
    return result


def _run_obj(conclusion, *, run_number=42, head_branch="main", run_id=30116967113):
    """A run object as `listWorkflowRuns` returns it, for seeding a second workflow.

    `name` is the rendered `run-name:`, deliberately unequal to any workflow name.
    """
    return {
        "id": run_id,
        "name": RUN_DISPLAY_NAME,
        "conclusion": conclusion,
        "run_number": run_number,
        "head_branch": head_branch,
        "html_url": f"https://github.com/x/y/actions/runs/{run_id}",
    }


def _alert_issue(number=7, *, marker=MARKER, last_run=None):
    """An open rolling alert. `last_run` stamps the run it has already logged.

    Defaults to unstamped, which is both the pre-#843 event-era shape and the
    "a newer run has appeared" case, so the ordinary failure tests still expect
    an appended comment.
    """
    body = "ended in a bad conclusion.\n"
    if last_run is not None:
        body = f"<!-- last-recorded-run:{last_run} -->\n{body}"
    if marker:
        body = f"{marker}\n{body}"
    return {"number": number, "body": body}


def _closes(result):
    """Just the close transitions — body re-stamps are also issues.update calls."""
    return [u for u in result["updates"] if u.get("state") == "closed"]


# --- failure branch --------------------------------------------------------


def test_failure_with_no_existing_creates_one_issue():
    r = _run("failure", open_issues=[])
    assert r["threw"] is None, r
    assert r["failed"] is None, r
    assert len(r["created"]) == 1, r
    issue = r["created"][0]
    assert MARKER in issue["body"], issue
    assert WATCHED_NAME in issue["title"], issue  # title names the failing workflow
    assert sorted(issue["labels"]) == ["agentic-os", "bug"], issue
    # the failure line names the workflow, the run and its conclusion
    assert WATCHED_NAME in issue["body"], issue
    assert "run 42" in issue["body"], issue
    assert "https://github.com/x/y/actions/runs/999" in issue["body"], issue
    assert "failure" in issue["body"], issue
    assert r["comments"] == [], r  # nothing to comment on yet
    assert r["updates"] == [], r  # never closes on a failure


def test_failure_with_existing_appends_comment_not_a_second_issue():
    r = _run("failure", open_issues=[_alert_issue(7)])
    assert r["threw"] is None, r
    assert r["created"] == [], r  # crucial: no duplicate issue
    assert len(r["comments"]) == 1, r
    assert r["comments"][0]["issue_number"] == 7, r
    assert WATCHED_NAME in r["comments"][0]["body"], r
    assert _closes(r) == [], r  # a failure never closes the alert


# --- cancelled is reportable (the #832 regression) -------------------------


def test_cancelled_is_reported_not_ignored():
    # A run cancelled before it reached a runner is the exact incident that made
    # this workflow necessary — retired 732 ignored `cancelled`, 740 must not.
    r = _run("cancelled", open_issues=[])
    assert r["threw"] is None, r
    assert len(r["created"]) == 1, r
    assert "cancelled" in r["created"][0]["body"], r


def test_cancelled_with_existing_appends_rather_than_duplicating():
    r = _run("cancelled", open_issues=[_alert_issue(7)])
    assert r["threw"] is None, r
    assert r["created"] == [], r
    assert len(r["comments"]) == 1, r
    assert "cancelled" in r["comments"][0]["body"], r


def test_timed_out_and_startup_failure_are_reported():
    for conclusion in ("timed_out", "startup_failure", "action_required"):
        r = _run(conclusion, open_issues=[])
        assert r["threw"] is None, (conclusion, r)
        assert len(r["created"]) == 1, (conclusion, r)
        assert conclusion in r["created"][0]["body"], (conclusion, r)


# --- success branch --------------------------------------------------------


def test_success_with_existing_recovers_and_closes():
    r = _run("success", open_issues=[_alert_issue(7)])
    assert r["threw"] is None, r
    assert r["created"] == [], r
    # posts a recovery comment ...
    assert len(r["comments"]) == 1, r
    assert r["comments"][0]["issue_number"] == 7, r
    assert "Recovered" in r["comments"][0]["body"], r
    # ... and closes the same issue
    assert r["updates"] == [{"issue_number": 7, "state": "closed"}], r


def test_success_with_no_existing_is_a_clean_noop():
    r = _run("success", open_issues=[])
    assert r["threw"] is None, r
    assert r["created"] == [], r
    assert r["comments"] == [], r
    assert r["updates"] == [], r


# --- benign conclusions stay quiet ----------------------------------------


def test_skipped_is_ignored():
    r = _run("skipped", open_issues=[_alert_issue(7)])
    assert r["threw"] is None, r
    assert r["created"] == [], r
    assert r["comments"] == [], r
    assert r["updates"] == [], r


def test_neutral_is_ignored():
    r = _run("neutral", open_issues=[])
    assert r["threw"] is None, r
    assert r["created"] == [], r
    assert r["comments"] == [], r
    assert r["updates"] == [], r


def test_benign_conclusions_cost_no_api_call():
    # A guaranteed no-op should not spend REST budget: this now runs 48 times a
    # day and shares one 5,000/hr pool with every other agent (AGENTS.md).
    for conclusion in ("skipped", "neutral"):
        r = _run(conclusion, open_issues=[_alert_issue(7)])
        assert r["threw"] is None, (conclusion, r)
        assert r["listForRepoCalls"] == [], (conclusion, r)


def test_an_all_green_sweep_lists_issues_once_and_writes_nothing():
    # The overwhelmingly common poll outcome: several watched workflows all
    # `success`, nothing open to close.
    #
    # It costs exactly ONE issue listing — not zero, and not one per workflow.
    # Not zero because `success` has to look for an alert to close, which is the
    # recovery half of the state machine; the genuinely-zero case is
    # `skipped`/`neutral`, covered by test_benign_conclusions_cost_no_api_call.
    # Not one per workflow because the listing is cached across the sweep.
    watched = _watched()
    r = _run(
        "success",
        open_issues=[],
        name=watched[0],
        extra_runs={"101": [_run_obj("success", run_number=43)]},
    )
    assert r["threw"] is None, r
    assert len(r["listForRepoCalls"]) == 1, r
    assert r["created"] == [], r
    assert r["comments"] == [], r
    assert r["updates"] == [], r


def test_success_still_spends_the_lookup_so_it_can_close():
    # `success` is benign in outcome but must NOT early-return: closing a live
    # alert is the whole recovery half of the state machine.
    r = _run("success", open_issues=[_alert_issue(7)])
    assert len(r["listForRepoCalls"]) == 1, r
    assert r["updates"] == [{"issue_number": 7, "state": "closed"}], r


def test_one_sweep_lists_open_issues_at_most_once():
    # Budget guard specific to the poll shape: a dozen failing workflows in the
    # same sweep must share one listing, not spend one call each. Safe because
    # each workflow's marker is distinct, so a create for one can never change
    # the lookup for another.
    watched = _watched()
    first, second = watched[0], watched[1]
    r = _run(
        "failure",
        open_issues=[],
        name=first,
        extra_runs={"101": [_run_obj("failure", run_number=43)]},
    )
    assert r["threw"] is None, r
    assert len(r["created"]) == 2, r  # both workflows got their own issue ...
    assert len(r["listForRepoCalls"]) == 1, r  # ... from a single listing
    markers = sorted(i["body"].split("\n")[0] for i in r["created"])
    assert markers == sorted(
        [f"{MARKER_PREFIX}{first} -->", f"{MARKER_PREFIX}{second} -->"]
    ), markers


# --- one comment per failing RUN, not per sweep ----------------------------
#
# The sharpest behavioural difference between the event and the poll. The event
# saw each run once, so appending on every observation was the same as appending
# per run. The poll re-observes the SAME latest run every 30 minutes until a
# newer one completes, so an unconditional append posts ~48 identical comments a
# day per broken workflow — burying the history the issue exists to record.


def test_the_same_failing_run_is_not_re_commented_on_the_next_sweep():
    r = _run("failure", open_issues=[_alert_issue(7, last_run=30116967112)])
    assert r["threw"] is None, r
    assert r["comments"] == [], r  # the whole point
    assert r["created"] == [], r  # and certainly no duplicate issue
    assert _closes(r) == [], r
    assert any("already recorded" in i for i in r["infos"]), r


def test_a_newer_failing_run_appends_and_restamps():
    # A genuinely new failing run is still worth a line — that history is why the
    # rolling issue exists.
    r = _run("failure", open_issues=[_alert_issue(7, last_run=999)])
    assert r["threw"] is None, r
    assert len(r["comments"]) == 1, r
    stamps = [u for u in r["updates"] if u.get("body")]
    assert len(stamps) == 1, r
    assert "<!-- last-recorded-run:30116967112 -->" in stamps[0]["body"], stamps
    assert "<!-- last-recorded-run:999 -->" not in stamps[0]["body"], stamps


def test_an_alert_from_the_event_era_is_adopted_and_stamped():
    # Alerts opened by the pre-#843 workflow carry no run marker. They must be
    # adopted (one entry, then stamped), never duplicated and never ignored.
    r = _run("failure", open_issues=[_alert_issue(7)])
    assert r["threw"] is None, r
    assert r["created"] == [], r
    assert len(r["comments"]) == 1, r
    stamps = [u for u in r["updates"] if u.get("body")]
    assert len(stamps) == 1, r
    assert "<!-- last-recorded-run:30116967112 -->" in stamps[0]["body"], stamps
    # the stamp is added, not substituted for the existing body
    assert MARKER in stamps[0]["body"], stamps


def test_a_new_alert_records_its_run_so_the_next_sweep_stays_quiet():
    r = _run("failure", open_issues=[])
    assert "<!-- last-recorded-run:30116967112 -->" in r["created"][0]["body"], r


def test_recovery_closes_a_stamped_alert():
    # The stamp must not interfere with the recovery half of the state machine.
    r = _run("success", open_issues=[_alert_issue(7, last_run=30116967112)])
    assert r["threw"] is None, r
    assert _closes(r) == [{"issue_number": 7, "state": "closed"}], r
    assert any("Recovered" in c["body"] for c in r["comments"]), r


# --- a declined approval gate is not an outage -----------------------------
#
# Run 43 (#832) established the mechanism against three real runs: a gate Clarke
# declines produces run-level `failure` while its jobs read `cancelled`/`skipped`,
# which is indistinguishable at the run level from a genuine fault. Watched workflow
# 703 is gated on `github-prod` — 726 and 735 moved to the ungated `github-prod-read`
# lane in #834 — and #834 measured 8 of 21 scheduled runs on the gated lane failing
# or cancelling at the gate — so without this
# carve-out the alerter's dominant output would be "a human said no".


def _declined_gate_jobs():
    # Shape of runs 30116967112 (declined) and 29174690119 (abandoned ~25h).
    return [
        {"name": "dns-flip", "conclusion": "cancelled"},
        {"name": "cname-flip", "conclusion": "skipped"},
    ]


def test_declined_gate_does_not_alert():
    # `last_green=3`: the workflow succeeded three days ago, so this really is a
    # one-off decline and the carve-out must hold.
    r = _run("failure", open_issues=[], jobs=_declined_gate_jobs(), last_green=3)
    assert r["threw"] is None, r
    assert r["created"] == [], r
    assert r["comments"] == [], r
    assert r["updates"] == [], r
    # ... but it is logged, not silently dropped
    assert any("Not alerting" in n for n in r["notices"]), r


def test_declined_gate_does_not_alert_even_with_an_alert_already_open():
    # An open alert for this workflow must not collect gate-decline noise either.
    r = _run(
        "failure",
        open_issues=[_alert_issue(7)],
        jobs=_declined_gate_jobs(),
        last_green=3,
    )
    assert r["threw"] is None, r
    assert r["comments"] == [], r
    assert r["created"] == [], r


# --- ...but an ABANDONED gate is an outage (the six-week silence) ------------
#
# The carve-out above was written for a gate a human DECLINES. Nothing declined
# 703: its weekly run sits in `github-prod` waiting for an approval a cron cannot
# give itself, and 734 (Stale Waiting-Run Janitor) reaps it after 7 days exactly
# as designed. What 734 leaves behind — run `cancelled`, jobs `cancelled`, no job
# `failure` — is byte-for-byte the shape above. Every scheduled run from
# 2026-07-27 to 2026-08-31 died that way, the published sites list froze at its
# 2026-07-25 snapshot, and the alerter stayed quiet for six weeks by design.
#
# Recurrence is the discriminator: a decline is followed by a green run next
# cycle, an abandoned gate never is.


def test_abandoned_gate_alerts_once_it_stops_recovering():
    # Same job shape as a decline, but nothing green in ~6 weeks — the real 703.
    r = _run("cancelled", open_issues=[], jobs=_declined_gate_jobs(), last_green=41)
    assert r["threw"] is None, r
    assert len(r["created"]) == 1, r


def test_a_never_green_gated_workflow_alerts():
    # No successful run at all is at least as bad as a stale one; it must not read
    # as "recently healthy" just because the lookup came back empty.
    r = _run("cancelled", open_issues=[], jobs=_declined_gate_jobs(), last_green=None)
    assert r["threw"] is None, r
    assert len(r["created"]) == 1, r
    assert "never had a successful" in r["created"][0]["body"], r


def test_the_abandoned_gate_alert_says_it_needs_an_approval_not_a_debug_session():
    # The remedy differs from a failing job, so the issue must name the shape.
    # Nobody needs to debug 703; somebody needs to approve it or move it off the
    # gate. An alert that reads like a code fault sends the reader to the wrong
    # place, which is most of what this fix is for.
    r = _run("cancelled", open_issues=[], jobs=_declined_gate_jobs(), last_green=41)
    # Assert before indexing: this module's runner catches AssertionError only, so a
    # bare `[0]` on an empty list raises IndexError and takes the whole suite down
    # with it — every test sorting after this one then silently never runs.
    assert len(r["created"]) == 1, r
    body = r["created"][0]["body"]
    assert "approval gate nobody answered" in body, body
    assert "not a debug session" in body, body


def test_the_suppression_boundary_holds_on_both_sides():
    # A threshold that only ever gets tested from one side is a threshold nobody
    # knows the position of.
    quiet = _run("cancelled", open_issues=[], jobs=_declined_gate_jobs(), last_green=20)
    assert quiet["created"] == [], quiet
    loud = _run("cancelled", open_issues=[], jobs=_declined_gate_jobs(), last_green=22)
    assert len(loud["created"]) == 1, loud


def test_an_unreadable_success_history_alerts_rather_than_suppressing():
    # Fail loud, never silent — the same stance the job-list catch already takes.
    # An unreadable history must not be able to buy a workflow permanent quiet.
    #
    # `success_runs_throw` breaks ONLY the success lookup. Making the whole runs
    # API throw would kill the poll first and never reach this code, so the test
    # would pass while exercising nothing.
    r = _run(
        "cancelled",
        open_issues=[],
        jobs=_declined_gate_jobs(),
        last_green=3,  # recent green — it would be SUPPRESSED if the lookup worked
        success_runs_throw=[WATCHED_NAME],
    )
    assert r["threw"] is None, r
    assert len(r["created"]) == 1, r
    assert "could not be read" in r["created"][0]["body"], r
    assert any("success history" in w for w in r["warnings"]), r


def test_the_success_lookup_is_never_spent_when_no_line_is_written():
    # The budget contract, at the boundary that actually bounds the cost. It is one
    # extra REST call against a 5,000/hr pool shared with every other agent, and the
    # sweep runs 48x a day — so what matters is that the lookup rides on WRITING A
    # LINE, which happens at most once per failing run, and never on a sweep that
    # writes nothing.
    #
    # This test used to assert the lookup was spent ONLY on the declined-gate
    # suppression path, which also forbade it on the path that needs it most: an
    # ordinary failing job, whose appended line carried no duration at all. See
    # `test_an_ordinary_job_failure_names_how_long_it_has_been_broken`. The
    # 47-of-48 sweeps that re-observe an already-recorded run are the real budget
    # exposure, and they are still free.
    green = _run("success", open_issues=[_alert_issue(7)])
    assert [c for c in green["listWorkflowRunsCalls"] if c["status"] == "success"] == [], green
    # Already recorded: `recordedRun` returns before the line is built, so the
    # lookup must not be paid. This is the case that repeats 47 times a day.
    recorded = _run("failure", open_issues=[_alert_issue(7, last_run=30116967112)])
    assert recorded["comments"] == [], recorded
    assert [
        c for c in recorded["listWorkflowRunsCalls"] if c["status"] == "success"
    ] == [], recorded


def test_an_ordinary_job_failure_names_how_long_it_has_been_broken():
    # The defect this set of tests was added for. A declined gate was told "it has
    # not succeeded in N days"; a genuinely failing JOB got a bare conclusion, so
    # the rolling issue accrued one near-identical line per day and a reader had to
    # recover the extent from the runs list — which serves a stale slice and
    # under-reports (L341, #1584).
    #
    # Measured cost of that omission: Conductor run 249 recorded ffcadmin's
    # Security Audit as 4 consecutive scheduled reds against a true 11, and the red
    # was an unpatched high-severity Next.js SSRF on a live public site. The number
    # understated by 7 days was the age of a security exposure.
    r = _run("failure", open_issues=[_alert_issue(7)], last_green=11)
    assert r["threw"] is None, r
    assert len(r["comments"]) == 1, r
    body = r["comments"][0]["body"]
    assert "11d ago" in body, body
    assert "last successful scheduled run" in body, body


def test_a_never_green_workflow_says_so_instead_of_printing_a_day_count():
    # `greenAge` returns `{days: Infinity, why: …}` when nothing has ever succeeded
    # on the scheduled lane. "Infinityd ago" would be worse than silence, so the
    # `why` sentence has to win — and it is the honest one, since a workflow that
    # has never passed on cron is a different finding from one that regressed.
    r = _run("failure", open_issues=[_alert_issue(7)], last_green=None)
    assert len(r["comments"]) == 1, r
    body = r["comments"][0]["body"]
    assert "never had a successful scheduled" in body, body
    assert "Infinity" not in body, body


def test_the_first_alert_body_also_carries_the_duration():
    # The opening alert is the one most likely to be read by a human, and it took
    # the same bare line as the appends. A workflow that has been red for weeks
    # before anything watched it (the canary case, #1533 — nine unalerted
    # failures) must say so in the issue that finally opens.
    r = _run("failure", open_issues=[], last_green=9)
    assert len(r["created"]) == 1, r
    body = r["created"][0]["body"]
    assert "9d ago" in body, body


def test_the_declined_gate_note_is_not_doubled_by_an_age_note():
    # The gate shape already states its own duration inside `gateNote`, in a
    # sentence tuned to it ("needs an approval or a gate change, not a debug
    # session"). Appending the generic age note too would print the same fact
    # twice in one line and bury the remedy.
    r = _run(
        "cancelled", open_issues=[_alert_issue(7)], jobs=_declined_gate_jobs(), last_green=41
    )
    assert len(r["comments"]) == 1, r
    body = r["comments"][0]["body"]
    assert "approval gate nobody answered" in body, body
    assert "last successful scheduled run" not in body, body


def test_neither_failure_shape_pays_for_the_success_lookup_twice():
    # Budget: each shape needs the success history for exactly one reason, so each
    # must ask exactly once. The gate path asks to decide whether its suppression
    # still holds and then states the duration itself; the ordinary path asks only
    # to build the age note. Two calls in one sweep would be a refactor paying
    # twice for one fact.
    #
    # This replaces a test that asserted the line builder REUSED the gate path's
    # lookup. It could not fail: on the gate path `gateNote` is set, so the builder
    # returns before `greenAge`, and the "reuse" was unreachable. Dropping the
    # reuse flipped no test, which is how the dead code was found — a guard whose
    # mutation changes nothing is measuring nothing.
    gate = _run(
        "cancelled", open_issues=[_alert_issue(7)], jobs=_declined_gate_jobs(), last_green=41
    )
    assert len([c for c in gate["listWorkflowRunsCalls"] if c["status"] == "success"]) == 1, gate
    job = _run("failure", open_issues=[_alert_issue(7)], last_green=11)
    assert len([c for c in job["listWorkflowRunsCalls"] if c["status"] == "success"]) == 1, job


def test_the_success_lookup_is_scoped_like_the_poll():
    r = _run("cancelled", open_issues=[], jobs=_declined_gate_jobs(), last_green=41)
    calls = [c for c in r["listWorkflowRunsCalls"] if c["status"] == "success"]
    assert len(calls) == 1, r
    assert calls[0]["branch"] == "main", calls
    # NOT `== 1` (#1447): the success probe decides whether a declined-gate
    # suppression still holds, so a stale page here silences a real outage
    # rather than inventing one. Same contract as the poll's — more than one.
    assert calls[0]["per_page"] > 1, calls


def test_a_real_job_failure_still_alerts_the_negative_control():
    # Run 29826157099: post-cutover-smoke genuinely failed. This MUST still alert —
    # a discriminator that suppresses this one has broken the whole workflow.
    r = _run(
        "failure",
        open_issues=[],
        jobs=[
            {"name": "post-cutover-smoke", "conclusion": "failure"},
            {"name": "notify", "conclusion": "cancelled"},
        ],
    )
    assert r["threw"] is None, r
    assert len(r["created"]) == 1, r


def test_unreadable_job_list_alerts_anyway():
    # Fail loud, never silent: if the jobs API is unavailable we must not swallow
    # a possible outage — that is the exact failure mode #832 exists to end.
    r = _run("failure", open_issues=[], jobs_throw=True)
    assert r["threw"] is None, r
    assert len(r["created"]) == 1, r
    assert any("Could not read jobs" in w for w in r["warnings"]), r


def test_empty_job_list_alerts_anyway():
    # Zero jobs is the 726-incident shape (cancelled before reaching a runner):
    # there is no evidence of a decline, so it stays reportable.
    r = _run("cancelled", open_issues=[], jobs=[])
    assert r["threw"] is None, r
    assert len(r["created"]) == 1, r


def test_gate_check_is_skipped_on_the_success_path():
    # A green run needs no classification — don't spend the call.
    r = _run("success", open_issues=[_alert_issue(7)])
    assert r["threw"] is None, r
    assert r["listJobsCalls"] == [], r
    assert r["updates"] == [{"issue_number": 7, "state": "closed"}], r


def test_gate_check_reads_only_the_latest_attempt_of_this_run():
    r = _run("failure", open_issues=[])
    assert len(r["listJobsCalls"]) == 1, r
    call = r["listJobsCalls"][0]
    assert call["run_id"] == 30116967112, call
    # `filter: latest` — a re-run's earlier failed attempt must not keep the alert
    # alive after a successful retry.
    assert call["filter"] == "latest", call


def test_benign_conclusions_do_not_even_check_jobs():
    for conclusion in ("skipped", "neutral"):
        r = _run(conclusion, open_issues=[])
        assert r["listJobsCalls"] == [], (conclusion, r)


def test_alert_body_states_the_observation_without_diagnosing_a_cause():
    # "all jobs cancelled" has at least two causes (declined gate, cancel-in-progress
    # supersession); the issue must report what was seen, not guess why.
    r = _run("cancelled", open_issues=[], jobs=[])
    body = r["created"][0]["body"]
    assert "what was observed" in body, body
    assert "usually means" not in body, body


# --- branch scoping --------------------------------------------------------


def test_the_run_query_is_scoped_to_completed_default_branch_runs():
    # The poll asks the API for exactly the run the state machine models: the
    # latest COMPLETED run on the default branch. Anything looser would feed it
    # in-progress runs (conclusion null) or another branch's red.
    r = _run("failure", open_issues=[])
    # Filter to the POLL's calls rather than keying a dict by `workflow_id`: the
    # `success`-status probe behind the age note queries the SAME workflow_id, so a
    # dict collapses two different questions onto one entry and this loop would
    # then assert the poll's contract against the probe's query. The probe has its
    # own test (`test_the_success_lookup_is_scoped_like_the_poll`), which already
    # filters this way.
    calls = {
        c["workflow_id"]: c
        for c in r["listWorkflowRunsCalls"]
        if c["status"] == "completed"
    }
    assert calls, r
    for call in calls.values():
        assert call["branch"] == "main", call
        assert call["status"] == "completed", call
        # NOT `== 1` (#1447). With a single element there is no sibling to
        # disagree with the head, so a stale page cannot be falsified by
        # anything inside the response. The contract is "more than one", not
        # one particular number — pinning 5 here would make tuning the width
        # a test edit rather than a decision.
        assert call["per_page"] > 1, call


def test_failure_on_a_feature_branch_is_ignored():
    # A red run on someone's PR branch is not a fleet alert. The API filter should
    # already exclude it; this guards the in-script check that backs it up.
    r = _run("failure", open_issues=[], head_branch="claude/some-branch")
    assert r["threw"] is None, r
    assert r["created"] == [], r
    assert r["comments"] == [], r
    assert r["updates"] == [], r
    assert r["listForRepoCalls"] == [], r  # bails before spending an API call


def test_success_on_a_feature_branch_does_not_close_the_alert():
    r = _run("success", open_issues=[_alert_issue(7)], head_branch="claude/some-branch")
    assert r["threw"] is None, r
    assert r["updates"] == [], r
    assert r["comments"] == [], r


def test_a_workflow_with_no_completed_run_is_a_quiet_noop():
    # A brand-new workflow that has never run on the default branch is not broken.
    r = _run("failure", open_issues=[], name="__no_such_watched_workflow__")
    assert r["threw"] is None, r
    assert r["failed"] is None, r
    assert r["created"] == [], r
    assert r["listForRepoCalls"] == [], r


def test_an_unreadable_run_list_warns_rather_than_reading_as_green():
    # Nothing can be upserted without a run, but a workflow whose runs cannot be
    # read must not pass as healthy in silence.
    r = _run("failure", open_issues=[], runs_throw=[WATCHED_NAME])
    assert r["threw"] is None, r
    assert r["created"] == [], r
    assert r["updates"] == [], r
    assert any("Could not read runs" in w for w in r["warnings"]), r


# --- one rolling issue per watched workflow --------------------------------


def test_success_of_a_different_watched_workflow_does_not_close_the_alert():
    # The defect this keying exists to prevent: 739's weekly green run must not
    # clear 726's still-broken daily alert.
    r = _run("success", open_issues=[_alert_issue(7)], name=OTHER_WATCHED_NAME)
    assert r["threw"] is None, r
    assert r["updates"] == [], r  # 726's alert stays open
    assert r["comments"] == [], r


def test_success_closes_only_its_own_workflows_alert():
    r = _run(
        "success",
        open_issues=[_alert_issue(7, marker=OTHER_MARKER), _alert_issue(9)],
        name=OTHER_WATCHED_NAME,
    )
    assert r["threw"] is None, r
    assert r["updates"] == [{"issue_number": 7, "state": "closed"}], r
    assert [c["issue_number"] for c in r["comments"]] == [7], r


def test_a_second_workflow_failing_opens_its_own_issue():
    r = _run("failure", open_issues=[_alert_issue(7)], name=OTHER_WATCHED_NAME)
    assert r["threw"] is None, r
    assert len(r["created"]) == 1, r  # not a comment on 726's issue
    assert OTHER_MARKER in r["created"][0]["body"], r
    assert r["comments"] == [], r


def test_the_marker_keys_on_the_workflow_name_not_the_run_display_name():
    # Poll-specific hazard: `workflow_runs[].name` is the rendered `run-name:`,
    # which changes per run for several watched workflows. Keying on it would
    # open a brand-new issue every failure and never close any of them.
    r = _run("failure", open_issues=[])
    body = r["created"][0]["body"]
    assert MARKER in body, body
    assert RUN_DISPLAY_NAME not in body, body
    assert RUN_DISPLAY_NAME not in r["created"][0]["title"], r["created"][0]


# --- watch-list resolution -------------------------------------------------


def test_watch_list_is_resolved_past_the_first_page_of_workflows():
    # THE #843 TRUNCATION. The repo has >100 workflows and `per_page` caps at 100;
    # a single unpaginated page silently drops the tail, and a watched workflow in
    # that tail becomes permanently invisible with no error.
    r = _run("failure", open_issues=[], filler_workflows=104)
    assert r["threw"] is None, r
    assert r["failed"] is None, f"watched names must resolve past page 1: {r['failed']}"
    assert len(r["created"]) == 1, r
    assert len(r["listRepoWorkflowsCalls"]) >= 2, r  # it actually paged
    assert all(c["per_page"] == 100 for c in r["listRepoWorkflowsCalls"]), r


def test_a_watched_name_matching_no_workflow_fails_loudly():
    # A renamed workflow must not become invisible — this alerter's own failure
    # mode. Silence is the bug; a red run is the fix.
    watched = _watched() + ["999. Repo - Renamed Away [GH]"]
    r = _run("failure", open_issues=[], watched=watched, registered=_watched())
    assert r["threw"] is None, r
    assert r["failed"] is not None, "an unresolvable watched name must fail the run"
    assert "999. Repo - Renamed Away [GH]" in r["failed"], r["failed"]


def test_an_unresolvable_name_does_not_suppress_the_other_alerts():
    # One bad entry must not disable alerting for every good one — the failure is
    # reported after the sweep, not instead of it.
    watched = _watched() + ["999. Repo - Renamed Away [GH]"]
    r = _run("failure", open_issues=[], watched=watched, registered=_watched())
    assert len(r["created"]) == 1, r
    assert MARKER in r["created"][0]["body"], r


# --- isolation from the retired 732 ----------------------------------------


def test_a_legacy_732_rolling_issue_is_never_matched_or_closed():
    # 732 is deleted and never produced a run, so no such issue exists today —
    # but 740 must still refuse to adopt or close one if it ever appears.
    r = _run("failure", open_issues=[_alert_issue(7, marker=LEGACY_GOOGLE_MARKER)])
    assert r["threw"] is None, r
    assert len(r["created"]) == 1, r
    assert r["comments"] == [], r

    r2 = _run("success", open_issues=[_alert_issue(7, marker=LEGACY_GOOGLE_MARKER)])
    assert r2["threw"] is None, r2
    assert r2["updates"] == [], r2
    assert r2["comments"] == [], r2


def test_unmarked_open_agentic_os_bug_issue_is_not_treated_as_the_alert():
    # The backlog is full of open agentic-os,bug issues; only the marked one is
    # the rolling alert.
    r = _run("failure", open_issues=[_alert_issue(7, marker=None)])
    assert r["threw"] is None, r
    assert len(r["created"]) == 1, r
    assert r["comments"] == [], r


def test_marker_and_labels_do_not_reuse_the_retired_732_identifiers():
    script = step_github_script(WORKFLOW, JOB, STEP)
    assert MARKER_PREFIX in script, "marker literal drifted from the test"
    assert LEGACY_GOOGLE_MARKER not in script, "740 must not reuse 732's marker"
    assert "'agentic-os', 'bug'" in script, script
    assert "google-api" not in script, "740 must use its own labels"


def test_open_issue_query_is_scoped_to_open_state_and_alert_labels():
    r = _run("failure", open_issues=[])
    assert r["threw"] is None, r
    assert len(r["listForRepoCalls"]) == 1, r
    call = r["listForRepoCalls"][0]
    assert call["state"] == "open", call
    assert call["labels"] == "agentic-os,bug", call
    # `agentic-os,bug` is broad and the backlog is long: page at the max and put
    # the most recently touched issues first, so a live alert cannot fall off
    # page 1 and get duplicated.
    assert call["per_page"] == 100, call
    assert call["sort"] == "updated", call
    assert call["direction"] == "desc", call


def test_the_alert_lookup_pages_past_the_first_hundred_open_issues():
    # `agentic-os,bug` is broad and the backlog is long. Sorting by `updated` used to
    # be the whole defence, on the theory that a live alert is touched constantly —
    # but now that a re-observed run is NOT re-commented, a weekly workflow's alert is
    # touched only when a new failing run appears and can sink past page 1. Reading
    # one page would then open a duplicate, or miss the close on recovery.
    filler = [{"number": 1000 + i, "body": "unrelated agentic-os bug\n"} for i in range(120)]
    target = _alert_issue(7)
    r = _run("failure", open_issues=filler + [target])
    assert r["threw"] is None, r
    assert r["created"] == [], f"paged past page 1 and still opened a duplicate: {r}"
    assert len(r["comments"]) == 1, r
    assert r["comments"][0]["issue_number"] == 7, r
    assert len(r["listForRepoCalls"]) == 2, r  # 100 + 21, stops on the short page
    assert [c["page"] for c in r["listForRepoCalls"]] == [1, 2], r


def test_a_recovery_also_finds_an_alert_past_the_first_page():
    # The close half has the same exposure: a missed lookup leaves a stale alert open
    # forever, claiming a workflow is broken after it recovered.
    filler = [{"number": 1000 + i, "body": "unrelated agentic-os bug\n"} for i in range(120)]
    r = _run("success", open_issues=filler + [_alert_issue(7, last_run=30116967112)])
    assert r["threw"] is None, r
    assert _closes(r) == [{"issue_number": 7, "state": "closed"}], r


# --- YAML-level contract guards (no node needed) ---------------------------


def _all_workflow_names() -> dict:
    names = {}
    for path in sorted(WORKFLOWS.glob("*.yml")):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("name"):
            names[data["name"]] = path.name
    return names


def test_every_watched_name_matches_a_real_workflow_name():
    # The silent-failure mode this whole workflow exists to prevent: a watch-list
    # entry that matches no `name:` resolves to nothing. The script fails loudly at
    # run time; this catches it at PR time instead.
    known = _all_workflow_names()
    for name in _watched():
        assert name in known, f"watched name has no matching workflow name: {name!r}"


def test_watched_workflows_are_actually_scheduled():
    # Load-bearing for the POLL shape (#843): "the latest run" of a dispatch-only
    # workflow is whatever a human last ran by hand — a stale red would alert
    # forever, a stale green would mean nothing.
    known = _all_workflow_names()
    for name in _watched():
        wf = load_workflow(known[name])
        on = wf.get("on", wf.get(True, {}))
        assert "schedule" in on, f"{name} is not scheduled; 740 polls cron-driven workflows"


# Scheduled workflows this alerter deliberately does NOT watch, with the reason.
# Anything scheduled and absent from both this map and the watch list fails the
# test below — a new cron must not join the fleet unnoticed, which is #832 all
# over again. 741 proved the risk: it landed on `main` while PR #833 was open and
# would have shipped as a day-one blind spot if the merge hadn't surfaced it.
#
# EMPTY ON PURPOSE (#932), and the emptiness is not the point — the forcing function is.
# It held five names on a "not hub plumbing (#832 scope)" rationale, which described the
# ticket 740 was built for rather than anything about those workflows. 228 then failed four
# consecutive scheduled runs unalerted (#912), inside that exclusion. The reason a map entry
# is allowed to exist is "this cron cannot be polled" (see 501's shape), never "this cron is
# someone else's lane"; keep the map so the next new cron still has to choose, and read a
# rationale that names a ticket's scope as a smell.
DELIBERATELY_UNWATCHED: dict[str, str] = {}


def test_every_scheduled_workflow_is_watched_or_explicitly_excluded():
    # Turns silent coverage drift into a build failure with a forced decision:
    # add the new cron to the watch list, or record why it is out of scope.
    watched = set(_watched())
    self_name = load_workflow(WORKFLOW)["name"]
    for name, path in _all_workflow_names().items():
        wf = load_workflow(path)
        on = wf.get("on", wf.get(True, {}))
        if not isinstance(on, dict) or "schedule" not in on:
            continue
        if name == self_name:
            continue  # a terminal alerter cannot watch itself; see #752
        assert name in watched or name in DELIBERATELY_UNWATCHED, (
            f"{name} is scheduled but unwatched: add it to 740's WATCHED_WORKFLOWS, "
            f"or to DELIBERATELY_UNWATCHED with a reason"
        )


def test_the_incident_workflows_from_832_are_watched():
    watched = _watched()
    for required in (
        "726. Repo - Rulesets + Settings Drift Audit [Org]",
        "734. Repo - Stale Waiting-Run Janitor [Repo]",
        "738. Repo - Fleet Smoke Engine Drift Audit [Org]",
    ):
        assert required in watched, f"{required} must stay watched (#832)"


def test_the_credentialed_lanes_from_932_are_watched():
    # These five were excluded on a scope rationale, and the exclusion is what let 228 fail
    # every scheduled run from 07-27 to 07-30 with nobody told (#912). A future scope trim has
    # to argue with this test rather than quietly re-add a name to DELIBERATELY_UNWATCHED.
    watched = _watched()
    for required in (
        "209. WHMCS - Tickets Triage (Open/Customer-Reply) [WHMCS]",
        "210. WHMCS - Orders Triage (Pending/Fraud/Active) [WHMCS]",
        "225. WHMCS - Domain Order URL Verify [WHMCS]",
        "228. WHMCS - Fraud Review (FraudLabs Pro) [FRAUDLABS+WHMCS]",
        "320. Azure - Key Vault Secret Inventory (audit) [MS]",
    ):
        assert required in watched, f"{required} must stay watched (#932)"


def test_the_only_unwatched_scheduled_workflow_is_the_alerter_itself():
    # The complement of the two tests above, stated once as a whole-fleet property so it
    # survives someone rewriting either list: after #932, every `schedule:` in the tree is
    # watched except 740, and 740 is excluded for a structural reason (self-watch loops),
    # not a scope one. This is the assertion that goes red if a new cron lands unwatched
    # AND its author records a rationale in DELIBERATELY_UNWATCHED to silence the forcing
    # function above — the escape hatch that made #912's four silent days possible.
    watched = set(_watched())
    self_name = load_workflow(WORKFLOW)["name"]
    unwatched = []
    for name, path in _all_workflow_names().items():
        wf = load_workflow(path)
        on = wf.get("on", wf.get(True, {}))
        if not isinstance(on, dict) or "schedule" not in on:
            continue
        if name not in watched:
            unwatched.append(name)
    unwatched.sort()
    assert unwatched == [self_name], (
        f"expected 740 alone to be unwatched, got {unwatched}. A scheduled workflow may only "
        f"be left unwatched when polling it is unsound, and that case needs its own reasoning "
        f"here — not a DELIBERATELY_UNWATCHED entry."
    )


def test_the_google_lane_absorbed_from_732_is_watched():
    # 732 is retired into 740; its scheduled workflows must not be dropped on the
    # way across. 501 is deliberately not here — dispatch/`workflow_call` only.
    watched = _watched()
    assert "502. Google - Analytics Report (GA4 -> JSON) [GOOGLE]" in watched, watched
    assert "504. Google - GTM Container Backups (weekly export) [GOOGLE]" in watched, watched
    assert not any(n.startswith("501.") for n in watched), (
        "501 is dispatch/workflow_call only — polling its latest run reports whatever "
        "a human last triggered, so it must not be watched"
    )


def test_the_watch_list_has_no_duplicates():
    watched = _watched()
    assert len(watched) == len(set(watched)), watched


def test_740_does_not_watch_itself():
    wf = load_workflow(WORKFLOW)
    assert wf["name"] not in _watched(), "self-watching would loop"


def test_triggers_are_schedule_plus_dispatch_only():
    # The whole point of #843: `workflow_run` never fired in this repo, and an
    # alerter that cannot be run on demand cannot be proven to work.
    wf = load_workflow(WORKFLOW)
    on = wf.get("on", wf.get(True, {}))
    assert sorted(on) == ["schedule", "workflow_dispatch"], on
    crons = [e["cron"] for e in on["schedule"]]
    assert crons, on


def _cron_minutes(expr: str) -> set:
    """Every minute of the hour a cron expression's minute field fires on.

    Covers the syntaxes cron accepts: `*`, `a`, `a,b`, `a-b`, `*/n`, `a-b/n`, and
    Vixie's `a/n` (= `a-59/n`). The first cut of this parser matched literal digits
    only, which read `*/3` — a schedule that fires on :09, colliding head-on with
    the poll — as "no minutes at all" (caught in review on PR #846). Anything it
    cannot parse raises rather than returning an empty set, because silently
    understanding nothing is exactly how a collision guard stops guarding.
    """
    field = expr.split()[0]
    out = set()
    for part in field.split(","):
        step = 1
        has_step = "/" in part
        if has_step:
            part, _, raw_step = part.partition("/")
            if not raw_step.isdigit() or int(raw_step) == 0:
                raise ValueError(f"unparsable cron step in {expr!r}")
            step = int(raw_step)
        if part == "*":
            lo, hi = 0, 59
        elif "-" in part:
            lo_s, _, hi_s = part.partition("-")
            if not (lo_s.isdigit() and hi_s.isdigit()):
                raise ValueError(f"unparsable cron range in {expr!r}")
            lo, hi = int(lo_s), int(hi_s)
        elif part.isdigit():
            # A bare literal FOLLOWED BY A STEP is Vixie's `a/n` shorthand for
            # `a-59/n`. The trigger is the presence of the `/`, not the step's
            # value: `9/1` means every minute from :09 to :59, so keying off
            # `step > 1` would collapse it to just {9} (caught in review on #846).
            lo = int(part)
            hi = 59 if has_step else lo
        else:
            raise ValueError(f"unparsable cron minute field in {expr!r}")
        if not (0 <= lo <= hi <= 59):
            raise ValueError(f"cron minute out of range in {expr!r}")
        out |= set(range(lo, hi + 1, step))
    return out


def test_the_cron_minute_parser_understands_steps_and_ranges():
    # The collision guard below is only as good as this parser.
    assert _cron_minutes("9,39 * * * *") == {9, 39}
    assert _cron_minutes("*/30 * * * *") == {0, 30}
    assert 9 in _cron_minutes("*/3 * * * *")  # the case the literal-only parser missed
    assert 9 in _cron_minutes("5-15 * * * *")
    assert _cron_minutes("10-20/5 * * * *") == {10, 15, 20}
    assert _cron_minutes("* * * * *") == set(range(60))
    assert _cron_minutes("9/20 * * * *") == {9, 29, 49}
    # `a/1` is `a-59/1`, NOT the single minute `a` — the `/` is what makes it a
    # range, so a step of 1 must still expand to the rest of the hour.
    assert _cron_minutes("9/1 * * * *") == set(range(9, 60))
    assert _cron_minutes("9 * * * *") == {9}  # ... while a bare literal stays one minute
    for bad in ("x * * * *", "1-y * * * *", "*/0 * * * *", "70 * * * *"):
        try:
            _cron_minutes(bad)
        except ValueError:
            continue
        raise AssertionError(f"{bad!r} must raise, not parse to a silent empty set")


def test_the_poll_declares_literal_minutes_not_a_wildcard():
    # Keep 740's OWN cron strict: a stepped or wildcard expression here would
    # spread the sweep across slots the staggering is meant to keep clear, and
    # would make the collision guard below far blunter than it needs to be.
    wf = load_workflow(WORKFLOW)
    for e in wf.get("on", wf.get(True, {}))["schedule"]:
        field = e["cron"].split()[0]
        assert all(p.isdigit() for p in field.split(",")), (
            f"740's own cron must name concrete minutes, not a wildcard/stepped "
            f"expression: {e['cron']!r}"
        )


def test_the_poll_cron_collides_with_no_other_hub_schedule():
    # Two crons in the same minute slot contend for the same runner burst; the
    # hub deliberately staggers them.
    minutes = _cron_minutes
    wf = load_workflow(WORKFLOW)
    mine = set()
    for e in wf.get("on", wf.get(True, {}))["schedule"]:
        mine |= minutes(e["cron"])
    assert mine, "the poll must declare a concrete minute, not '*'"
    for path in sorted(WORKFLOWS.glob("*.yml")):
        if path.name == WORKFLOW:
            continue
        wf = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(wf, dict):
            continue
        on = wf.get("on", wf.get(True, {}))
        if not isinstance(on, dict) or "schedule" not in on:
            continue
        for e in on["schedule"]:
            clash = mine & minutes(e["cron"])
            assert not clash, f"{path.name} already uses minute slot(s) {clash}"


def test_no_workflow_run_trigger_remains_anywhere_in_the_repo():
    # Acceptance criterion of #843: the event is unusable in this repo, so no
    # workflow may depend on it until the platform-side cause is resolved.
    offenders = []
    for path in sorted(WORKFLOWS.glob("*.yml")):
        wf = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(wf, dict):
            continue
        on = wf.get("on", wf.get(True, {}))
        if isinstance(on, dict) and "workflow_run" in on:
            offenders.append(path.name)
        elif isinstance(on, list) and "workflow_run" in on:
            offenders.append(path.name)
    assert not offenders, (
        f"`workflow_run` has never fired in this repo (#843); these workflows would "
        f"be silently dead: {offenders}"
    )


def test_732_is_retired():
    assert not (WORKFLOWS / "732-google-workflow-failure-alert.yml").exists()
    here = pathlib.Path(__file__).resolve().parent
    assert not (here / "test_732_google_failure_alert.py").exists()


def test_permissions_are_issue_write_read_only_actions():
    wf = load_workflow(WORKFLOW)
    perms = wf.get("permissions", {})
    assert perms.get("issues") == "write", perms
    assert perms.get("contents") == "read", perms
    # `actions: read` covers both halves of the poll: enumerating workflows/runs
    # and reading a run's job list for the gate discriminator.
    assert perms.get("actions") == "read", perms


def test_alerter_is_ungated_and_uses_the_ambient_token_only():
    # It must never be blocked by the gate it is watching, and must not need a PAT.
    wf = load_workflow(WORKFLOW)
    job = wf["jobs"][JOB]
    assert "environment" not in job, job
    raw = (WORKFLOWS / WORKFLOW).read_text(encoding="utf-8")
    assert "CBM_TOKEN" not in raw, "740 must use the ambient GITHUB_TOKEN only"


def test_sweeps_never_overlap_and_are_never_cancelled_mid_flight():
    # A half-finished sweep leaves the workflows it never reached unalerted, so
    # the newer run must queue behind the older one rather than kill it.
    wf = load_workflow(WORKFLOW)
    conc = wf.get("concurrency", {})
    assert conc.get("group"), conc
    assert conc.get("cancel-in-progress") is False, conc


def test_step_is_the_only_writer_and_never_touches_gates():
    script = step_github_script(WORKFLOW, JOB, STEP)
    for forbidden in ("pending_deployments", "reviewCustomProtectionRule", "approve"):
        assert forbidden not in script, f"alert must not touch gate approvals: {forbidden}"
    step = _step()
    assert "github-script" in step.get("uses", ""), step


# --- the alert lookup must never select a pull request (#980) -------------
#
# `issues.listForRepo` returns pull requests as well as issues, and the success
# branch CLOSES whatever the lookup selects — so a PR carrying a marker would be
# closed by a scheduled sweep, with a comment claiming a recovery it had nothing
# to do with. The `agentic-os,bug` label narrowing does not help: PRs carry
# labels too. And the marker is an HTML comment, invisible in a rendered PR
# body, so a PR can carry it without its author ever seeing it — a lessons PR
# quoting this file's marker format is the ordinary path.


def _alert_pr(number=5, **kw):
    """A PULL REQUEST carrying the alert marker, as listForRepo returns it."""
    return {**_alert_issue(number, **kw), "pull_request": {"url": "https://api…/pulls/5"}}


def test_a_recovery_never_closes_a_pull_request_carrying_the_marker():
    r = _run("success", open_issues=[_alert_pr(5)])
    assert r["threw"] is None, r
    assert _closes(r) == [], r  # the PR is NOT closed
    assert r["comments"] == [], r  # and gets no "Recovered" comment


def test_a_failure_never_appends_to_a_pull_request_carrying_the_marker():
    r = _run("failure", open_issues=[_alert_pr(5)])
    assert r["threw"] is None, r
    assert [c["issue_number"] for c in r["comments"]] == [], r
    # the PR is not the alert, so the real rolling alert is still opened
    assert len(r["created"]) == 1, r


def test_the_alert_is_found_when_a_marked_pull_request_is_listed_first():
    r = _run("success", open_issues=[_alert_pr(5), _alert_issue(9)])
    assert r["threw"] is None, r
    assert _closes(r) == [{"issue_number": 9, "state": "closed"}], r
    assert [c["issue_number"] for c in r["comments"]] == [9], r

# --- the sweep is no longer hub-only (#1296) -------------------------------
#
# Until 2026-09-12 the target was `context.repo`, so every scheduled workflow in
# every satellite repo failed silently forever. The measured cost: the canonical
# template's daily Security Audit was red for eleven days reporting two critical
# unauthenticated-RCE advisories, and produced no notification of any kind
# (#1295). Nothing was broken; nothing was watching.
#
# These guards exist because the obvious multi-repo test does NOT test anything:
# the shim used to ignore `owner`/`repo` entirely, so a script that swept the hub
# four times would have passed a "four repos are watched" assertion. The fixtures
# below are served PER REPO and every mocked call records which repo it was asked
# about, so "it actually read the satellite" is an assertion rather than a hope.

HUB = "FreeForCharity/FFC-Cloudflare-Automation"
SPT = "FreeForCharity/FFC-IN-FFC_Single_Page_Template"
FOT = "FreeForCharity/FFC-IN-Footer_Only_Template"
SATELLITE_WF = "Security Audit"
# The four repos #1296 names as the starting cohort.
CORE_SATELLITES = [
    "FreeForCharity/FFC-IN-FFC_Single_Page_Template",
    "FreeForCharity/FFC-IN-Footer_Only_Template",
    "FreeForCharity/FFC-IN-ffcadmin.org",
    "FreeForCharity/FFC-IN-freeforcharity.org",
]
# The fifth, added by #1533. Kept separate from CORE_SATELLITES on purpose: it is
# not part of #1296's cohort, and the reason it was missing is that the cohort was
# enumerated by the `FFC-IN-` prefix while canary is `FFC-EX-`.
CANARY = "FreeForCharity/FFC-EX-canary"


def _satellites() -> list:
    """The shipped satellite list, read out of the step's `env:` block."""
    raw = _step()["env"].get("WATCHED_SATELLITE_WORKFLOWS", "")
    return [line.strip() for line in raw.split("\n") if line.strip()]


def _sat_marker(slug, name=SATELLITE_WF):
    """The repo-qualified marker an off-hub alert must carry."""
    return f"{MARKER_PREFIX}{slug}:{name} -->"


def _run_multi(
    repos,
    *,
    hub_watched=(WATCHED_NAME,),
    satellites=None,
    open_issues=None,
    jobs=None,
    dry_run=False,
    default_branches=None,
    workflows_throw=(),
    repos_get_throw=(),
    max_new_alerts=None,
    head_branches=None,
):
    """Drive one sweep across several repos.

    `repos` maps `owner/repo` -> {workflow name: conclusion or None}. `None`
    means the workflow exists but has no completed run. The hub's own watch list
    is `hub_watched`; a hub entry with no conclusion contributes nothing, which
    keeps each assertion about the satellite under test.

    `satellites` overrides the generated `owner/repo :: name` lines, for the
    malformed-input cases. `head_branches` maps a slug to the branch its run
    reports, so "the satellite's default branch is not the hub's" is expressible.
    """
    script = step_github_script(WORKFLOW, JOB, STEP)
    context = {
        "repo": {"owner": "FreeForCharity", "repo": "FFC-Cloudflare-Automation"},
        "payload": {"repository": {"default_branch": "main"}},
    }
    default_branches = dict(default_branches or {})
    head_branches = dict(head_branches or {})

    workflows_by_repo = {}
    runs_by_repo = {}
    next_id = 100
    next_run_id = 500000
    for slug, entries in repos.items():
        owner_, repo_ = slug.split("/", 1)
        workflows_by_repo.setdefault(slug, [])
        runs_by_repo.setdefault(slug, {})
        for wf_name, conclusion in entries.items():
            wf_id = next_id
            next_id += 1
            workflows_by_repo[slug].append({"id": wf_id, "name": wf_name})
            if conclusion is None:
                continue
            next_run_id += 1
            runs_by_repo[slug][str(wf_id)] = [
                {
                    "id": next_run_id,
                    "name": RUN_DISPLAY_NAME,
                    "conclusion": conclusion,
                    "run_number": 7,
                    "head_branch": head_branches.get(
                        slug, default_branches.get(slug, "main")
                    ),
                    "html_url": f"https://github.com/{slug}/actions/runs/{next_run_id}",
                }
            ]
    # The hub is always swept, so it must be resolvable even when a caller only
    # cares about satellites — an unresolved hub name would fail the run instead.
    workflows_by_repo.setdefault(HUB, [])
    for wf_name in hub_watched:
        if not any(w["name"] == wf_name for w in workflows_by_repo[HUB]):
            workflows_by_repo[HUB].append({"id": next_id, "name": wf_name})
            next_id += 1

    if satellites is None:
        satellites = [
            f"{slug} :: {wf_name}"
            for slug, entries in repos.items()
            if slug != HUB
            for wf_name in entries
        ]

    overrides = {
        "WATCHED_WORKFLOWS": "\n".join(hub_watched),
        "WATCHED_SATELLITE_WORKFLOWS": "\n".join(satellites),
    }
    if dry_run:
        overrides["DRY_RUN"] = "true"
    if max_new_alerts is not None:
        overrides["MAX_NEW_ALERTS_PER_RUN"] = str(max_new_alerts)
    env = child_env(pathlib.Path(NODE).parent, **overrides)

    with tempfile.TemporaryDirectory() as td:
        tdp = pathlib.Path(td)

        def _write(name, payload):
            p = tdp / name
            p.write_text(json.dumps(payload), encoding="utf-8")
            return str(p)

        (tdp / "script.js").write_text(script, encoding="utf-8")
        env["TEST_SCRIPT_FILE"] = str(tdp / "script.js")
        env["TEST_CONTEXT_FILE"] = _write("context.json", context)
        env["TEST_OPEN_ISSUES_FILE"] = _write("open.json", open_issues or [])
        env["TEST_RUN_JOBS_FILE"] = _write(
            "jobs.json", jobs if jobs is not None else [{"name": "audit", "conclusion": "failure"}]
        )
        env["TEST_REPO_WORKFLOWS_BY_REPO_FILE"] = _write("wf.json", workflows_by_repo)
        env["TEST_WORKFLOW_RUNS_BY_REPO_FILE"] = _write("runs.json", runs_by_repo)
        env["TEST_DEFAULT_BRANCHES_FILE"] = _write("branches.json", default_branches)
        env["TEST_REPO_WORKFLOWS_THROW"] = json.dumps(list(workflows_throw))
        env["TEST_REPOS_GET_THROW"] = json.dumps(list(repos_get_throw))
        proc = subprocess.run(
            [NODE, str(HARNESS)],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )
    if proc.returncode != 0:
        raise AssertionError(f"harness crashed: {proc.stderr}")
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _summary(result):
    hits = [n for n in result["notices"] if n.startswith("740 sweep:")]
    assert len(hits) == 1, f"exactly one sweep summary expected: {result['notices']}"
    return hits[0]


def test_a_satellite_failure_opens_an_alert_in_the_hub():
    r = _run_multi({SPT: {SATELLITE_WF: "failure"}})
    assert r["threw"] is None, r
    assert r["failed"] is None, r
    assert len(r["created"]) == 1, r
    issue = r["created"][0]
    # The alert lives in the hub, not in the repo that failed: one place to read.
    assert issue["repo"] == HUB, issue
    assert _sat_marker(SPT) in issue["body"], issue
    assert SPT in issue["title"] and SATELLITE_WF in issue["title"], issue
    # An alert read from a notification shows the LINE, not the title, so the
    # failing repo has to be named there too.
    assert SPT in issue["body"], issue


def test_the_sweep_actually_reads_the_satellite_repo():
    # The polarity guard for every other test in this section: a script that
    # ignored owner/repo and swept the hub twice would satisfy "two alerts",
    # but cannot satisfy this.
    r = _run_multi({SPT: {SATELLITE_WF: "failure"}})
    assert SPT in {c["repo"] for c in r["listRepoWorkflowsCalls"]}, r["listRepoWorkflowsCalls"]
    assert SPT in {c["repo"] for c in r["listWorkflowRunsCalls"]}, r["listWorkflowRunsCalls"]
    assert SPT in {c["repo"] for c in r["listJobsCalls"]}, r["listJobsCalls"]
    # …and the issue writes still go to the hub, never to the satellite.
    assert {c["repo"] for c in r["listForRepoCalls"]} == {HUB}, r["listForRepoCalls"]


def test_two_repos_failing_the_same_workflow_name_get_two_distinct_alerts():
    # `Security Audit` is the name of a different workflow in each repo. An
    # unqualified marker would collapse all four core repos into one alert —
    # and then one repo going green would close the other three's outage.
    r = _run_multi({SPT: {SATELLITE_WF: "failure"}, FOT: {SATELLITE_WF: "failure"}})
    assert r["failed"] is None, r
    assert len(r["created"]) == 2, r
    markers = sorted(
        m for i in r["created"] for m in (_sat_marker(SPT), _sat_marker(FOT)) if m in i["body"]
    )
    assert markers == sorted([_sat_marker(FOT), _sat_marker(SPT)]), r["created"]
    assert len({i["title"] for i in r["created"]}) == 2, r["created"]


def test_one_repos_recovery_does_not_close_another_repos_alert():
    r = _run_multi(
        {SPT: {SATELLITE_WF: "success"}, FOT: {SATELLITE_WF: "failure"}},
        open_issues=[
            _alert_issue(11, marker=_sat_marker(SPT)),
            _alert_issue(12, marker=_sat_marker(FOT)),
        ],
    )
    assert r["failed"] is None, r
    assert _closes(r) == [{"issue_number": 11, "state": "closed"}], r
    # the still-broken repo's alert is appended to, never closed
    assert [c["issue_number"] for c in r["comments"] if "Recovered" not in c["body"]] == [12], r
    assert r["created"] == [], r


def test_the_hub_marker_is_unqualified_so_open_alerts_survive_the_change():
    # Three rolling alerts are open under the pre-#1296 marker (#921 502, #949
    # 228, #1033 735). Re-keying them would orphan every one: they would never
    # auto-close on recovery, and the next failing sweep would open a duplicate
    # beside each. So the hub's marker must stay byte-identical.
    r = _run_multi({HUB: {WATCHED_NAME: "failure"}}, open_issues=[_alert_issue(7)])
    assert r["failed"] is None, r
    assert r["created"] == [], r  # the pre-existing alert is adopted, not duplicated
    assert [c["issue_number"] for c in r["comments"]] == [7], r
    # and the marker carries no repo qualifier
    assert MARKER == f"{MARKER_PREFIX}{WATCHED_NAME} -->"


def test_a_satellite_on_another_default_branch_is_still_watched():
    # Assuming the hub's branch name across repos would filter out every run in
    # a repo that uses another and report it as permanently green — silence
    # dressed as health, which is the whole bug class #1296 is about.
    r = _run_multi(
        {SPT: {SATELLITE_WF: "failure"}},
        default_branches={SPT: "trunk"},
    )
    assert r["failed"] is None, r
    assert SPT in {c["repo"] for c in r["reposGetCalls"]}, r["reposGetCalls"]
    assert len(r["created"]) == 1, r
    assert all(
        c["branch"] == "trunk" for c in r["listWorkflowRunsCalls"] if c["repo"] == SPT
    ), r["listWorkflowRunsCalls"]


def test_a_satellite_run_on_a_non_default_branch_is_still_ignored():
    # The branch filter must survive becoming per-repo: a red run on a feature
    # branch is the PR author's problem, not a fleet alert.
    r = _run_multi(
        {SPT: {SATELLITE_WF: "failure"}},
        default_branches={SPT: "trunk"},
        head_branches={SPT: "some-feature"},
    )
    # `failed is None` is load-bearing: without it a sweep that died before
    # reaching the branch filter would satisfy both assertions below.
    assert r["failed"] is None, r
    assert r["created"] == [], r
    assert r["comments"] == [], r


def test_an_unreadable_satellite_repo_fails_the_run_rather_than_reading_as_clean():
    # A repo the sweep cannot list is not a repo with nothing wrong; it is an
    # alerter that has gone blind to it. Same stance the job-list catch takes.
    r = _run_multi({SPT: {SATELLITE_WF: "failure"}}, workflows_throw=[SPT])
    assert r["failed"] is not None, r
    assert SPT in r["failed"], r["failed"]
    assert r["created"] == [], r
    assert "unreadable=1" in _summary(r), _summary(r)


def test_the_summary_reports_the_denominator_not_just_the_finding():
    # L97: "0 failing" means nothing without "out of N checked" — a sweep whose
    # reads all failed reports zero failures just as convincingly as a healthy
    # fleet does. The two cases must be distinguishable from the summary alone.
    # Two watched workflows either way: the satellite's Security Audit, plus the
    # hub entry the fixture always sweeps. Only the satellite differs.
    healthy = _summary(_run_multi({SPT: {SATELLITE_WF: "success"}}))
    assert "watched=2" in healthy and "checked=2" in healthy, healthy
    assert "failing=0" in healthy, healthy

    blind = _summary(_run_multi({SPT: {SATELLITE_WF: "success"}}, workflows_throw=[SPT]))
    # Same watch list, one fewer read that landed — which is the whole point:
    # the sweep did not shrink, its reach did.
    assert "watched=2" in blind and "checked=1" in blind, blind
    assert "failing=0" in blind, blind
    assert healthy != blind, "a blind sweep must not read like a clean one"


def test_dry_run_writes_nothing_yet_still_reports_what_it_found():
    r = _run_multi({SPT: {SATELLITE_WF: "failure"}}, dry_run=True)
    assert r["threw"] is None, r
    assert r["created"] == [], r
    assert r["comments"] == [], r
    assert r["updates"] == [], r
    summary = _summary(r)
    assert "failing=1" in summary, summary
    assert "DRY RUN" in summary, summary


def test_dry_run_does_not_close_a_recovered_alert_either():
    r = _run_multi(
        {SPT: {SATELLITE_WF: "success"}},
        open_issues=[_alert_issue(11, marker=_sat_marker(SPT))],
        dry_run=True,
    )
    assert r["failed"] is None, r  # not "quiet because the sweep fell over"
    assert _closes(r) == [], r
    assert r["comments"] == [], r


def test_the_new_alert_cap_bounds_a_first_sweep_and_says_so():
    # L03/L276: turning the sweep on across repos nobody has been watching
    # surfaces the whole standing backlog at once. The excess is reported and
    # left for the next sweep, never dropped silently.
    r = _run_multi(
        {SPT: {SATELLITE_WF: "failure"}, FOT: {SATELLITE_WF: "failure"}},
        max_new_alerts=1,
    )
    assert len(r["created"]) == 1, r
    assert any("cap" in w for w in r["warnings"]), r["warnings"]
    assert r["failed"] is None, r  # a cap is a bound, not a fault


def test_an_unparseable_cap_fails_loud_and_keeps_a_bound():
    # `Number('ten')` is NaN and `opened >= NaN` is always false, so a bad value
    # would disable the cap outright. It must fail the run, naming the value.
    r = _run_multi(
        {SPT: {SATELLITE_WF: "failure"}, FOT: {SATELLITE_WF: "failure"}},
        max_new_alerts="ten",
    )
    assert r["failed"] is not None, r
    assert "MAX_NEW_ALERTS_PER_RUN" in r["failed"] and '"ten"' in r["failed"], r["failed"]
    assert len(r["created"]) == 2, r  # the default bound (10) still admits both


def test_an_unreadable_default_branch_is_warned_about_not_swallowed():
    # repos.get failing falls back to the hub's branch; that guess can hide a
    # repo entirely, so it must be named in a warning rather than taken silently.
    r = _run_multi({SPT: {SATELLITE_WF: "failure"}}, repos_get_throw=[SPT])
    assert SPT in {c["repo"] for c in r["reposGetCalls"]}, r["reposGetCalls"]
    assert any("default branch" in w and SPT in w for w in r["warnings"]), r["warnings"]
    assert len(r["created"]) == 1, r  # the fallback `main` matches this fixture's runs


def test_a_malformed_satellite_line_fails_loud():
    # A line that parses to nothing would otherwise watch nothing and say
    # nothing — the same silence the unresolved-name guard exists to prevent.
    r = _run_multi({SPT: {SATELLITE_WF: "failure"}}, satellites=["Security Audit"])
    assert r["failed"] is not None, r
    assert "Security Audit" in r["failed"], r["failed"]


def test_an_unresolvable_satellite_name_names_the_repo_it_was_looked_for_in():
    r = _run_multi(
        {SPT: {SATELLITE_WF: "failure"}},
        satellites=[f"{SPT} :: Renamed Away"],
    )
    assert r["failed"] is not None, r
    assert "Renamed Away" in r["failed"], r["failed"]
    assert SPT in r["failed"], r["failed"]


# --- the shipped configuration ---------------------------------------------


def test_the_shipped_satellite_list_is_well_formed():
    for line in _satellites():
        owner_repo, sep, name = line.partition(" :: ")
        assert sep, f"satellite entry must be `owner/repo :: Workflow name`: {line!r}"
        assert owner_repo.count("/") == 1, line
        assert name.strip(), line


def test_the_shipped_satellite_list_covers_the_four_core_repos():
    # #1296's acceptance criterion: the four core satellites are watched, not
    # only the hub. Growing past them is deliberate, a cohort at a time.
    swept = {line.partition(" :: ")[0] for line in _satellites()}
    assert set(CORE_SATELLITES) <= swept, sorted(swept)


def test_the_canary_repo_is_watched():
    # #1533's acceptance criterion 1. FFC-EX-canary runs the byte-identical
    # `Security Audit` on the same daily cron as the templates and failed nine
    # consecutive scheduled runs (2026-10-01 -> 2026-10-09, last green 09-30) on
    # a critical `next/og` RCE with no alert of any kind, because it was not in
    # this list. It is the repo that exists to fail FIRST for the ~78-repo
    # FFC-EX fleet (#755), so an unwatched canary is not a canary.
    swept = {line.partition(" :: ")[0] for line in _satellites()}
    assert CANARY in swept, sorted(swept)


def test_the_satellite_list_is_not_bound_to_the_FFC_IN_prefix():
    # The LESSON rather than the literal. #1296's cohort was four `FFC-IN-*`
    # repos, and #1533's finding is that the list had silently become an
    # allowlist enumerated by that prefix -- so the one satellite outside it was
    # invisible for nine days while reporting healthy. A list that watches only
    # `FFC-IN-*` again would pass every other guard in this file, including the
    # four-core-repos one, because that assertion is a subset check.
    #
    # Asserting the shape, not canary's name, so the guard survives canary being
    # renamed or retired and still fails if the fleet-facing half is dropped.
    swept = {line.partition(" :: ")[0] for line in _satellites()}
    off_prefix = {s for s in swept if not s.startswith("FreeForCharity/FFC-IN-")}
    assert off_prefix, (
        "every watched satellite is an FFC-IN-* repo; the fleet the alerting "
        "exists for is FFC-EX-* (#1533)"
    )


# The outage monitor's `name:` in FFC-IN-freeforcharity.org's cpanel-backup-freshness.yml.
OUTAGE_MONITOR = (
    "FreeForCharity/FFC-IN-freeforcharity.org",
    "cPanel upload and backup outage monitor",
)


def test_the_hosting_outage_monitor_is_watched():
    # From 2026-12-18 to 12-22 five backup copies and a production deploy failed
    # with no alert here. The monitor that now reports such an outage must itself
    # be watched, or its own breakage is the next silence.
    entries = {tuple(line.split(" :: ", 1)) for line in _satellites()}
    assert OUTAGE_MONITOR in entries, sorted(entries)


def test_every_satellite_watches_a_pinned_workflow_name():
    # Pins the literal every satellite line targets. It does NOT assert that
    # the name resolves in the target repo -- nothing here reaches GitHub; the
    # sweep's behaviour on an unresolvable name is asserted by
    # `test_an_unresolvable_satellite_name_names_the_repo_it_was_looked_for_in`.
    #
    # A satellite entry is matched byte-exactly against the target repo's
    # workflow list, and an unresolvable name FAILS THE SWEEP rather than being
    # skipped (`test_an_unresolvable_satellite_name_names_the_repo_it_was_looked_
    # for_in`). So a typo in a line added here does not degrade coverage by one
    # repo, it takes the whole monitor down -- including the four repos that were
    # already watched. That asymmetry is why the shipped names are pinned: every
    # satellite line targets `Security Audit`, which is the display name
    # `security-audit.yml` declares in all five repos, except OUTAGE_MONITOR.
    for line in _satellites():
        slug, _, name = line.partition(" :: ")
        assert name == SATELLITE_WF or (slug, name) == OUTAGE_MONITOR, (
            f"{line!r} watches {name!r}; add it to this guard deliberately and "
            f"verify the name byte-exactly against that repo's workflow list"
        )


def test_no_satellite_entry_targets_the_hub():
    # A hub-targeted satellite line would take the unqualified marker a second
    # time and race the hub list for the same rolling issue.
    for line in _satellites():
        assert line.partition(" :: ")[0] != HUB, line


def test_dry_run_is_a_dispatch_input_that_defaults_to_writing():
    # A monitor that defaults to doing nothing is the bug it exists to prevent,
    # so scheduled sweeps must always write. The input is a rehearsal lever.
    inputs = load_workflow(WORKFLOW)[True]["workflow_dispatch"]["inputs"]
    assert "dry_run" in inputs, inputs
    assert inputs["dry_run"].get("default") is False, inputs["dry_run"]
    assert inputs["dry_run"].get("type") == "boolean", inputs["dry_run"]
    # and the schedule is untouched — a dispatch-only alerter is a dead one
    assert load_workflow(WORKFLOW)[True].get("schedule"), "the poll must stay scheduled"


# ---------------------------------------------------------------------------
# #1440 — WHICH run 740 judges. The watch list is filtered to scheduled
# workflows (test_watched_workflows_are_actually_scheduled, above, states the
# reason: "the latest run" of a dispatch-only workflow means nothing). The run
# LOOKUP was not filtered, so the guarantee stopped at the wrong boundary and a
# hand-dispatched run decided the verdict for a scheduled lane.
#
# Both directions were live in production when this was filed, and they are not
# symmetric in cost:
#
#   fail-OPEN  a dispatched SUCCESS closes an alert for a still-broken cron.
#              735's latest completed run was dispatch/success 36448003123
#              (2026-09-28T16:01:32Z) while its last four SCHEDULED runs all
#              failed; alert #1033 was closed on it. A four-week-old weekly
#              outage reported as healthy — the silence this workflow exists
#              to end, reintroduced by its own lookup.
#   fail-CLOSED a dispatched FAILURE opens a "Scheduled workflow failing" alert.
#              745 exits 1 by design on board drift and the Conductor dispatches
#              it every run; #1322 and #1439 were both opened by a dispatch.
#              Noise, not silence — cosmetic next to the fail-open, same cause.
#
# Every run id and timestamp below was read back from the live API on
# 2026-09-29 rather than invented, so these fixtures decay honestly: if GitHub
# ever stops filtering `event` server-side, the shim's model of it is what has
# to change, and it is documented in one place.
FIXTURE_735_DISPATCH_SUCCESS = 36448003123  # 2026-09-28T16:01:32Z, event=workflow_dispatch
FIXTURE_735_SCHEDULED_FAILURE = 36388695832  # 2026-09-28T06:53:13Z, event=schedule
FIXTURE_745_DISPATCH_FAILURE = 36553924528  # 2026-09-29T10:11Z, event=workflow_dispatch
FIXTURE_745_SCHEDULED_SUCCESS = 36539496147  # 2026-09-29T07:55:03Z, event=schedule


def _real_run(run_id, conclusion, event, *, run_number, updated_at=None):
    """A run object in the shape `listWorkflowRuns` returns, from a REAL run."""
    obj = {
        "id": run_id,
        "name": RUN_DISPLAY_NAME,
        "conclusion": conclusion,
        "event": event,
        "run_number": run_number,
        "head_branch": "main",
        "html_url": f"https://github.com/x/y/actions/runs/{run_id}",
    }
    if updated_at:
        obj["updated_at"] = updated_at
    return obj


def test_both_run_lookups_filter_to_scheduled_runs():
    # AC1. Asserted on the shipped YAML rather than only through behaviour, so
    # that a future edit which drops the filter from ONE call is named as such
    # instead of surfacing as an unrelated-looking behavioural test going red.
    body = step_github_script(WORKFLOW, JOB, STEP)
    # The ARGUMENT lines, not every line mentioning a status — the script also
    # discusses `status: 'success'` in prose right above the probe, and a
    # substring scan that swept those in would count three lookups and fail
    # while naming a comment. Comment lines are dropped explicitly.
    lookups = [
        line.strip()
        for line in body.splitlines()
        if line.strip().startswith("branch,") and "status:" in line
    ]
    assert len(lookups) == 2, f"expected exactly two run-lookup argument lines, got {lookups}"
    assert {"'completed'" in ln for ln in lookups} == {True, False}, (
        f"expected one verdict lookup and one success probe, got {lookups}"
    )
    for line in lookups:
        assert "event: 'schedule'" in line, f"lookup is not filtered to scheduled runs: {line}"
    # And nothing else in the script reaches listWorkflowRuns by another route:
    # a third lookup added later would be unfiltered and invisible to this test.
    assert body.count("listWorkflowRuns(") == 2, "a run lookup was added without a filter"


def test_each_run_lookup_says_which_direction_its_filter_closes():
    # AC1's second half. The two filters look identical and close opposite
    # failure modes; a reader who cannot tell them apart is the one who deletes
    # the "redundant" one. #1440 is the ticket both must cite.
    body = step_github_script(WORKFLOW, JOB, STEP)
    assert body.count("#1440") >= 2, "each lookup's filter must carry its own rationale"
    assert "RECOVERY direction" in body, body[:0] or "the greenAge filter must say what it closes"
    assert "VERDICT direction" in body, "the poll filter must say what it closes"


def test_a_dispatched_success_does_not_close_an_alert_for_a_failing_scheduled_lane():
    # AC2 — the fail-open direction, on 735's real pair. The newest completed
    # run is a dispatch that passed; the newest SCHEDULED run failed. 740 must
    # judge the second one, so the open alert stays open and gains an entry.
    #
    # Without `event: 'schedule'` on the poll this closes the alert, which is
    # exactly what happened to #1033 in production.
    r = _run(
        "success",
        event="workflow_dispatch",
        open_issues=[_alert_issue(1033)],
        older_runs=[
            _real_run(FIXTURE_735_SCHEDULED_FAILURE, "failure", "schedule", run_number=13)
        ],
    )
    assert r["threw"] is None, r
    assert _closes(r) == [], f"a dispatched success must not close a scheduled lane's alert: {r}"
    assert len(r["comments"]) == 1, r
    assert str(FIXTURE_735_SCHEDULED_FAILURE) in r["comments"][0]["body"], r["comments"]


def test_the_dispatched_success_is_not_merely_ignored_it_is_never_fetched():
    # Same fixture, one level down. "The alert stayed open" could also be true
    # of a script that read the dispatch run and then filtered it client-side —
    # which would still be wrong for the greenAge probe, and would still cost
    # the call. Assert the filter is pushed to the API, where GitHub applies it.
    r = _run(
        "success",
        event="workflow_dispatch",
        open_issues=[_alert_issue(1033)],
        older_runs=[
            _real_run(FIXTURE_735_SCHEDULED_FAILURE, "failure", "schedule", run_number=13)
        ],
    )
    polls = [c for c in r["listWorkflowRunsCalls"] if c["status"] == "completed"]
    assert polls, r["listWorkflowRunsCalls"]
    # `.get`, not `[...]`: an unfiltered call records NO `event` key at all
    # (the shim serialises `args.event` and JSON drops `undefined`), so `[...]`
    # raises KeyError — which this module's runner does not catch. Measured on
    # the M1 mutant: it killed the module mid-roster, 71 tests reported instead
    # of 102, and the 30 that never ran printed nothing at all. Same hazard the
    # `_alert_issue` tests guard against by asserting before indexing, one
    # method over.
    assert all(c.get("event") == "schedule" for c in polls), polls


def test_a_dispatched_failure_does_not_open_an_alert_for_a_green_scheduled_lane():
    # AC3 — the fail-closed direction, on 745's real pair. 745 exits 1 by design
    # when it finds board drift and the Conductor dispatches it every run, so its
    # newest completed run is routinely a red dispatch sitting in front of a
    # green scheduled run. An issue titled "🚨 Scheduled workflow failing" whose
    # evidence is a hand-run read-only audit is the supervisor alerting on
    # itself (#1322, #1439).
    r = _run(
        "failure",
        event="workflow_dispatch",
        open_issues=[],
        older_runs=[
            _real_run(FIXTURE_745_SCHEDULED_SUCCESS, "success", "schedule", run_number=75)
        ],
    )
    assert r["threw"] is None, r
    assert r["created"] == [], f"a dispatched failure must not open a scheduled-lane alert: {r}"


def test_a_dispatch_only_success_history_is_not_read_as_a_recovery():
    # AC4 — the greenAge probe. A workflow whose only successes are dispatches
    # has never been shown to work on cron, so the escalation clock must not be
    # reset by one. `last_green=3` is well inside STALE_SUCCESS_DAYS: if the
    # dispatch counted, this sweep would be SUPPRESSED and say nothing at all.
    r = _run(
        "cancelled",
        open_issues=[],
        jobs=_declined_gate_jobs(),
        last_green=3,
        last_green_event="workflow_dispatch",
    )
    assert r["threw"] is None, r
    assert len(r["created"]) == 1, f"a dispatched green must not buy a scheduled lane quiet: {r}"
    body = r["created"][0]["body"]
    # And it must say which kind of success it never had. A reader who watched
    # this workflow pass by hand an hour ago will disbelieve a flat "it has
    # never succeeded" — and disbelieving the alert is how the next outage gets
    # ignored.
    assert "never had a successful scheduled" in body, body


def test_the_scheduled_green_control_still_suppresses():
    # The negative control for the case above, and the whole of its value: with
    # `last_green_event` left at its default the SAME fixture is suppressed. So
    # the alert above is caused by the event of the green run and by nothing
    # else in the fixture — without this the test could be passing because
    # `cancelled` alerts for some unrelated reason.
    r = _run("cancelled", open_issues=[], jobs=_declined_gate_jobs(), last_green=3)
    assert r["created"] == [], f"a recent SCHEDULED green must still suppress: {r}"


def test_the_success_probe_is_filtered_to_scheduled_runs_too():
    # Paired with test_the_success_lookup_is_scoped_like_the_poll above, which
    # pins branch and per_page. The event filter belongs to the same contract:
    # a probe scoped to the right branch and the wrong event is still answering
    # a question nobody asked.
    r = _run("cancelled", open_issues=[], jobs=_declined_gate_jobs(), last_green=41)
    calls = [c for c in r["listWorkflowRunsCalls"] if c["status"] == "success"]
    assert len(calls) == 1, r
    assert calls[0].get("event") == "schedule", calls  # `.get` for the reason above


# --- #1447: the runs API can serve a stale page, so position 0 is not a verdict ----------
#
# Production evidence, 2026-09-29. Sweep 36575514742 opened #1444 ("502. Google -
# Analytics Report failing") citing run 34450257554 — dated 2026-09-10, nineteen days
# stale — while 502's real newest scheduled run was 36537865899 (2026-09-29T07:38:42Z,
# SUCCESS). The sweeps either side read 502 correctly and closed the alert.
#
# The real pair is used verbatim below rather than round numbers, so the fixture decays
# honestly: anyone can re-read those two ids against the live API.
STALE_RUN_ID = 34450257554
STALE_RUN_AT = "2026-09-10T07:30:03Z"
FRESH_RUN_ID = 36537865899
FRESH_RUN_AT = "2026-09-29T07:38:42Z"


def _sibling(conclusion, *, run_id, created_at, run_number=99):
    """A run object as the API returns it, carrying the `created_at` selection sorts on."""
    return {
        "id": run_id,
        "name": RUN_DISPLAY_NAME,
        "conclusion": conclusion,
        "event": "schedule",
        "run_number": run_number,
        "head_branch": "main",
        "created_at": created_at,
        "html_url": f"https://github.com/x/y/actions/runs/{run_id}",
    }


def test_a_stale_failure_at_position_0_beside_a_newer_success_opens_no_alert():
    # #1444 itself, reconstructed: the page's head is the 09-10 failure and a later
    # element is the 09-29 success. Reading index 0 published a false outage on a
    # workflow that was green. Selecting `max(created_at)` must read the success.
    r = _run(
        "failure",
        open_issues=[],
        run_created_at=STALE_RUN_AT,
        older_runs=[_sibling("success", run_id=FRESH_RUN_ID, created_at=FRESH_RUN_AT)],
    )
    assert r["threw"] is None, r
    assert r["failed"] is None, r
    assert r["created"] == [], f"a stale head must not open an alert (#1444): {r}"
    assert r["comments"] == [], r


def test_a_stale_success_at_position_0_beside_a_newer_failure_still_alerts():
    # The converse, and it is not optional: a fix that only ever suppresses would
    # turn every stale read into silence, which is the fail-open #1440 closed.
    # Here the head is the older SUCCESS and the real newest run failed, so the
    # alert must open — on the newer run, not the head.
    r = _run(
        "success",
        open_issues=[],
        run_created_at=STALE_RUN_AT,
        older_runs=[_sibling("failure", run_id=FRESH_RUN_ID, created_at=FRESH_RUN_AT)],
    )
    assert r["threw"] is None, r
    assert r["failed"] is None, r
    assert len(r["created"]) == 1, f"a newer failure behind a stale head must alert: {r}"
    body = r["created"][0]["body"]
    assert f"<!-- last-recorded-run:{FRESH_RUN_ID} -->" in body, body
    assert str(STALE_RUN_ID) not in body, body


def test_neither_lookup_asks_for_a_single_run():
    # AC1 stated as one guard over BOTH calls rather than two scattered ones: with
    # `per_page: 1` there is no sibling to disagree with the head, so the defect is
    # undetectable by construction no matter how the selection is written.
    r = _run("cancelled", open_issues=[], jobs=_declined_gate_jobs(), last_green=41)
    calls = r["listWorkflowRunsCalls"]
    assert len(calls) >= 2, r  # the poll and the success probe
    assert {c["status"] for c in calls} == {"completed", "success"}, calls
    for c in calls:
        assert c["per_page"] > 1, c


def test_the_success_probe_selects_by_created_at_too():
    # The success probe decides whether a declined-gate suppression still holds, and
    # its answer is an AGE. A stale head there reports a workflow as recently-green
    # when it is not, which SILENCES a real outage — the more dangerous direction of
    # the two, and the reason AC1 covers both calls rather than the alerting one.
    #
    # Fixture: the probe's page leads with a 400-day-old green and carries a 2-day-old
    # green behind it. Index 0 escalates past STALE_SUCCESS_DAYS and alerts;
    # `max(created_at)` suppresses, which is the correct reading of this history.
    now = datetime.datetime.now(datetime.timezone.utc)
    stale_green = (now - datetime.timedelta(days=400)).strftime("%Y-%m-%dT%H:%M:%SZ")
    fresh_green = (now - datetime.timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    # The cancelled run must carry the NEWEST `created_at` of the three, or the poll
    # selects a green sibling and the run under test is never judged at all — the
    # test would then pass because nothing alerted, which is the answer it expects
    # for the wrong reason (L306). Caught by mutation B flipping nothing.
    r = _run(
        "cancelled",
        open_issues=[],
        jobs=_declined_gate_jobs(),
        run_created_at=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        older_runs=[
            {
                "id": 30116960001,
                "name": RUN_DISPLAY_NAME,
                "conclusion": "success",
                "event": "schedule",
                "run_number": 40,
                "head_branch": "main",
                "created_at": stale_green,
                "updated_at": stale_green,
                "html_url": "https://github.com/x/y/actions/runs/997",
            },
            {
                "id": 30116960002,
                "name": RUN_DISPLAY_NAME,
                "conclusion": "success",
                "event": "schedule",
                "run_number": 41,
                "head_branch": "main",
                "created_at": fresh_green,
                "updated_at": fresh_green,
                "html_url": "https://github.com/x/y/actions/runs/996",
            },
        ],
    )
    assert r["threw"] is None, r
    assert r["created"] == [], f"a fresh green behind a stale head must still suppress: {r}"


def test_a_run_list_with_no_created_at_anywhere_keeps_api_order():
    # The fallback, asserted rather than assumed. Every fixture written before #1447
    # omits `created_at`; if the selection quietly returned null or reordered them,
    # this module would go green for the wrong reason and the 102 cases above would
    # be testing the fallback instead of what they say they test.
    r = _run("failure", open_issues=[])
    assert len(r["created"]) == 1, r
    assert "<!-- last-recorded-run:30116967112 -->" in r["created"][0]["body"], r


def test_the_harness_returns_run_fixtures_in_array_order():
    # AC4. Every case above reads "position 0 is the head" out of the fixture's array
    # order, so that property belongs to the harness contract and must be asserted,
    # not relied upon. If the shim ever sorted its fixtures, the stale-page tests
    # would pass while presenting a list that is impossible to construct.
    #
    # Driven through the shim with a PROBE script rather than 740's, because the
    # question is about the harness, not about the caller.
    probe = (
        "const res = await github.rest.actions.listWorkflowRuns("
        "{ owner: 'o', repo: 'r', workflow_id: 100, per_page: 5 });\n"
        "core.notice(JSON.stringify(res.data.workflow_runs.map(x => x.id)));\n"
    )
    seeded = [
        _sibling("failure", run_id=STALE_RUN_ID, created_at=STALE_RUN_AT),
        _sibling("success", run_id=FRESH_RUN_ID, created_at=FRESH_RUN_AT),
    ]
    env = child_env(pathlib.Path(NODE).parent)
    with tempfile.TemporaryDirectory() as td:
        tdp = pathlib.Path(td)
        (tdp / "script.js").write_text(probe, encoding="utf-8")
        (tdp / "context.json").write_text(
            json.dumps({"repo": {"owner": "o", "repo": "r"}, "payload": {}}), encoding="utf-8"
        )
        (tdp / "runs.json").write_text(json.dumps({"100": seeded}), encoding="utf-8")
        env["TEST_SCRIPT_FILE"] = str(tdp / "script.js")
        env["TEST_CONTEXT_FILE"] = str(tdp / "context.json")
        env["TEST_WORKFLOW_RUNS_FILE"] = str(tdp / "runs.json")
        proc = subprocess.run(
            [NODE, str(HARNESS)],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )
    if proc.returncode != 0:
        raise AssertionError(f"harness crashed: {proc.stderr}")
    result = json.loads(proc.stdout.strip().splitlines()[-1])
    assert result["threw"] is None, result
    # Fixture order, NOT created_at order — the shim must hand back exactly what it
    # was given, so a fixture can present a page the real API would call misordered.
    assert json.loads(result["notices"][0]) == [STALE_RUN_ID, FRESH_RUN_ID], result


def test_a_newest_run_older_than_the_one_already_recorded_is_refused():
    # `max(created_at)` outvotes ONE stale element beside fresh siblings. It is
    # powerless against the shape measured most often on 2026-09-29: a page stale in
    # EVERY element, in correct descending order (five runs, all 18 days old). The
    # max of a wholly stale page is the correct max of the wrong page, and nothing
    # inside the response can falsify it.
    #
    # A reading the sweep already holds can. The rolling alert records the run it last
    # judged, and a run id cannot go backwards on a live workflow, so a "newest" run
    # numerically below the recorded one proves the page is stale — for free, with no
    # second request.
    r = _run(
        "failure",
        open_issues=[_alert_issue(7, last_run=FRESH_RUN_ID)],
        run_created_at=STALE_RUN_AT,
        older_runs=[_sibling("failure", run_id=30000000000, created_at="2026-09-01T00:00:00Z")],
    )
    assert r["threw"] is None, r
    assert r["comments"] == [], f"a backwards read must not append: {r}"
    assert r["updates"] == [], r
    assert any("stale" in w.lower() for w in r["warnings"]), r["warnings"]
    assert "stale=1" in _summary(r), _summary(r)


def test_a_stale_success_cannot_close_an_alert_that_is_still_failing():
    # The watermark's other direction, and the one that matters more. A stale page
    # whose head is an old SUCCESS closes a rolling alert for an outage that is still
    # running, and a closed alert asks nobody to look again — the fail-open shape
    # #1440 closed, reached through the run lookup instead of the event filter.
    r = _run(
        "success",
        open_issues=[_alert_issue(7, last_run=FRESH_RUN_ID)],
        run_created_at=STALE_RUN_AT,
    )
    assert r["threw"] is None, r
    assert r["updates"] == [], f"a stale success must not close the alert: {r}"
    assert r["comments"] == [], r


def test_the_watermark_is_strictly_less_than_never_equality():
    # Equality is the ordinary "I have already logged this exact run" case, handled
    # on its own terms further down with its own message. If the watermark fired on
    # `<=` it would swallow that path, and the de-duplication it exists to provide
    # would be attributed to a stale-read refusal — a guard credited for work it
    # never did (L306).
    r = _run("failure", open_issues=[_alert_issue(7, last_run=30116967112)])
    assert r["threw"] is None, r
    assert r["comments"] == [], r
    assert not any("stale" in w.lower() for w in r["warnings"]), r["warnings"]
    assert "stale=0" in _summary(r), _summary(r)
    assert any("already recorded" in i for i in r["infos"]), r["infos"]

def test_the_watermark_is_only_armed_once_an_alert_is_open():
    """The watermark's BOUND, asserted so it cannot be inherited silently.

    `const recorded = existing ? recordedRun(existing.body) : null;` — with no
    open rolling alert there is nothing to compare against, so a first alert
    opened off a wholly-stale page is NOT refused. That uncovered case is
    #1444's own situation: 502 was healthy, with no open alert, when the false
    alert was published.

    This pins the limitation rather than the fix. It is deliberately written so
    that CLOSING the gap breaks it — a future change that refuses this read must
    update this case, which is the point: the bound becomes discoverable from
    the test suite instead of only from a review comment on #1452.
    """
    # A page stale in EVERY element (both runs old, newest-first), a `failure` at
    # the head, and NO open alert. `newestRun` has no fresh sibling to prefer, so
    # it correctly returns the stale head, and the watermark cannot arm.
    r = _run(
        "failure",
        open_issues=[],
        run_created_at=STALE_RUN_AT,
        older_runs=[
            _sibling("failure", run_id=30000000000, created_at="2026-09-01T00:00:00Z")
        ],
    )
    assert r["threw"] is None, r
    # Today's behaviour: the alert opens. Asserted as the known bound, not endorsed.
    assert len(r["created"]) == 1, f"the bound is that this is NOT refused: {r}"
    assert not any("stale" in w.lower() for w in r["warnings"]), r["warnings"]
    assert "stale=0" in _summary(r), _summary(r)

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
