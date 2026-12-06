"""Tests for scripts/clone-702-preflight.py (702's pre-gate repo checks).

Regression anchors, all from 2026-12-06 (about 30 re-runs of 702 in one night):

* 9 of 29 failed runs died at `npm ci` with EUSAGE about ten minutes after a
  gate tap, because the target was a plain-HTML mirror with no package.json or
  lockfile (cvrs-us.org 47613501567, nochaos.org 47613517558, ...). The check
  must name that shape before the gate.
* Clarke's redesign of `force`: needed only when someone other than
  clarkemoyer/bots worked on the repo in 180 days (named), when an earlier 702
  clone already landed, and a FAILED lookup refuses rather than reading as
  "nobody".
* Threads dispatched the same domain over each other (soulcap.org three times
  in 8 minutes): `active-runs` must find the live run and exit 3.
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_report import harden_report_streams

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "clone-702-preflight.py"
TARGET = "FreeForCharity/FFC-EX-example.org"
NOW = "2026-12-06T06:00:00Z"
SINCE = "2026-06-09T06:00:00Z"  # NOW - 180 days

NEXT_ROOT = [{"name": n} for n in ("package.json", "pnpm-lock.yaml", "src", "public", "next.config.ts")]
MIRROR_ROOT = [{"name": n} for n in ("index.html", "wp-content", "CNAME", "about")]

CLARKE = {"login": "clarkemoyer", "type": "User"}
DEPENDABOT = {"login": "dependabot[bot]", "type": "Bot"}
COPILOT = {"login": "Copilot", "type": "Bot"}
VOLUNTEER = {"login": "yojoe26", "type": "User"}


def pr(number, user, title, created="2026-11-20T00:00:00Z", merged=None, state="closed", assignees=()):
    return {
        "number": number,
        "user": user,
        "title": title,
        "created_at": created,
        "state": state,
        "assignees": list(assignees),
        "pull_request": {"merged_at": merged},
    }


def base_fixtures(**over):
    fx = {
        f"repos/{TARGET}/contents": NEXT_ROOT,
        f"repos/{TARGET}/commits": [
            {"author": CLARKE, "commit": {"author": {"name": "Clarke Moyer", "email": "x@example.org"}}},
            {"author": None, "commit": {"author": {"name": "ffc-clone-bot", "email": "noreply@freeforcharity.org"}}},
        ],
        f"repos/{TARGET}/issues": [
            pr(5, CLARKE, "fix: self-host fonts", merged="2026-12-05T00:00:00Z"),
            pr(4, DEPENDABOT, "chore(deps): bump next", created="2026-08-01T00:00:00Z", merged="2026-08-02T00:00:00Z"),
            pr(3, COPILOT, "feat: footer", created="2026-07-01T00:00:00Z", state="open"),
        ],
        f"repos/{TARGET}/collaborators": [{"login": "clarkemoyer", "type": "User", "role_name": "admin"}],
    }
    fx.update(over)
    return fx


def run(fixtures: dict, *args: str) -> tuple[subprocess.CompletedProcess, str, str]:
    with tempfile.TemporaryDirectory() as td:
        tdp = pathlib.Path(td)
        fx = tdp / "fx.json"
        fx.write_text(json.dumps(fixtures), encoding="utf-8")
        summary = tdp / "summary.md"
        output = tdp / "out.txt"
        cmd = [sys.executable, str(SCRIPT), "--fixtures", str(fx), "--now", NOW, *args]
        if args and args[0] == "repo-checks":
            cmd += ["--summary", str(summary), "--output", str(output)]
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=dict(os.environ), timeout=60)
        s = summary.read_text(encoding="utf-8") if summary.exists() else ""
        o = output.read_text(encoding="utf-8") if output.exists() else ""
        return proc, s, o


def checks(fixtures, *extra):
    return run(fixtures, "repo-checks", "--repo", TARGET, *extra)


# ------------------------------------------------------------ build mode


def test_a_next_app_with_a_lockfile_builds_with_ci_and_proceeds():
    proc, summary, out = checks(base_fixtures())
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "build_mode=ci" in out, out
    assert "Build mode: **ci**" in summary, summary


def test_a_plain_html_mirror_is_reported_as_needing_a_seed_not_refused():
    # cvrs-us.org / emc-professional.com / nochaos.org (2026-12-06): npm ci EUSAGE.
    proc, summary, out = checks(base_fixtures(**{f"repos/{TARGET}/contents": MIRROR_ROOT}))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "build_mode=seed" in out, out
    assert "plain static mirror" in summary and "EUSAGE" in summary, summary


def test_package_json_without_a_lockfile_needs_npm_install():
    root = [{"name": "package.json"}, {"name": "src"}]
    _, _, out = checks(base_fixtures(**{f"repos/{TARGET}/contents": root}))
    assert "build_mode=install" in out, out


def test_an_empty_repo_seeds():
    fx = base_fixtures(**{f"repos/{TARGET}/contents": {"__error__": "This repository is empty. (HTTP 404)"}})
    proc, _, out = checks(fx)
    assert proc.returncode == 0, proc.stdout
    assert "build_mode=seed" in out, out


def test_an_unreadable_root_listing_is_unknown_not_seed():
    # Seeding wipes the checkout, so an unreadable listing must never read as "seed".
    fx = base_fixtures()
    del fx[f"repos/{TARGET}/contents"]
    proc, _, out = checks(fx)
    # Refused (exit 1) since the #1928 review: the listing also carries the
    # earlier-clone marker. The build mode is still reported, never "seed".
    assert proc.returncode == 1, proc.stdout
    assert "build_mode=unknown" in out, out


# ------------------------------------------------------------ other people


def test_only_clarke_agents_bots_and_the_clone_bot_proceeds():
    proc, summary, _ = checks(base_fixtures())
    assert proc.returncode == 0, proc.stdout
    assert "People other than clarkemoyer/bots, last 180 days: none" in summary, summary


def test_a_volunteer_assignee_refuses_and_is_named():
    fx = base_fixtures()
    fx[f"repos/{TARGET}/issues"].append(
        {"number": 9, "user": CLARKE, "title": "Add events page", "created_at": "2026-11-01T00:00:00Z",
         "state": "open", "assignees": [VOLUNTEER]}
    )
    proc, summary, out = checks(fx)
    assert proc.returncode == 1, proc.stdout
    assert "yojoe26 (issue assignee)" in proc.stdout, proc.stdout
    assert "Refused" in summary, summary
    assert "people_others=yojoe26" in out, out


def test_a_direct_collaborator_refuses_with_their_role():
    fx = base_fixtures(**{f"repos/{TARGET}/collaborators": [
        {"login": "clarkemoyer", "role_name": "admin"}, {"login": "phoganuci", "role_name": "maintain"}]})
    proc, _, _ = checks(fx)
    assert proc.returncode == 1, proc.stdout
    assert "phoganuci (collaborator (maintain))" in proc.stdout, proc.stdout


def test_a_commit_author_with_no_github_login_is_still_someone():
    fx = base_fixtures()
    fx[f"repos/{TARGET}/commits"].append(
        {"author": None, "commit": {"author": {"name": "Jane Charity", "email": "jane@charity.example"}}})
    proc, _, _ = checks(fx)
    assert proc.returncode == 1, proc.stdout
    assert "Jane Charity (no GitHub login) (commit author)" in proc.stdout, proc.stdout


def test_a_failed_lookup_refuses_rather_than_reading_as_nobody():
    fx = base_fixtures(**{f"repos/{TARGET}/collaborators": {"__error__": "Must have push access (HTTP 403)"}})
    proc, summary, _ = checks(fx)
    assert proc.returncode == 1, proc.stdout
    assert "could not read who else works on this repo" in proc.stdout, proc.stdout
    assert "collaborators:" in proc.stdout and "HTTP 403" in proc.stdout, proc.stdout
    assert "**could not be read**" in summary, summary
    assert "last 180 days: none" not in summary, summary


def test_force_overrides_every_refusal_but_still_names_them():
    fx = base_fixtures(**{f"repos/{TARGET}/collaborators": [{"login": "yojoe26", "role_name": "write"}]})
    proc, summary, _ = checks(fx, "--force")
    assert proc.returncode == 0, proc.stdout
    assert "::warning::force=true overrides" in proc.stdout and "yojoe26" in proc.stdout, proc.stdout
    assert "force=true overrides" in summary, summary


# ------------------------------------------------------------ earlier clones


def test_a_merged_clone_pr_refuses():
    fx = base_fixtures()
    fx[f"repos/{TARGET}/issues"].append(
        pr(7, CLARKE, "Static clone of live example.org (replaces template scaffold)", merged="2026-10-01T00:00:00Z"))
    proc, summary, _ = checks(fx)
    assert proc.returncode == 1, proc.stdout
    assert "earlier 702 clone already landed" in proc.stdout and "merged #7" in proc.stdout, proc.stdout


def test_the_disabled_template_routes_marker_refuses():
    root = NEXT_ROOT + [{"name": "_disabled_template_routes"}]
    proc, _, _ = checks(base_fixtures(**{f"repos/{TARGET}/contents": root}))
    assert proc.returncode == 1, proc.stdout
    assert "_disabled_template_routes/` at the repo root" in proc.stdout, proc.stdout


def test_an_open_clone_pr_is_listed_but_does_not_refuse():
    fx = base_fixtures()
    fx[f"repos/{TARGET}/issues"].append(
        pr(8, CLARKE, "Static clone of live example.org (replaces template scaffold)", state="open",
           created="2026-12-06T05:00:00Z"))
    proc, summary, _ = checks(fx)
    assert proc.returncode == 0, proc.stdout
    assert "Open 702 clone PRs" in summary and "#8" in summary, summary


# ------------------------------------------------------------ PR mix


def test_pr_velocity_and_mix_are_reported():
    _, summary, _ = checks(base_fixtures())
    assert "PR velocity: 1 in 30 days, 1 in 90, 3 in 180; 2 merged, 1 open; last PR 2026-11-20" in summary, summary
    assert "bot 2" in summary and "clarke/agents 1" in summary, summary
    assert "by type:" in summary and "fix 1" in summary and "chore 1" in summary, summary


# ------------------------------------------------------------ active runs


def runs_fixture(*runs):
    return {f"repos/FreeForCharity/FFC-Cloudflare-Automation/actions/workflows/702-ffc-ex-clone-deploy.yml/runs": {
        "total_count": len(runs), "workflow_runs": list(runs)}}


def wf_run(rid, domain, status, conclusion=None, created="2026-12-06T05:00:00Z"):
    return {"id": rid, "display_title": f"Clone+deploy {domain} -> FFC-EX-{domain} (dry_run=false)",
            "status": status, "conclusion": conclusion, "created_at": created,
            "head_branch": "main", "html_url": f"https://example/{rid}"}


def test_active_runs_finds_a_waiting_run_for_the_same_domain():
    fx = runs_fixture(wf_run(1, "soulcap.org", "waiting"), wf_run(2, "soulcap.org", "completed", "cancelled"),
                      wf_run(3, "nj4israel.org", "queued"))
    proc, _, _ = run(fx, "active-runs", "--domain", "SoulCap.org")
    assert proc.returncode == 3, proc.stdout
    assert "1 active (any age), 1 finished" in proc.stdout, proc.stdout
    assert "  1  waiting/-" in proc.stdout and "nj4israel" not in proc.stdout, proc.stdout


def test_active_runs_excludes_your_own_run_and_passes_when_nothing_is_live():
    fx = runs_fixture(wf_run(1, "soulcap.org", "in_progress"), wf_run(2, "soulcap.org", "completed", "success"))
    proc, _, _ = run(fx, "active-runs", "--domain", "soulcap.org", "--exclude-run", "1")
    assert proc.returncode == 0, proc.stdout
    assert "0 active (any age), 1 finished" in proc.stdout, proc.stdout


def test_active_runs_finds_a_run_waiting_at_the_gate_for_days():
    # Review finding on #1928: a created>= window missed a run parked at the
    # github-prod gate since before the window, and the next dispatch cancels it.
    fx = runs_fixture(wf_run(1, "soulcap.org", "waiting", created="2026-12-01T05:00:00Z"),
                      wf_run(2, "soulcap.org", "completed", "success", created="2026-12-01T06:00:00Z"))
    proc, _, _ = run(fx, "active-runs", "--domain", "soulcap.org", "--hours", "24")
    assert proc.returncode == 3, proc.stdout
    assert "1 active (any age), 0 finished" in proc.stdout, proc.stdout


def test_active_runs_does_not_match_a_longer_domain():
    # letsdanceactivities.org must not match .com, nor a domain that merely contains it.
    fx = runs_fixture(wf_run(1, "letsdanceactivities.com", "waiting"), wf_run(2, "my-letsdanceactivities.org", "queued"))
    proc, _, _ = run(fx, "active-runs", "--domain", "letsdanceactivities.org")
    assert proc.returncode == 0, proc.stdout


def test_an_unreadable_root_listing_refuses_because_an_old_clone_could_hide():
    # Review finding on #1928: the root listing carries the earlier-clone
    # marker, and merged-PR evidence only reaches back --since-days.
    fx = base_fixtures(**{f"repos/{TARGET}/contents": {"__error__": "Server Error (HTTP 502)"}})
    proc, _, summary = run(fx, "repo-checks", "--repo", TARGET)
    assert proc.returncode == 1, proc.stdout
    assert "whether an earlier 702 clone landed is unknown" in proc.stdout + summary, proc.stdout


def test_active_runs_unreadable_list_is_not_a_clear():
    proc, _, _ = run({}, "active-runs", "--domain", "soulcap.org")
    assert proc.returncode == 2, proc.stdout
    assert "could not list 702 runs" in proc.stdout, proc.stdout


# ------------------------------------------------------------ budget

NOW_TS = 1796536800  # 2026-12-06T06:00:00Z


def budget_fx(remaining, reset_in=1500, login="clarkemoyer", limit=5000):
    return {"user": {"login": login},
            "rate_limit": {"resources": {"core": {"limit": limit, "remaining": remaining, "reset": NOW_TS + reset_in}}}}


def run_budget(fx, *args):
    with tempfile.TemporaryDirectory() as td:
        p = pathlib.Path(td) / "fx.json"
        p.write_text(json.dumps(fx), encoding="utf-8")
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--fixtures", str(p), "--now", NOW, "budget", "--expect-login", "clarkemoyer", *args],
            capture_output=True, text=True, encoding="utf-8", timeout=60,
            env={**os.environ, "CLONE_702_FAKE_SLEEP": "1", "PYTHONIOENCODING": "utf-8"},
        )


def test_budget_passes_with_room_and_reports_the_pool_owner():
    proc = run_budget(budget_fx(4200))
    assert proc.returncode == 0, proc.stdout
    assert "budget for `clarkemoyer`: 4200 of 5000 calls left this hour (resets 06:25 UTC)" in proc.stdout, proc.stdout


def test_budget_refuses_when_the_shared_pool_is_spent():
    # 2026-12-06 06:56Z: x-ratelimit-remaining=0 on the write PAT; runs 47619220957,
    # 47619724055 and 47619524880 failed at "Load the GitHub PAT" after their gate taps.
    proc = run_budget(budget_fx(0))
    assert proc.returncode == 4, proc.stdout
    assert "Only 0 of 5000 GitHub API calls are left for clarkemoyer until 06:25 UTC (about 25 min)" in proc.stdout, proc.stdout
    assert "waste the tap" in proc.stdout, proc.stdout


def test_budget_waits_for_a_reset_that_is_close_enough():
    proc = run_budget(budget_fx(10, reset_in=120), "--wait-max-seconds", "240")
    assert "(test) would sleep 125s" in proc.stdout, proc.stdout
    # The fixture still says 10 after the "wait", so it refuses: a wait is never a pass by itself.
    assert proc.returncode == 4, proc.stdout


def test_budget_does_not_wait_for_a_distant_reset():
    proc = run_budget(budget_fx(10, reset_in=1500), "--wait-max-seconds", "240")
    assert "would sleep" not in proc.stdout and proc.returncode == 4, proc.stdout


def test_budget_unreadable_is_not_a_pass():
    proc = run_budget({"user": {"login": "clarkemoyer"}})
    assert proc.returncode == 2, proc.stdout
    assert "could not read the GitHub API budget" in proc.stdout, proc.stdout


def test_budget_warns_when_the_token_is_someone_elses():
    proc = run_budget(budget_fx(4000, login="ffc-automation"))
    assert proc.returncode == 0, proc.stdout
    assert "measures a different pool" in proc.stdout, proc.stdout


def test_a_bad_repo_argument_is_a_usage_error():
    proc, _, _ = run(base_fixtures(), "repo-checks", "--repo", "FFC-EX-example.org")
    assert proc.returncode == 2, proc.stdout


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
            print(f"  FAIL {t.__name__}: {str(e)[:600]}")
    sys.exit(1 if failures else 0)
