#!/usr/bin/env python3
"""Pre-gate checks for workflow 702 (faithful static clone -> FFC-EX repo).

Workflow 702's approval gate costs a human tap, and on 2026-12-06 it needed
about 30 re-runs across ~25 sites. Several of those failures were knowable from
the target repo alone, in seconds, before anyone tapped Approve. This script
answers those questions so the ungated preflight can act on them:

``repo-checks``
    1. **Can the target build at all?** A plain-HTML mirror (no ``package.json``)
       or a repo with no lockfile dies at ``npm ci`` with ``EUSAGE`` roughly ten
       minutes after the gate (cvrs-us.org, emc-professional.com, nochaos.org,
       exceptionalridersprogram.org, harmonycenterfoundation.org,
       educationandempowerment.org, facinggiantsnc.org, lifelessonslearned.us.org,
       my-missions.org: 9 of the 29 failed runs). Reported as ``build_mode``:
       ``ci`` (package.json + lockfile), ``install`` (package.json, no lockfile)
       or ``seed`` (no package.json: lay a template down first). Never a refusal:
       the workflow seeds or falls back, it does not need a person.
    2. **Is someone other than Clarke working on this repo?** Clarke's ask
       (2026-12-06): force should be needed when "someone other than
       clarkemoyer/bots was active in the last 180 days (author, assignee or
       collaborator; name them; a failed lookup refuses)". Agents commit and open
       PRs as ``clarkemoyer``, so "someone else" means any login that is neither
       ``clarkemoyer`` nor a bot, found as a commit author, issue/PR author,
       issue/PR assignee, or direct collaborator.
    3. **Has a 702 clone already landed here?** A merged "Static clone of live"
       PR, or ``_disabled_template_routes/`` at the root (the integration step
       creates it), means a re-clone supersedes finished work: force needed.
       Open clone PRs are listed (a new run opens another one beside them).
    4. **PR velocity and mix** for the approver, last 30/90/180 days.

    Exit 0 = proceed, 1 = refused (and ``--force`` was not given), 2 = usage.
    With ``--force`` every refusal is printed as overridden and the exit is 0.

``active-runs``
    Lists 702 runs for one domain that are still queued, waiting at the gate or
    running, plus the last day's finished ones. Run it BEFORE dispatching: 702
    serialises per domain (``concurrency: ffc-ex-clone-deploy-<domain>``), and
    GitHub keeps only ONE pending run per group, so a second dispatch silently
    cancels the first one's pending run. On 2026-12-06 threads dispatched the
    same domains over each other (soulcap.org three times in 8 minutes,
    nj4israel.org twice) and then read each other's run ids. Exit 3 when an
    active run exists, so a dispatcher can refuse.

``budget``
    Reads the REST rate limit of whatever token ``GH_TOKEN`` holds (the
    ``rate_limit`` endpoint does not count against it) and the login it
    belongs to. Every PAT and app user token of one GitHub user share that
    user's budget, and a higher-limit app's calls reduce what is left for a
    lower-limit PAT, so a read token of the same user reports the same pool the
    gated job's write token will draw from. On 2026-12-06 the write PAT sat at
    ``x-ratelimit-remaining=0`` from 06:56Z while overnight agent sessions used
    the same user's allowance, and every 702 run approved then failed at "Load
    the GitHub PAT" after a gate tap. Exit 0 when at least ``--min`` calls
    remain (after waiting up to ``--wait-max-seconds`` for a reset that close),
    4 when not, 2 when the budget could not be read.

Reads only, through ``gh api``. ``--fixtures FILE`` replaces every read with a
JSON map of ``path -> response`` (a path absent from the map is a FAILED read),
which is how the tests drive it.
"""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import pathlib
import re
import sys
import urllib.parse
from typing import Any, Callable

HERE = pathlib.Path(__file__).resolve().parent

_spec = importlib.util.spec_from_file_location("gh_paginate", HERE / "gh_paginate.py")
gh_paginate = importlib.util.module_from_spec(_spec)  # type: ignore[arg-type]
assert _spec and _spec.loader
_spec.loader.exec_module(gh_paginate)

Runner = Callable[[list[str]], "tuple[int, str, str]"]

AUTOMATION_REPO = "FreeForCharity/FFC-Cloudflare-Automation"
WORKFLOW_FILE = "702-ffc-ex-clone-deploy.yml"
CLARKE = "clarkemoyer"
# Logins that are automation, not a person, even without `type: Bot`.
BOT_LOGINS = {
    "copilot",
    "copilot-swe-agent",
    "github-actions",
    "dependabot",
    "renovate",
    "web-flow",
    "ffc-clone-bot",
}
# Commit authors with no GitHub login: 702's own commits are
# `ffc-clone-bot <noreply@freeforcharity.org>`, and Clarke's are his own name.
FFC_COMMIT_IDENTITY = re.compile(r"ffc-clone-bot|noreply@freeforcharity\.org|clarke\s*moyer|clarkemoyer", re.I)
LOCKFILES = ("package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "yarn.lock")
CLONE_PR_TITLE = re.compile(r"^static clone of live ", re.I)
CLONE_MARKER = "_disabled_template_routes"
ACTIVE_STATUSES = {"queued", "in_progress", "waiting", "pending", "requested"}


class LookupFailed(RuntimeError):
    """A read that could not be completed. Never treated as an empty answer."""


# ---------------------------------------------------------------- reads


def fixture_runner(path: pathlib.Path) -> Runner:
    data = json.loads(path.read_text(encoding="utf-8"))

    def run(args: list[str]) -> tuple[int, str, str]:
        target = args[-1]
        base, _, query = target.partition("?")
        params = {k: urllib.parse.unquote(v) for k, v in (p.split("=", 1) for p in query.split("&") if "=" in p)}
        page = int(params.get("page", "1"))
        if base not in data:
            return 1, "", f"gh: Not Found (HTTP 404) [no fixture for {base}]"
        value = data[base]
        if isinstance(value, dict) and "__error__" in value:
            return 1, "", f"gh: {value['__error__']}"
        if isinstance(value, list) and page > 1:
            value = []
        if isinstance(value, dict) and isinstance(value.get("workflow_runs"), list):
            # Honour the two run filters active-runs uses, so a test can prove
            # an old run waiting at the gate is still found.
            rows = value["workflow_runs"] if page == 1 else []
            if "status" in params:
                rows = [r for r in rows if r.get("status") == params["status"]]
            if params.get("created", "").startswith(">="):
                rows = [r for r in rows if (r.get("created_at") or "") >= params["created"][2:]]
            value = {**value, "total_count": len(rows), "workflow_runs": rows}
        return 0, json.dumps(value), ""

    return run


def read_one(runner: Runner, path: str) -> Any:
    rc, out, err = runner(["gh", "api", path])
    if rc != 0:
        raise LookupFailed(f"{path}: {err.strip()[:300] or 'rc=' + str(rc)}")
    try:
        return json.loads(out)
    except json.JSONDecodeError as exc:
        raise LookupFailed(f"{path}: unparseable response ({exc})") from exc


def read_all(runner: Runner, path: str) -> list[Any]:
    try:
        return gh_paginate.paginate(path, runner=runner).items
    except gh_paginate.GhPaginationError as exc:
        raise LookupFailed(str(exc)) from exc


# ---------------------------------------------------------------- pure logic


def is_bot(user: dict[str, Any] | None) -> bool:
    if not user:
        return False
    login = str(user.get("login") or "").lower()
    return user.get("type") == "Bot" or login.endswith("[bot]") or login in BOT_LOGINS


def is_clarke(user: dict[str, Any] | None) -> bool:
    return bool(user) and str(user.get("login") or "").lower() == CLARKE


def parse_time(value: str | None) -> dt.datetime | None:
    if not value:
        return None
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


def build_mode(root_names: list[str] | None) -> tuple[str, str]:
    """(`ci` | `install` | `seed`, plain-words reason) from the repo root listing.

    `None` means the repo has no commits at all (the contents API answers 404
    "This repository is empty"), which seeds like a plain mirror.
    """
    if root_names is None:
        return "seed", "the repo is empty"
    names = set(root_names)
    if "package.json" not in names:
        looks = [n for n in ("index.html", "wp-content", "wp-includes") if n in names]
        what = f"a plain static mirror ({', '.join(looks)} at the root)" if looks else "not a Node project"
        return "seed", f"no package.json: {what}; `npm ci` would stop with EUSAGE"
    locks = [n for n in LOCKFILES if n in names]
    if not locks:
        return "install", "package.json but no lockfile; `npm ci` needs one, so the build must use `npm install`"
    return "ci", f"package.json + {locks[0]}"


def people_other_than_clarke(
    commits: list[dict[str, Any]],
    issues: list[dict[str, Any]],
    collaborators: list[dict[str, Any]],
) -> dict[str, list[str]]:
    """login-or-name -> the roles that put them on this list (sorted, deduped)."""
    found: dict[str, set[str]] = {}

    def add(who: str, role: str) -> None:
        found.setdefault(who, set()).add(role)

    for c in commits:
        user = c.get("author")
        if user and user.get("login"):
            if not (is_bot(user) or is_clarke(user)):
                add(user["login"], "commit author")
            continue
        ident = (c.get("commit") or {}).get("author") or {}
        text = f"{ident.get('name', '')} <{ident.get('email', '')}>"
        if not FFC_COMMIT_IDENTITY.search(text) and "[bot]" not in text:
            add(f"{ident.get('name') or '?'} (no GitHub login)", "commit author")
    for it in issues:
        kind = "PR" if it.get("pull_request") else "issue"
        user = it.get("user")
        if user and not (is_bot(user) or is_clarke(user)):
            add(user["login"], f"{kind} author")
        for a in it.get("assignees") or []:
            if not (is_bot(a) or is_clarke(a)):
                add(a["login"], f"{kind} assignee")
    for c in collaborators:
        if not (is_bot(c) or is_clarke(c)):
            add(c["login"], f"collaborator ({c.get('role_name') or 'unknown role'})")
    return {k: sorted(v) for k, v in sorted(found.items(), key=lambda kv: kv[0].lower())}


def pr_mix(issues: list[dict[str, Any]], now: dt.datetime) -> dict[str, Any]:
    prs = [i for i in issues if i.get("pull_request")]
    out: dict[str, Any] = {"total": len(prs)}
    for days in (30, 90, 180):
        cut = now - dt.timedelta(days=days)
        out[f"last_{days}d"] = sum(1 for p in prs if (parse_time(p.get("created_at")) or now) >= cut)
    out["merged"] = sum(1 for p in prs if (p.get("pull_request") or {}).get("merged_at"))
    out["open"] = sum(1 for p in prs if p.get("state") == "open")
    kinds = {"bot": 0, "clarke/agents": 0, "702 clone": 0, "other people": 0}
    for p in prs:
        if CLONE_PR_TITLE.search(p.get("title") or ""):
            kinds["702 clone"] += 1
        elif is_bot(p.get("user")):
            kinds["bot"] += 1
        elif is_clarke(p.get("user")):
            kinds["clarke/agents"] += 1
        else:
            kinds["other people"] += 1
    out["by_author"] = kinds
    types: dict[str, int] = {}
    for p in prs:
        m = re.match(r"^\s*(\w+)(\(.*?\))?!?:", p.get("title") or "")
        key = m.group(1).lower() if m else ("clone" if CLONE_PR_TITLE.search(p.get("title") or "") else "untyped")
        types[key] = types.get(key, 0) + 1
    out["by_type"] = dict(sorted(types.items(), key=lambda kv: (-kv[1], kv[0])))
    dates = [parse_time(p.get("created_at")) for p in prs]
    dates = [d for d in dates if d]
    out["last_pr"] = max(dates).strftime("%Y-%m-%d") if dates else None
    return out


def clone_prs(issues: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(merged, open) "Static clone of live" PRs."""
    prs = [i for i in issues if i.get("pull_request") and CLONE_PR_TITLE.search(i.get("title") or "")]
    merged = [p for p in prs if (p.get("pull_request") or {}).get("merged_at")]
    still_open = [p for p in prs if p.get("state") == "open"]
    return merged, still_open


# ---------------------------------------------------------------- repo-checks


def repo_checks(args: argparse.Namespace, runner: Runner) -> int:
    repo = args.repo
    now = parse_time(args.now) if args.now else dt.datetime.now(dt.timezone.utc)
    assert now is not None
    since = (now - dt.timedelta(days=args.since_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    refusals: list[str] = []
    lines: list[str] = [f"## 702 repo checks — `{repo}`", ""]

    # 1. buildability
    root_names: list[str] | None
    try:
        root = read_one(runner, f"repos/{repo}/contents")
        root_names = [e.get("name", "") for e in root] if isinstance(root, list) else []
        mode, why = build_mode(root_names)
    except LookupFailed as exc:
        # Match GitHub's own wording only: the message also carries the path,
        # and a repo with "empty" in its name must not read as an empty repo.
        if "this repository is empty" in str(exc).lower():
            root_names = None
            mode, why = build_mode(None)
        else:
            # Unknown shape: the workflow's build step still decides by itself,
            # so this is reported, not refused.
            root_names = []
            mode, why = "unknown", f"root listing unreadable ({exc}); the build step decides"
            # The earlier-clone marker lives in this listing, and the merged-PR
            # evidence only reaches back --since-days, so an unreadable root
            # leaves an old clone undetectable. Fail closed.
            refusals.append(f"the repo root could not be listed, so whether an earlier 702 clone landed is unknown: {exc}")
    lines.append(f"- Build mode: **{mode}** — {why}")

    # 2-4. people, prior clones, PR mix
    reads: dict[str, list[dict[str, Any]]] = {}
    failed: list[str] = []
    for key, path in (
        ("commits", f"repos/{repo}/commits?since={since}"),
        ("issues", f"repos/{repo}/issues?state=all&since={since}"),
        ("collaborators", f"repos/{repo}/collaborators?affiliation=direct"),
    ):
        try:
            reads[key] = read_all(runner, path)
        except LookupFailed as exc:
            failed.append(f"{key}: {str(exc)[:240]}")
            reads[key] = []

    if failed:
        refusals.append(
            "could not read who else works on this repo, so this preflight cannot tell whether "
            "a clone would replace someone's work (" + "; ".join(failed) + ")"
        )
        lines.append("- People other than clarkemoyer/bots, last %d days: **could not be read**" % args.since_days)
    people = people_other_than_clarke(reads["commits"], reads["issues"], reads["collaborators"])
    if people:
        named = ", ".join(f"{who} ({'; '.join(roles)})" for who, roles in people.items())
        refusals.append(f"people other than clarkemoyer worked on this repo in the last {args.since_days} days: {named}")
        lines.append(f"- People other than clarkemoyer/bots, last {args.since_days} days: **{named}**")
    elif not failed:
        lines.append(f"- People other than clarkemoyer/bots, last {args.since_days} days: none")

    merged, still_open = clone_prs(reads["issues"])
    marker = root_names is not None and CLONE_MARKER in (root_names or [])
    if merged or marker:
        evidence = []
        if marker:
            evidence.append(f"`{CLONE_MARKER}/` at the repo root")
        evidence += [f"merged #{p['number']} ({(p.get('pull_request') or {}).get('merged_at', '')[:10]})" for p in merged]
        refusals.append("an earlier 702 clone already landed here: " + ", ".join(evidence))
        lines.append("- Earlier 702 clone landed: **yes** — " + ", ".join(evidence))
    else:
        lines.append("- Earlier 702 clone landed: no")
    if still_open:
        lines.append(
            "- Open 702 clone PRs (this run opens another beside them; close the stale one after review): "
            + ", ".join(f"#{p['number']} ({(p.get('created_at') or '')[:10]})" for p in still_open)
        )

    mix = pr_mix(reads["issues"], now)
    lines.append(
        f"- PR velocity: {mix['last_30d']} in 30 days, {mix['last_90d']} in 90, {mix['last_180d']} in "
        f"180; {mix['merged']} merged, {mix['open']} open; last PR {mix['last_pr'] or 'none'}"
    )
    lines.append(
        "- PR mix by author: " + ", ".join(f"{k} {v}" for k, v in mix["by_author"].items())
        + "; by type: " + (", ".join(f"{k} {v}" for k, v in mix["by_type"].items()) or "none")
    )

    rc = 0
    if refusals:
        lines.append("")
        if args.force:
            lines.append("**force=true overrides:**")
            for r in refusals:
                lines.append(f"- {r}")
                print(f"::warning::force=true overrides: {r}")
        else:
            lines.append("⛔ **Refused** (re-dispatch with `force=true` only after checking yourself):")
            for r in refusals:
                lines.append(f"- {r}")
                print(f"::error::{repo}: {r}. Re-dispatch with force=true only if this clone is deliberate.")
            rc = 1

    text = "\n".join(lines) + "\n"
    print(text)
    if args.summary:
        with open(args.summary, "a", encoding="utf-8") as fh:
            fh.write(text)
    if args.output:
        with open(args.output, "a", encoding="utf-8") as fh:
            fh.write(f"build_mode={mode}\n")
            fh.write(f"people_others={','.join(people)}\n")
    return rc


# ---------------------------------------------------------------- active-runs


def run_domain(display_title: str) -> str:
    # 702's own run-name, old wording and new: a run can wait at its gate for days, so runs with
    # the old title are still out there. Keep this in step with `run-name:` in 702.
    m = re.match(
        r"^(?:Clone\+deploy (\S+) ->|(?:LIVE|PREVIEW, changes nothing): copy the website (\S+) into )",
        display_title or "",
    )
    return (m.group(1) or m.group(2)).lower() if m else ""


def active_runs(args: argparse.Namespace, runner: Runner) -> int:
    domain = args.domain.lower()
    now = parse_time(args.now) if args.now else dt.datetime.now(dt.timezone.utc)
    assert now is not None
    since = (now - dt.timedelta(hours=args.hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    base = f"repos/{args.repo}/actions/workflows/{WORKFLOW_FILE}/runs"
    try:
        # Active runs are read by status with NO time window: a run can wait at
        # the github-prod gate for days, and a created>= filter would miss it.
        by_id: dict[Any, dict[str, Any]] = {}
        for status in sorted(ACTIVE_STATUSES):
            for r in read_all(runner, f"{base}?status={status}"):
                by_id.setdefault(r.get("id"), r)
        for r in read_all(runner, f"{base}?created=>={since}"):
            by_id.setdefault(r.get("id"), r)
        runs = list(by_id.values())
    except LookupFailed as exc:
        print(f"::error::could not list 702 runs, so whether one is already active for {domain} is unknown: {exc}")
        return 2
    mine = [r for r in runs if run_domain(r.get("display_title", "")) == domain and str(r.get("id")) != str(args.exclude_run or "")]
    active = [r for r in mine if r.get("status") in ACTIVE_STATUSES]
    done = [r for r in mine if r.get("status") not in ACTIVE_STATUSES]
    print(f"702 runs for {domain}: {len(active)} active (any age), {len(done)} finished in the last {args.hours}h")
    for r in active + done:
        print(
            f"  {r['id']}  {r.get('status')}/{r.get('conclusion') or '-'}  {r.get('created_at')}  "
            f"ref={r.get('head_branch')}  {r.get('html_url', '')}"
        )
    if active:
        print(
            f"::error::{len(active)} 702 run(s) for {domain} are already queued, waiting or running. "
            "A new dispatch would cancel a pending one (one pending run per concurrency group). "
            "Use the run above, or cancel it yourself first."
        )
        return 3
    return 0


# ---------------------------------------------------------------- budget


def read_budget(runner: Runner) -> tuple[int, int, int]:
    data = read_one(runner, "rate_limit")
    core = (data.get("resources") or {}).get("core") or data.get("rate") or {}
    try:
        return int(core["limit"]), int(core["remaining"]), int(core["reset"])
    except (KeyError, TypeError, ValueError) as exc:
        raise LookupFailed(f"rate_limit: no core limit/remaining/reset in the response ({exc})") from exc


def budget(args: argparse.Namespace, runner: Runner, sleep: Callable[[float], None]) -> int:
    now = parse_time(args.now) if args.now else dt.datetime.now(dt.timezone.utc)
    assert now is not None
    try:
        login = str(read_one(runner, "user").get("login") or "?")
    except LookupFailed:
        login = "?"
        print("::warning::could not read the token's login, so whether it shares clarkemoyer's pool is unverified")
    try:
        limit, remaining, reset = read_budget(runner)
    except LookupFailed as exc:
        print(f"::error::could not read the GitHub API budget, so whether the gated job can run is unknown: {exc}")
        return 2
    wait = reset - int(now.timestamp())
    if remaining < args.min and 0 <= wait <= args.wait_max_seconds:
        print(f"Only {remaining} of {limit} calls left for {login}; the window resets in {wait}s, waiting for it.")
        sleep(wait + 5)
        try:
            limit, remaining, reset = read_budget(runner)
        except LookupFailed as exc:
            print(f"::error::could not re-read the GitHub API budget after waiting: {exc}")
            return 2
        now = now + dt.timedelta(seconds=wait + 5)
    reset_at = dt.datetime.fromtimestamp(reset, dt.timezone.utc).strftime("%H:%M UTC")
    line = f"- GitHub API budget for `{login}`: {remaining} of {limit} calls left this hour (resets {reset_at})"
    if args.expect_login and login.lower() != args.expect_login.lower():
        line += f" — **this token belongs to `{login}`, not `{args.expect_login}`, so it measures a different pool**"
        print(f"::warning::the budget token belongs to {login}, not {args.expect_login}; the check measures a different pool")
    rc = 0
    if remaining < args.min:
        mins = max(0, (reset - int(now.timestamp())) // 60)
        line += f" — ⛔ **below the {args.min} this run needs**"
        print(
            f"::error::Only {remaining} of {limit} GitHub API calls are left for {login} until {reset_at} "
            f"(about {mins} min). Every token of this user shares that budget, including the one the gated "
            "job uses, so approving now would waste the tap. Re-dispatch after the reset, and check what is "
            "using the allowance (agent sessions count too)."
        )
        rc = 4
    print(line)
    if args.summary:
        with open(args.summary, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    return rc


# ---------------------------------------------------------------- main


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--fixtures", type=pathlib.Path, help="JSON map path->response instead of gh api")
    p.add_argument("--now", help="ISO time to treat as now (tests)")
    sub = p.add_subparsers(dest="cmd", required=True)
    rc_ = sub.add_parser("repo-checks")
    rc_.add_argument("--repo", required=True, help="owner/name of the FFC-EX target")
    rc_.add_argument("--force", action="store_true")
    rc_.add_argument("--since-days", type=int, default=180)
    rc_.add_argument("--summary", help="append the markdown report here (GITHUB_STEP_SUMMARY)")
    rc_.add_argument("--output", help="append key=value lines here (GITHUB_OUTPUT)")
    ar = sub.add_parser("active-runs")
    ar.add_argument("--domain", required=True)
    ar.add_argument("--repo", default=AUTOMATION_REPO)
    ar.add_argument("--hours", type=int, default=24)
    ar.add_argument("--exclude-run", help="a run id to leave out (your own)")
    bu = sub.add_parser("budget")
    bu.add_argument("--min", type=int, default=300, help="calls the run needs (default 300)")
    bu.add_argument("--wait-max-seconds", type=int, default=0, help="wait this long for a reset (default 0)")
    bu.add_argument("--expect-login", default="", help="warn when the token belongs to someone else")
    bu.add_argument("--summary", help="append the markdown line here (GITHUB_STEP_SUMMARY)")
    args = p.parse_args(argv)
    if args.cmd == "repo-checks" and not re.fullmatch(r"[\w.-]+/[\w.-]+", args.repo):
        print(f"::error::--repo must be owner/name, got {args.repo!r}")
        return 2
    runner = fixture_runner(args.fixtures) if args.fixtures else gh_paginate.run_gh
    if args.cmd == "repo-checks":
        return repo_checks(args, runner)
    if args.cmd == "budget":
        import os
        import time

        def fake_sleep(sec: float) -> None:  # tests: never really wait
            print(f"(test) would sleep {int(sec)}s")

        return budget(args, runner, fake_sleep if os.environ.get("CLONE_702_FAKE_SLEEP") else time.sleep)
    return active_runs(args, runner)


if __name__ == "__main__":
    sys.exit(main())
