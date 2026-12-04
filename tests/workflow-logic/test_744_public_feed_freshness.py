"""Unit tests for the 744 public-feed-freshness decision logic.

The workflow's github-script step `require`s scripts/public-feed-freshness-lib.js,
so exercising that module directly tests the shipped logic.

What matters here is not "does it notice a 3-day-old timestamp" — that arithmetic
is trivial — but the fail-open shapes #977 was filed about. Three process checks
were green while the published page was three days stale, and each of them was
green because an *unknown* had been rendered as an *OK*. So every path that
cannot establish freshness has a test asserting `hasFinding`:

  * the file is absent (404)
  * the fetch failed for any other reason
  * the body will not parse
  * `generated_at` is absent, empty, non-string, or not ISO-8601
  * `generated_at` is in the future (fresh forever, otherwise)
  * the workflow returned no observation at all for a registered path

Shape tests cover the wiring the library cannot see: the schedule, the absence
of an environment gate, and — load-bearing per #977 — that this monitor holds no
Key Vault credential, since a freshness check that depends on the credential
whose death it reveals goes dark exactly when it is needed.
"""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_extract import load_workflow
from wf_report import harden_report_streams

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
LIB = REPO_ROOT / "scripts" / "public-feed-freshness-lib.js"
WF_FILE = "744-repo-public-feed-freshness.yml"
WF_RAW = (REPO_ROOT / ".github" / "workflows" / WF_FILE).read_text(encoding="utf-8")

NOW = "2026-08-01T12:00:00Z"
PUBLIC = "public/data/agentic-os-status.json"
# Deliberately NOT in FEED_PATHS. It was, until FFC-IN-ffcadmin.org#904 deleted
# the file and 744 began reporting the deletion as a permanent finding (#1179).
# Keeping it here as the canonical *unregistered* path is not sentiment: several
# cases below assert it lands in the extra-path bucket, so re-registering it
# without re-publishing the file fails them rather than going quiet.
SRC = "src/data/agentic-os-status.json"


def _node(expr_body: str, *argv: str):
    code = f"const l=require({json.dumps(str(LIB))});{expr_body}"
    proc = subprocess.run(
        ["node", "-e", code, *argv], capture_output=True, text=True, encoding="utf-8", timeout=60
    )
    if proc.returncode != 0:
        raise AssertionError(f"node failed: {proc.stderr}")
    return json.loads(proc.stdout)


def classify(obs, now: str = NOW) -> dict:
    return _node(
        "process.stdout.write(JSON.stringify(l.classifyFeed(JSON.parse(process.argv[1]),process.argv[2])));",
        json.dumps(obs),
        now,
    )


def analyze(**kwargs) -> dict:
    kwargs.setdefault("now", NOW)
    return _node(
        "process.stdout.write(JSON.stringify(l.analyze(JSON.parse(process.argv[1]))));",
        json.dumps(kwargs),
    )


def render(analysis: dict) -> str:
    return _node(
        "process.stdout.write(JSON.stringify(l.renderBody(JSON.parse(process.argv[1]),process.argv[2])));",
        json.dumps(analysis),
        NOW,
    )


def const(name: str):
    return _node(f"process.stdout.write(JSON.stringify(l.{name}));")


def _feed(generated_at, path: str = PUBLIC, **extra) -> dict:
    payload = {"generated_at": generated_at, "org": "FreeForCharity"}
    payload.update(extra)
    return {"path": path, "status": 200, "text": json.dumps(payload), "error": None}


def _both(generated_at) -> list:
    return [_feed(generated_at, PUBLIC), _feed(generated_at, SRC)]


# --- freshness classification ---------------------------------------------


def test_a_recent_timestamp_is_fresh():
    r = classify(_feed("2026-08-01T10:24:42Z"))
    assert r["verdict"] == "FRESH", r
    assert r["ageHours"] == 1.6, r


def test_the_977_observation_a_three_day_old_feed_is_stale():
    # The live state #977 was filed about: 502's deliver job had been failing
    # since 2026-07-29 and the published feed never moved.
    r = classify(_feed("2026-07-29T10:00:00Z"))
    assert r["verdict"] == "STALE", r
    assert r["ageHours"] > 36, r


def test_the_threshold_is_36_hours():
    assert const("STALE_AFTER_HOURS") == 36


def test_one_missed_daily_tick_does_not_report():
    # 502 publishes daily at 07:17Z. A single skipped day leaves the feed ~29h
    # old at this workflow's 10:13Z slot — inside the window, on purpose.
    r = classify(_feed("2026-07-31T07:17:00Z"))
    assert r["verdict"] == "FRESH", r


def test_two_missed_ticks_do_report():
    r = classify(_feed("2026-07-30T07:17:00Z"))
    assert r["verdict"] == "STALE", r


def test_exactly_at_the_threshold_is_not_yet_stale():
    # Guards the comparison's direction and its boundary: `> threshold`, so the
    # 36h mark itself is still fresh. Flipping the operator flips this test AND
    # test_the_977_observation, which is the mutation check #977 asks for.
    r = classify(_feed("2026-07-31T00:00:00Z"))
    assert r["ageHours"] == 36.0, r
    assert r["verdict"] == "FRESH", r


def test_just_past_the_threshold_is_stale():
    r = classify(_feed("2026-07-30T23:00:00Z"))
    assert r["ageHours"] == 37.0, r
    assert r["verdict"] == "STALE", r


# --- the fail-open shapes #977 exists to close -----------------------------


def test_a_missing_file_is_a_finding_not_fresh():
    absent = {"path": PUBLIC, "status": 404, "text": None, "error": None}
    assert classify(absent)["verdict"] == "MISSING"
    a = analyze(observations=[absent, _feed("2026-08-01T10:00:00Z", SRC)])
    assert a["hasFinding"], a
    assert [r["path"] for r in a["missing"]] == [PUBLIC], a


def test_an_empty_generated_at_is_a_finding_not_fresh():
    r = classify(_feed(""))
    assert r["verdict"] == "INVALID", r
    assert "empty" in r["detail"], r


def test_an_absent_generated_at_is_a_finding_not_fresh():
    obs = {"path": PUBLIC, "status": 200, "text": json.dumps({"org": "FreeForCharity"}), "error": None}
    r = classify(obs)
    assert r["verdict"] == "INVALID", r
    assert "absent" in r["detail"], r


def test_an_unparseable_timestamp_is_a_finding_not_fresh():
    r = classify(_feed("last Tuesday"))
    assert r["verdict"] == "INVALID", r


def test_a_date_without_a_time_cannot_express_freshness_and_is_invalid():
    # Date.parse('2026-08-01') succeeds and would read as midnight — accepting it
    # would mean a feed could be up to 24h wrong about its own age.
    r = classify(_feed("2026-08-01"))
    assert r["verdict"] == "INVALID", r


def test_a_bare_year_is_invalid_even_though_date_parse_accepts_it():
    assert classify(_feed("2026"))["verdict"] == "INVALID"


def test_a_non_string_generated_at_is_a_finding():
    assert classify(_feed(1754049882))["verdict"] == "INVALID"


def test_a_future_timestamp_is_a_finding_not_permanently_fresh():
    # Without this, one bad clock or hand-edited date makes the feed read fresh
    # forever — the same fail-open, wearing a green hat.
    r = classify(_feed("2026-09-01T00:00:00Z"))
    assert r["verdict"] == "INVALID", r
    assert "future" in r["detail"], r


def test_ordinary_clock_skew_is_tolerated():
    r = classify(_feed("2026-08-01T12:30:00Z"))
    assert r["verdict"] == "FRESH", r


def test_an_unparseable_run_timestamp_cannot_make_a_stale_feed_read_fresh():
    """The one input whose failure inverts every other rule in the module.

    An unparseable `now` makes `ageHours` NaN, and NaN fails *both* comparisons
    it is subjected to — `< -FUTURE_TOLERANCE_HOURS` and `> STALE_AFTER_HOURS`
    are each false — so control falls through to the FRESH return. Every guard
    above it holds, and the verdict is still "the public page is healthy",
    computed by a run that could not tell what time it was.

    Verified against the pre-fix module: a six-year-old feed classified FRESH
    with `hasFinding` false. The shipped workflow passes
    `new Date().toISOString()`, so this is unreachable from 744 today — it is
    pinned because the module's contract is "unknown is never fresh", and a
    contract that holds only for the current caller is not one.
    """
    ancient = _feed("2020-01-01T00:00:00Z")
    r = classify(ancient, now="not-a-date")
    assert r["verdict"] == "UNREADABLE", r
    assert r["ageHours"] is None, r

    a = analyze(observations=[dict(ancient), {**dict(ancient), "path": SRC}], now="not-a-date")
    assert a["hasFinding"] is True, a
    assert a["fresh"] == [], a


def test_a_body_that_is_not_json_is_a_finding():
    obs = {"path": PUBLIC, "status": 200, "text": "<html>404</html>", "error": None}
    assert classify(obs)["verdict"] == "INVALID"


def test_a_json_scalar_is_not_a_feed():
    obs = {"path": PUBLIC, "status": 200, "text": "null", "error": None}
    assert classify(obs)["verdict"] == "INVALID"


def test_a_transport_error_is_unreadable_never_fresh():
    obs = {"path": PUBLIC, "status": None, "text": None, "error": "getaddrinfo ENOTFOUND"}
    r = classify(obs)
    assert r["verdict"] == "UNREADABLE", r


def test_a_5xx_is_unreadable_not_a_missing_file():
    obs = {"path": PUBLIC, "status": 500, "text": None, "error": "Server Error"}
    assert classify(obs)["verdict"] == "UNREADABLE"


def test_an_empty_body_is_unreadable():
    obs = {"path": PUBLIC, "status": 200, "text": "   ", "error": None}
    assert classify(obs)["verdict"] == "UNREADABLE"


def test_each_unbelievable_timestamp_raises_a_finding_not_only_a_verdict():
    """The acceptance criterion is about `hasFinding`, not about the label.

    Asserting only `verdict == "INVALID"` leaves the INVALID bucket free to be
    dropped from `hasFinding` with no test failing — a mutation run proved
    exactly that, so this is the assertion that pins the workflow's behaviour
    rather than its vocabulary.
    """
    bad = {
        "absent": {"path": PUBLIC, "status": 200, "text": json.dumps({"org": "FFC"}), "error": None},
        "empty": _feed(""),
        "unparseable": _feed("last Tuesday"),
        "date-only": _feed("2026-08-01"),
        "future": _feed("2026-09-01T00:00:00Z"),
        "not-json": {"path": PUBLIC, "status": 200, "text": "<html>", "error": None},
    }
    for label, obs in bad.items():
        a = analyze(observations=[obs, _feed("2026-08-01T10:00:00Z", SRC)])
        assert a["hasFinding"], (label, a)
        assert [r["path"] for r in a["invalid"]] == [PUBLIC], (label, a)


def test_each_unreachable_path_raises_a_finding_not_only_a_verdict():
    for label, obs in {
        "transport": {"path": PUBLIC, "status": None, "text": None, "error": "ENOTFOUND"},
        "5xx": {"path": PUBLIC, "status": 500, "text": None, "error": "Server Error"},
        "empty-body": {"path": PUBLIC, "status": 200, "text": "   ", "error": None},
    }.items():
        a = analyze(observations=[obs, _feed("2026-08-01T10:00:00Z", SRC)])
        assert a["hasFinding"], (label, a)
        assert [r["path"] for r in a["unreadable"]] == [PUBLIC], (label, a)


def test_a_stale_path_raises_a_finding_not_only_a_verdict():
    a = analyze(observations=_both("2026-07-28T10:00:00Z"))
    assert a["hasFinding"], a
    assert len(a["stale"]) == 2, a


def test_a_registered_path_with_no_observation_is_a_finding():
    """The one-level-up version of the same defect: a step that silently skips a
    path must not produce a green run.

    Observing only the unregistered path is the sharpest form of it — the
    workflow handed back a result, so a count-based check would be satisfied,
    and the one path that was supposed to be checked still was not.
    """
    a = analyze(observations=[_feed("2026-08-01T10:00:00Z", SRC)])
    assert a["hasFinding"], a
    assert [r["path"] for r in a["unreadable"]] == [PUBLIC], a
    assert a["checked"] == 2, a


def test_no_observations_at_all_is_a_finding():
    a = analyze(observations=[])
    assert a["hasFinding"], a
    assert [r["path"] for r in a["unreadable"]] == [PUBLIC], a
    assert not a["fresh"], a


# --- the registry, and paths reported individually -------------------------


def test_exactly_the_published_copy_is_registered():
    """One copy is published, so one is registered.

    The `src/` copy was removed by FFC-IN-ffcadmin.org#904 and this list was not
    updated in the same change, which is what #1179 reported. Asserting the list
    exactly — rather than `PUBLIC in FEED_PATHS` — is what makes a re-added path
    a test failure instead of a silent extra API call per run.
    """
    assert const("FEED_PATHS") == [PUBLIC]


def test_the_registered_copy_being_fresh_is_the_clean_state():
    a = analyze(observations=[_feed("2026-08-01T10:24:42Z", PUBLIC)])
    assert not a["hasFinding"], a
    assert [r["path"] for r in a["fresh"]] == [PUBLIC], a


def test_a_fresh_unregistered_extra_does_not_disturb_the_clean_state():
    """Asserted by path, not by count.

    A count here would be satisfied by the registered copy going unobserved and
    two extras arriving instead — the exact substitution this file's own
    `unreadable` cases exist to catch.
    """
    a = analyze(observations=_both("2026-08-01T10:24:42Z"))
    assert not a["hasFinding"], a
    assert [r["path"] for r in a["fresh"]] == [PUBLIC, SRC], a


def test_one_stale_copy_is_reported_by_path_not_averaged_away():
    a = analyze(
        observations=[_feed("2026-08-01T10:00:00Z", PUBLIC), _feed("2026-07-28T10:00:00Z", SRC)]
    )
    assert a["hasFinding"], a
    assert [r["path"] for r in a["stale"]] == [SRC], a
    assert [r["path"] for r in a["fresh"]] == [PUBLIC], a


def test_an_unregistered_extra_path_is_still_classified():
    a = analyze(observations=_both("2026-08-01T10:00:00Z") + [_feed("2026-07-01T00:00:00Z", "x.json")])
    assert a["checked"] == 3, a
    assert [r["path"] for r in a["stale"]] == ["x.json"], a


def test_the_feed_repo_is_the_published_site():
    assert const("FEED_OWNER") == "FreeForCharity"
    assert const("FEED_REPO") == "FFC-IN-ffcadmin.org"


# --- report ----------------------------------------------------------------


def test_the_body_carries_the_marker_for_the_rolling_upsert():
    body = render(analyze(observations=_both("2026-07-20T00:00:00Z")))
    assert body.startswith(const("MARKER")), body[:80]


def test_a_stale_report_names_the_path_and_the_age():
    body = render(analyze(observations=_both("2026-07-28T10:00:00Z")))
    assert PUBLIC in body and SRC in body, body
    assert "Stale" in body, body


def test_every_finding_bucket_renders_a_section():
    a = analyze(
        observations=[
            _feed("2026-07-20T00:00:00Z", PUBLIC),
            {"path": SRC, "status": 500, "text": None, "error": "Server Error"},
            _feed("", "a.json"),
            {"path": "b.json", "status": 404, "text": None, "error": None},
        ]
    )
    body = render(a)
    for heading in ("Stale", "Could not be read", "Unbelievable timestamp", "Missing"):
        assert heading in body, (heading, body)


def _summary(a) -> str:
    return _node(
        "process.stdout.write(JSON.stringify(l.summary(JSON.parse(process.argv[1]))));",
        json.dumps(a),
    )


def test_the_summary_reports_checked_against_registered():
    """Both halves of the fraction are printed, so a mismatch is visible rather
    than invisible (#966's lesson).

    Observing only an unregistered path is the case that needs it: something was
    fetched, so a bare `checked=` would read as work done, while the one path
    that is registered went unobserved and shows up as `unreadable`.
    """
    line = _summary(analyze(observations=[_feed("2026-08-01T10:00:00Z", SRC)]))
    assert "checked=2 of 1" in line, line
    assert "unreadable=1" in line, line


def test_the_summary_reports_an_unobserved_registered_path_as_unreadable():
    line = _summary(analyze(observations=[]))
    assert "checked=1 of 1" in line, line
    assert "unreadable=1" in line, line
    assert "fresh=0" in line, line


# --- rolling-issue lookup (the close path decides what this returns) -------


def _find(items):
    return _node(
        "process.stdout.write(JSON.stringify(l.findRollingIssue(JSON.parse(process.argv[1]))));",
        json.dumps(items),
    )


MARKED = "<!-- public-feed-freshness -->\n\nbody"


def test_a_pull_request_carrying_the_marker_is_never_selected():
    """`issues.listForRepo` returns PRs too, and the clean-run path CLOSES what
    this selects — so a PR quoting the marker would be closed by the monitor.

    The marker is an HTML comment, i.e. invisible in a rendered PR body, so a PR
    can carry it without its author ever seeing it.
    """
    assert _find([{"number": 5, "body": MARKED, "pull_request": {"url": "…"}}]) is None


def test_the_issue_is_selected_when_a_marked_pr_is_listed_first():
    got = _find(
        [
            {"number": 5, "body": MARKED, "pull_request": {"url": "…"}},
            {"number": 9, "body": MARKED},
        ]
    )
    assert got and got["number"] == 9, got


def test_a_plain_marked_issue_is_selected():
    got = _find([{"number": 9, "body": MARKED}])
    assert got and got["number"] == 9, got


def test_no_marker_selects_nothing():
    assert _find([{"number": 9, "body": "unrelated issue"}]) is None


def test_a_null_or_missing_body_does_not_throw():
    assert _find([{"number": 1, "body": None}, {"number": 2}, None]) is None


def test_an_empty_listing_selects_nothing():
    assert _find([]) is None


def test_the_workflow_uses_the_library_lookup_and_does_not_hand_roll_it():
    step = next(
        s
        for s in load_workflow(WF_FILE)["jobs"]["check"]["steps"]
        if "upsert" in (s.get("name") or "")
    )
    script = step["with"]["script"]
    assert "lib.findRollingIssue(" in script, script
    # A second, unguarded marker match would reintroduce the defect while the
    # library call above still made it look fixed.
    assert "includes(lib.MARKER)" not in script, script


# --- workflow shape --------------------------------------------------------


def test_the_workflow_requires_the_shipped_library():
    step = next(
        s
        for s in load_workflow(WF_FILE)["jobs"]["check"]["steps"]
        if "upsert" in (s.get("name") or "")
    )
    assert "./scripts/public-feed-freshness-lib.js" in step["with"]["script"]


def test_the_workflow_reads_every_registered_path_from_the_library():
    """Hardcoding the paths in the YAML would let the tested registry and the
    fetched set drift apart silently."""
    step = next(
        s
        for s in load_workflow(WF_FILE)["jobs"]["check"]["steps"]
        if "upsert" in (s.get("name") or "")
    )
    assert "lib.FEED_PATHS" in step["with"]["script"]


def test_the_monitor_holds_no_key_vault_credential():
    """#977's load-bearing constraint: a freshness monitor that depends on the
    credential whose death it reveals is circular. No KV action, no OIDC, no
    azure/login, and no id-token permission."""
    assert "secrets-from-kv" not in WF_RAW
    assert "azure/login" not in WF_RAW
    assert "id-token" not in WF_RAW
    # `${{ secrets.* }}` at all — the #912 class, and there is nothing this
    # workflow could legitimately want from one.
    assert "${{ secrets." not in WF_RAW
    # A `read-all-*` NAME may appear in the header comment explaining why none
    # is used; it must not appear in anything that executes.
    code = [ln for ln in WF_RAW.splitlines() if not ln.lstrip().startswith("#")]
    assert not [ln for ln in code if "read-all-" in ln], code


def test_the_monitor_is_never_gated():
    job = load_workflow(WF_FILE)["jobs"]["check"]
    assert "environment" not in job, job.get("environment")


def test_the_permissions_are_read_plus_issues_only():
    perms = load_workflow(WF_FILE)["permissions"]
    assert perms == {"contents": "read", "issues": "write"}, perms


def test_the_workflow_is_scheduled_and_dispatchable():
    on = load_workflow(WF_FILE).get(True, load_workflow(WF_FILE).get("on"))
    assert "schedule" in on, on
    # A monitor with no manual trigger cannot be verified on demand (#843).
    assert "workflow_dispatch" in on, on


def test_the_cron_collides_with_no_other_hub_schedule():
    mine = {
        s["cron"]
        for s in load_workflow(WF_FILE).get(True, load_workflow(WF_FILE).get("on"))["schedule"]
    }
    others = set()
    for f in sorted((REPO_ROOT / ".github" / "workflows").glob("*.yml")):
        if f.name == WF_FILE:
            continue
        raw = f.read_text(encoding="utf-8-sig")
        for line in raw.splitlines():
            line = line.strip()
            if line.startswith("- cron:"):
                others.add(line.split("cron:", 1)[1].strip().strip("'\"").split("#")[0].strip())
    minutes_mine = {c.split()[0] for c in mine}
    minutes_others = {c.split()[0] for c in others}
    assert minutes_mine.isdisjoint(minutes_others), (minutes_mine & minutes_others, mine)


def test_the_sweep_is_not_cancel_in_progress():
    assert load_workflow(WF_FILE)["concurrency"]["cancel-in-progress"] is False


def test_the_header_never_wraps_mid_hyphenated_word():
    # The catalog generator joins header comment lines with a space, so a word
    # split across the wrap ships to the public catalog as `read- only` (#840).
    offenders = [
        ln for ln in WF_RAW.splitlines() if ln.startswith("#") and ln.rstrip().endswith("-")
    ]
    assert not offenders, offenders


def test_the_workflow_has_a_safety_table_row():
    doc = (REPO_ROOT / "docs" / "workflow-safety-and-approvals.md").read_text(encoding="utf-8")
    assert "| 744 " in doc, "add a row to docs/workflow-safety-and-approvals.md"


# --- a work queue decays on human time, not on publication cadence (run 249) --


def test_the_actionable_threshold_is_12_hours():
    assert const("ACTIONABLE_STALE_AFTER_HOURS") == 12


def test_pending_gates_is_the_registered_work_queue():
    # Adding a field here is a deliberate act — it declares that a reader is
    # expected to ACT on the value. This test exists so the list cannot grow or
    # shrink silently.
    assert const("ACTIONABLE_FIELDS") == ["pending_gates"]


def test_run_249_a_day_old_feed_still_asserting_two_gates_is_a_finding():
    # The measured case. On 2026-10-11T07:1xZ the published feed was built
    # 2026-10-10T07:36:04Z — 23.5h old, well inside the 36h window, so 744 read
    # FRESH on its 10:23Z tick and would have read FRESH again at the next one.
    # The page was meanwhile telling the public that two environment approval
    # gates were waiting on a human; both had completed the previous evening,
    # and zero were pending.
    r = classify(
        _feed("2026-07-31T12:30:00Z", pending_gates=[{"run_id": 37283881466}, {"run_id": 37384577096}])
    )
    assert r["verdict"] == "ACTIONABLE_STALE", r
    assert r["ageHours"] == 23.5, r
    assert r["actionableFields"] == ["pending_gates"], r
    assert "pending_gates` (2)" in r["detail"], r


def test_an_empty_queue_at_the_same_age_is_fresh():
    # The first of two discriminators. Same timestamp as the case above, so a
    # rule that keyed on age alone would fail here. An empty queue asserts that
    # nothing is waiting, and that claim does not decay.
    r = classify(_feed("2026-07-31T12:30:00Z", pending_gates=[]))
    assert r["verdict"] == "FRESH", r
    assert r["ageHours"] == 23.5, r


def test_a_recent_feed_asserting_two_gates_is_fresh():
    # The second discriminator, from the other side: same content as the finding
    # case, fresh timestamp. A rule that keyed on content alone would fail here.
    r = classify(_feed("2026-08-01T10:24:42Z", pending_gates=[{"run_id": 1}, {"run_id": 2}]))
    assert r["verdict"] == "FRESH", r


def test_exactly_at_the_actionable_threshold_is_not_yet_a_finding():
    # Boundary and operator direction: `> threshold`, so 12.0h is still fresh.
    # Flipping the comparison flips this test and leaves the run-249 case green,
    # which is what makes the pair a mutation check rather than one assertion.
    r = classify(_feed("2026-08-01T00:00:00Z", pending_gates=[{"run_id": 1}]))
    assert r["ageHours"] == 12.0, r
    assert r["verdict"] == "FRESH", r


def test_just_past_the_actionable_threshold_is_a_finding():
    r = classify(_feed("2026-07-31T23:54:00Z", pending_gates=[{"run_id": 1}]))
    assert r["ageHours"] == 12.1, r
    assert r["verdict"] == "ACTIONABLE_STALE", r


def test_past_the_publication_window_reports_stale_not_actionable_stale():
    # Precedence, so the two budgets cannot double-report the same feed. A feed
    # outside the 36h window is already a finding; narrowing it to the queue
    # would bury the bigger fact that nothing is publishing at all.
    r = classify(_feed("2026-07-29T10:00:00Z", pending_gates=[{"run_id": 1}]))
    assert r["verdict"] == "STALE", r


def test_an_absent_queue_field_is_not_a_finding():
    # Documented asymmetry with the malformed case below. With no
    # `pending_gates` key the page renders no queue, so it misleads no reader —
    # and firing here would red-line every feed generated before this check.
    r = classify(_feed("2026-07-31T12:30:00Z"))
    assert r["verdict"] == "FRESH", r


def test_a_queue_field_that_is_not_an_array_is_reported_not_assumed_empty():
    # The fail-open this rule would otherwise have. `Array.isArray(x) && x.length`
    # reads naturally and goes silent the moment the generator emits a COUNT
    # instead of a list — which is how the gate panel is described in prose, so
    # it is a plausible change. #977's standard is that anything which cannot
    # establish the state is a finding, never a pass.
    r = classify(_feed("2026-07-31T12:30:00Z", pending_gates=2))
    assert r["verdict"] == "ACTIONABLE_STALE", r
    assert "not an array" in r["detail"], r


def test_an_actionable_stale_feed_sets_has_finding():
    # The workflow folds every verdict through `hasFinding` alone, so this is
    # the assertion that actually opens the rolling issue.
    a = analyze(observations=[_feed("2026-07-31T12:30:00Z", pending_gates=[{"run_id": 1}])])
    assert a["hasFinding"] is True, a
    assert len(a["actionableStale"]) == 1, a
    assert len(a["stale"]) == 0, a


def test_the_summary_names_both_budgets():
    # A one-line summary that reports only the 36h threshold makes an
    # ACTIONABLE_STALE run look like it was judged against a window it passed.
    a = analyze(observations=[_feed("2026-07-31T12:30:00Z", pending_gates=[{"run_id": 1}])])
    s = _summary(a)
    assert "actionable_stale=1" in s, s
    assert "actionable_threshold=12h" in s, s


def test_the_rendered_body_explains_the_queue_section_and_its_limit():
    a = analyze(observations=[_feed("2026-07-31T12:30:00Z", pending_gates=[{"run_id": 1}])])
    body = render(a)
    assert "Stale work queue" in body, body
    # The complement must be stated: this catches over-reporting only. A gate
    # opened AFTER generation is absent from a feed that reads perfectly fresh,
    # and nothing in the feed's own bytes can reveal it.
    assert "#1547" in body, body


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
            print(f"  FAIL {t.__name__}: {str(e)[:400]}")
    sys.exit(1 if failures else 0)
