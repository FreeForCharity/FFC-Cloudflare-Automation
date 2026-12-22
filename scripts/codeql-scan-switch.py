#!/usr/bin/env python3
"""Switch a repo from CodeQL default setup to its own CodeQL workflow, or back.

Used by workflow 759. GitHub refuses results from a repo's own CodeQL workflow
while default setup is on, so the two cannot overlap: default setup goes off
first and the repo's own scan has to pass right after. This script keeps that
gap short and closes it itself when anything goes wrong.

Commands (all read their inputs from the environment):

  plan      Read only. Prints one `759-plan:` line per repo, and a
            `759-record:` line with the exact default setup it has now.
  apply     Acts on the plan it is given (IN_PLAN). In switch mode, per repo:
            re-read, turn default setup off, confirm it stayed off, re-run the
            repo's own scan and wait for it to pass.
  rollback  Turns default setup back on for every repo `apply` switched off and
            did not confirm. The workflow runs it with `if: always()`, so a
            failed, timed out or cancelled apply still ends with a scan.

Environment: IN_ORG, IN_REPOS, IN_MODE (switch|restore), IN_BRANCH, IN_PLAN,
STATE_FILE, GH_TOKEN (read by `gh`, never printed).

It touches default setup on the named repos and re-runs their own CodeQL
workflow. It never edits an organization security configuration, a ruleset, a
branch or a pull request, and it never merges.
"""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
import time

SCAN_PATH = ".github/workflows/codeql.yml"
MAX_REPOS = 5
REPO_RE = re.compile(r"^FFC-(EX|IN)-[A-Za-z0-9._-]{3,100}$")
BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,200}$")

# Default setup reports `javascript` and `typescript` beside the combined name;
# the setting itself only accepts the combined one.
LANGUAGE_ALIASES = {
    "javascript": "javascript-typescript",
    "typescript": "javascript-typescript",
    "c": "c-cpp",
    "cpp": "c-cpp",
    "java": "java-kotlin",
    "kotlin": "java-kotlin",
}

# Anything here would make the repo's own scan weaker than the one it replaces.
WEAKENERS = ("continue-on-error", "paths-ignore", "query-filters", "config-file", "upload: never", "upload: false")

POLL_SECONDS = 15
SETTLE_POLLS = 20  # 5 minutes for a settings change to read back
SCAN_POLLS = 48  # 12 minutes for the repo's own scan


class ApiError(Exception):
    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


def gh(method: str, path: str, body: dict | None = None):
    """One `gh api` call. Raises ApiError with the HTTP status on failure."""
    cmd = ["gh", "api", "-X", method, path]
    if body is not None:
        cmd += ["--input", "-"]
    proc = subprocess.run(
        cmd,
        input=json.dumps(body) if body is not None else None,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if proc.returncode != 0:
        found = re.search(r"HTTP (\d{3})", proc.stderr)
        raise ApiError(proc.stderr.strip()[:300] or "gh failed", int(found.group(1)) if found else 0)
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


def sleep(seconds: int) -> None:
    time.sleep(seconds)


def normalize(languages) -> list[str]:
    return sorted({LANGUAGE_ALIASES.get(x, x) for x in languages or []})


def record_of(setup: dict) -> dict:
    """What it takes to put this default setup back."""
    return {
        "languages": normalize(setup.get("languages")),
        "query_suite": setup.get("query_suite") or "default",
        "threat_model": setup.get("threat_model") or "remote",
        "runner_type": setup.get("runner_type") or "standard",
    }


def scan_problem(text: str, needed: list[str]) -> str:
    """Why this CodeQL workflow does not cover what default setup covers ('' if it does)."""
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    if "github/codeql-action/analyze@" not in code:
        return f"{SCAN_PATH} does not run CodeQL"
    for trigger in ("pull_request", "push", "schedule"):
        if not re.search(rf"^  {trigger}:", code, re.M):
            return f"{SCAN_PATH} has no {trigger} trigger"
    for word in WEAKENERS:
        if word in code:
            return f"{SCAN_PATH} uses '{word}', which can hide results"
    match = re.search(r"^\s*language:\s*\[([^\]]*)\]", code, re.M)
    have = normalize(x.strip().strip("'\"") for x in match.group(1).split(",")) if match else []
    missing = [x for x in needed if x not in have]
    if missing:
        return f"{SCAN_PATH} does not scan {', '.join(missing)}"
    return ""


def newest_scan_run(full: str, sha: str) -> dict | None:
    data = gh("GET", f"repos/{full}/actions/workflows/{SCAN_PATH.rsplit('/', 1)[1]}/runs?head_sha={sha}&per_page=20")
    runs = [r for r in data.get("workflow_runs", []) if r.get("event") in ("pull_request", "push")]
    return max(runs, key=lambda r: r["id"]) if runs else None


def plan_repo(org: str, repo: str, mode: str, branch: str) -> dict:
    """One repo's plan entry: status is ready, current or blocked."""
    full = f"{org}/{repo}"
    entry: dict = {"repo": repo, "status": "blocked", "reason": ""}
    try:
        info = gh("GET", f"repos/{full}")
        if info.get("archived"):
            return entry | {"reason": "archived"}
        if info.get("visibility") != "public":
            return entry | {"reason": f"visibility is {info.get('visibility')}: public repos only"}
        setup = gh("GET", f"repos/{full}/code-scanning/default-setup")
        state = setup.get("state")
        if state not in ("configured", "not-configured"):
            return entry | {"reason": f"default setup reads as {state!r}"}

        if mode == "restore":
            if state == "configured":
                return entry | {"status": "current", "reason": "default setup is already on"}
            return entry | {"status": "ready", "reason": "default setup is off; turn it on"}

        if state == "not-configured":
            return entry | {"status": "current", "reason": "default setup is already off"}
        entry["record"] = record_of(setup)
        if entry["record"]["runner_type"] != "standard":
            return entry | {"reason": "default setup uses its own runners, which this workflow cannot put back"}

        config = gh("GET", f"repos/{full}/code-security-configuration")
        options = (config.get("configuration") or {}).get("code_scanning_options") or {}
        if (config.get("configuration") or {}).get("enforcement") == "enforced" and not options.get("allow_advanced"):
            return entry | {"reason": "the organization's security configuration does not allow a repo's own scan"}

        ref = branch or info["default_branch"]
        commit = gh("GET", f"repos/{full}/commits/{ref}")
        entry |= {"branch": ref, "sha": commit["sha"]}
        found = gh("GET", f"repos/{full}/contents/{SCAN_PATH}?ref={commit['sha']}")
        problem = scan_problem(base64.b64decode(found["content"]).decode("utf-8"), entry["record"]["languages"])
        if problem:
            return entry | {"reason": f"{problem} (on {ref})"}
        run = newest_scan_run(full, commit["sha"])
        if not run:
            return entry | {"reason": f"no run of {SCAN_PATH} on {ref} to repeat"}
        entry["run_id"] = run["id"]
        return entry | {"status": "ready", "reason": f"default setup is on; its own scan on {ref} covers the same languages"}
    except ApiError as err:
        return entry | {"status": "blocked", "reason": f"could not read it: {err}"}


def report(job: str, repo: str, result: str) -> None:
    """The same line in the log and the job summary (summaries have no API, #1644)."""
    print(f"759-{job}: {repo} {result}", flush=True)
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as out:
            out.write(f"- **{repo}** ({job}): {result}\n")


def load_state() -> dict:
    try:
        with open(os.environ["STATE_FILE"], encoding="utf-8") as src:
            return json.load(src)
    except FileNotFoundError:
        return {}


def save_state(state: dict) -> None:
    with open(os.environ["STATE_FILE"], "w", encoding="utf-8") as out:
        json.dump(state, out)


def set_default_setup(full: str, body: dict) -> None:
    """PATCH default setup. A 409 means a scan is changing it right now: wait and retry."""
    for attempt in range(8):
        try:
            gh("PATCH", f"repos/{full}/code-scanning/default-setup", body)
            return
        except ApiError as err:
            if err.status == 403:
                raise ApiError(f"refused; the token needs Administration write on the repo: {err}", 403) from err
            if err.status != 409 or attempt == 7:
                raise
            sleep(30)


def wait_for_state(full: str, wanted: str) -> bool:
    for _ in range(SETTLE_POLLS):
        if gh("GET", f"repos/{full}/code-scanning/default-setup").get("state") == wanted:
            return True
        sleep(POLL_SECONDS)
    return False


def turn_on(full: str, record: dict | None) -> None:
    body = {"state": "configured", "query_suite": "default", "threat_model": "remote"}
    if record:
        body |= {"query_suite": record["query_suite"], "threat_model": record["threat_model"]}
        if record["languages"]:
            body["languages"] = record["languages"]
    set_default_setup(full, body)
    if not wait_for_state(full, "configured"):
        raise ApiError("default setup did not read back as on", 0)


def run_own_scan(full: str, run_id: int) -> str:
    """Repeat the repo's own scan and wait for it. Returns its conclusion."""
    before = gh("GET", f"repos/{full}/actions/runs/{run_id}").get("run_attempt", 1)
    try:
        gh("POST", f"repos/{full}/actions/runs/{run_id}/rerun")
    except ApiError as err:
        # Keep waiting: someone with access can still press re-run on it.
        print(f"::warning::{full}: could not re-run its own scan ({err}); waiting for a re-run")
    for _ in range(SCAN_POLLS):
        sleep(POLL_SECONDS)
        run = gh("GET", f"repos/{full}/actions/runs/{run_id}")
        if run.get("run_attempt", 1) > before and run.get("status") == "completed":
            return run.get("conclusion") or "unknown"
    return "timed out"


def switch_repo(org: str, item: dict, state: dict) -> None:
    repo, full = item["repo"], f"{org}/{item['repo']}"
    now = plan_repo(org, repo, "switch", item["branch"])
    if now["status"] != "ready" or any(now.get(k) != item.get(k) for k in ("sha", "record", "run_id")):
        raise ApiError("it changed since the plan; nothing was changed, plan it again", 0)
    # Written before the change, so a run killed right after it is still undone.
    state[repo] = {"record": item["record"], "confirmed": False}
    save_state(state)
    set_default_setup(full, {"state": "not-configured"})
    if not wait_for_state(full, "not-configured"):
        raise ApiError("default setup did not stay off, so the organization's configuration is holding it on", 0)
    conclusion = run_own_scan(full, item["run_id"])
    if conclusion != "success":
        raise ApiError(f"its own scan ended as {conclusion}", 0)
    if gh("GET", f"repos/{full}/code-scanning/default-setup").get("state") != "not-configured":
        raise ApiError("default setup came back on by itself", 0)
    state[repo]["confirmed"] = True
    save_state(state)


def cmd_plan() -> int:
    org, mode = os.environ["IN_ORG"], os.environ["IN_MODE"]
    branch = os.environ.get("IN_BRANCH", "").strip()
    repos = sorted({r for r in re.split(r"[\s,]+", os.environ.get("IN_REPOS", "")) if r})
    if mode not in ("switch", "restore"):
        print(f"::error::mode must be switch or restore, got {mode!r}")
        return 1
    if not 1 <= len(repos) <= MAX_REPOS:
        print(f"::error::target_repos must name 1 to {MAX_REPOS} repos, got {len(repos)}")
        return 1
    if branch and (not BRANCH_RE.match(branch) or ".." in branch):
        print("::error::scan_branch is not a branch name")
        return 1
    for repo in repos:
        if not REPO_RE.match(repo):
            print(f"::error::'{repo}' is not an FFC-EX or FFC-IN repo name")
            return 1
    entries = [plan_repo(org, repo, mode, branch) for repo in repos]
    for entry in entries:
        report("plan", entry["repo"], f"{entry['status']} - {entry['reason']}")
        if entry.get("record"):
            print(f"759-record: {entry['repo']} {json.dumps(entry['record'], sort_keys=True)}")
    ready = [e for e in entries if e["status"] == "ready"]
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
        out.write(f"ready={json.dumps(ready, separators=(',', ':'))}\n")
    print(f"::notice::mode={mode} ready={len(ready)} of {len(entries)}")
    return 0


def cmd_apply() -> int:
    org, mode = os.environ["IN_ORG"], os.environ["IN_MODE"]
    state, failures = load_state(), 0
    for item in json.loads(os.environ["IN_PLAN"]):
        repo = item["repo"]
        try:
            if not REPO_RE.match(repo):
                raise ApiError("not an FFC repo name", 0)
            if mode == "restore":
                turn_on(f"{org}/{repo}", None)
                report("apply", repo, f"default setup is on again; remove {SCAN_PATH} there, or its runs will fail")
            else:
                switch_repo(org, item, state)
                report("apply", repo, f"default setup is off and its own scan passed on {item['branch']}; merge that branch now")
        except ApiError as err:
            failures += 1
            report("apply", repo, f"failed - {err}")
    return 1 if failures else 0


def cmd_rollback() -> int:
    org, failures = os.environ["IN_ORG"], 0
    for repo, was in load_state().items():
        if was["confirmed"]:
            continue
        try:
            turn_on(f"{org}/{repo}", was["record"])
            report("rollback", repo, "default setup is back on, as it was")
        except ApiError as err:
            failures += 1
            report("rollback", repo, f"FAILED - {err}")
            print(f"::error::{repo} may have NO CodeQL scan. Turn default setup on by hand: Settings, Advanced Security, CodeQL analysis.")
    return 1 if failures else 0


if __name__ == "__main__":
    commands = {"plan": cmd_plan, "apply": cmd_apply, "rollback": cmd_rollback}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        sys.exit("usage: codeql-scan-switch.py plan|apply|rollback")
    sys.exit(commands[sys.argv[1]]())
