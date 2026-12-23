#!/usr/bin/env python3
"""Find pull requests that are stuck, not just waiting for a person.

Used by workflow 760. On 2026-12-21 GitHub stopped starting CodeQL when a pull
request opened in some FFC repos. Nothing failed, so nothing alerted: a check
that never starts leaves no red run for 740 to find. The same is true of a merge
queue whose entries never get their checks. This script looks for the absence.

What it reports, for open pull requests in the org's public repos:

  queue       in a merge queue for longer than QUEUE_HOURS
  never-ran   a required check, or CodeQL where the repo's main branch has it,
              is missing on a head older than NEVER_RAN_HOURS
  approval    workflow runs still waiting for "Approve and run" after
              APPROVAL_HOURS
  armed       set to merge by itself, but not merged after ARMED_HOURS, with the
              reason (conflict, failed check, open review thread, behind)

and one thing about repos: `no-codeql`, a repo with code CodeQL can read whose
main branch has no CodeQL result at all.

What it does NOT report: drafts, and pull requests that only wait for a person
to review or merge them. Those are waiting by design. A Dependabot pull request
counts only when it is queued or set to merge, because GitHub's default setup
never scans those and hundreds of old ones wait for a person. All of them are
still counted in the log.

A repo it cannot read is an error, never a clean result: the run exits 1, says
which repo, and leaves an open alert open. Findings alone exit 0, so this
monitor cannot become a thing 740 alerts about (#992).

Usage: stuck-pull-request-watch.py [--report-issue] [--exceptions FILE]
Environment: GH_TOKEN (never printed), ORG, HUB_REPO.
"""

from __future__ import annotations

import argparse
import collections
import concurrent.futures
import datetime as dt
import json
import os
import pathlib
import sys
import time
import urllib.error
import urllib.request

API = "https://api.github.com"
MARKER = "<!-- stuck-pull-request-watch -->"
TITLE = "Pull requests are stuck"
ASSIGNEE = "clarkemoyer"
LABELS = ["automation"]
EXCEPTIONS = pathlib.Path(__file__).resolve().parents[1] / "config" / "stuck-pull-request-exceptions.json"

QUEUE_HOURS = 1.5
NEVER_RAN_HOURS = 1
APPROVAL_HOURS = 12
ARMED_HOURS = 6
# Older heads predate a check that was added later. They need a new push from
# their author, not an alert, so they are counted and not listed.
FRESH_DAYS = 14
MAX_ROWS = 40
READERS = 5  # repos read at the same time

CODEQL_LANGUAGES = {
    "JavaScript", "TypeScript", "Python", "Go", "Java", "Kotlin", "C", "C++", "C#", "Ruby", "Swift", "Rust",
}  # fmt: skip

CAUSES = {
    "queue": "In a merge queue that is not moving",
    "never-ran": "A check never started",
    "approval": "Checks wait for \"Approve and run\"",
    "armed": "Set to merge by itself, but held",
    "no-codeql": "No CodeQL scan on the main branch",
}

REPOS_QUERY = """
query($org:String!,$after:String){organization(login:$org){
 repositories(first:100,after:$after,isArchived:false,privacy:PUBLIC,orderBy:{field:NAME,direction:ASC}){
  totalCount pageInfo{hasNextPage endCursor}
  nodes{name languages(first:50){nodes{name}} defaultBranchRef{name target{oid ... on Commit{committedDate
   statusCheckRollup{contexts(first:100){nodes{... on CheckRun{name}}}}}}}}}}}
"""

PULLS_QUERY = """
query($org:String!,$repo:String!,$after:String){repository(owner:$org,name:$repo){
 pullRequests(states:OPEN,first:40,after:$after,orderBy:{field:CREATED_AT,direction:DESC}){
  totalCount pageInfo{hasNextPage endCursor}
  nodes{number title url isDraft createdAt mergeable mergeStateStatus baseRefName
   author{login __typename}
   autoMergeRequest{enabledAt}
   mergeQueueEntry{enqueuedAt position state}
   reviewThreads(first:50){nodes{isResolved}}
   commits(last:1){nodes{commit{oid committedDate
    checkSuites(first:30){nodes{status conclusion updatedAt workflowRun{workflow{name}}}}
    statusCheckRollup{state contexts(first:100){nodes{__typename
     ... on CheckRun{name status conclusion} ... on StatusContext{context state}}}}}}}}}}}
"""


class Unreadable(Exception):
    """A read failed or came back incomplete, so nothing may be concluded."""


def request(method: str, url: str, payload=None):
    data = None if payload is None else json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {os.environ['GH_TOKEN']}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                body = resp.read().decode()
            return json.loads(body) if body.strip() else {}
        except urllib.error.HTTPError as err:
            # Only reads are repeated; a write may already have gone through.
            retry = err.code in (502, 503, 504) and (method == "GET" or url.endswith("/graphql"))
            if not retry or attempt == 3:
                raise Unreadable(f"HTTP {err.code}") from err
        except (urllib.error.URLError, TimeoutError, ValueError) as err:
            if attempt == 3 or not (method == "GET" or url.endswith("/graphql")):
                raise Unreadable(type(err).__name__) from err
        time.sleep(5 * (attempt + 1))
    raise Unreadable("no answer")


def graphql(query: str, **variables) -> dict:
    body = request("POST", f"{API}/graphql", {"query": query, "variables": variables})
    if body.get("errors") or not body.get("data"):
        messages = "; ".join(e.get("message", "?") for e in body.get("errors") or [])
        raise Unreadable(messages[:200] or "empty answer")
    return body["data"]


def when(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text.replace("Z", "+00:00"))


def is_codeql(name: str) -> bool:
    return name == "CodeQL" or name.startswith(("Analyze (", "Analyze Code ("))


def list_repos(org: str) -> list[dict]:
    repos, after = [], None
    while True:
        page = graphql(REPOS_QUERY, org=org, after=after)["organization"]["repositories"]
        repos += page["nodes"]
        if not page["pageInfo"]["hasNextPage"]:
            break
        after = page["pageInfo"]["endCursor"]
    if not repos or len(repos) != page["totalCount"]:
        raise Unreadable(f"the org lists {page['totalCount']} public repos, but {len(repos)} were read")
    return repos


def list_pulls(org: str, repo: str) -> list[dict]:
    pulls, after = {}, None
    while True:
        found = graphql(PULLS_QUERY, org=org, repo=repo, after=after)["repository"]
        if not found:
            raise Unreadable("no such repo for this token")
        page = found["pullRequests"]
        pulls |= {p["number"]: p for p in page["nodes"]}
        if not page["pageInfo"]["hasNextPage"]:
            break
        after = page["pageInfo"]["endCursor"]
    # One may open or close between two pages; more than that is a bad read.
    if abs(len(pulls) - page["totalCount"]) > 2:
        raise Unreadable(f"it lists {page['totalCount']} open pull requests, but {len(pulls)} were read")
    return list(pulls.values())


def required_checks(org: str, repo: str, branch: str) -> set[str]:
    rules = request("GET", f"{API}/repos/{org}/{repo}/rules/branches/{branch}?per_page=100")
    return {
        check["context"]
        for rule in rules
        if rule["type"] == "required_status_checks"
        for check in rule["parameters"]["required_status_checks"]
    }


def repo_has_codeql(repo: dict) -> bool:
    target = (repo.get("defaultBranchRef") or {}).get("target") or {}
    contexts = ((target.get("statusCheckRollup") or {}).get("contexts") or {}).get("nodes") or []
    return any(is_codeql(c.get("name") or "") for c in contexts)


def needs_codeql(repo: dict) -> bool:
    return any(lang["name"] in CODEQL_LANGUAGES for lang in repo["languages"]["nodes"])


def classify(pull: dict, now: dt.datetime, codeql: bool, required) -> tuple[str, str]:
    """(cause, detail) for one open pull request. Pure.

    cause is a CAUSES key when it is stuck. Otherwise it says why it is not
    reported: draft, dependabot, old-head, recent or person. `required` is
    called only when the answer depends on it, to save a request per repo.
    """
    commit = pull["commits"]["nodes"][0]["commit"]
    rollup = commit.get("statusCheckRollup") or {}
    contexts = (rollup.get("contexts") or {}).get("nodes") or []
    names = {c.get("name") or c.get("context") for c in contexts}
    head_age = (now - max(when(commit["committedDate"]), when(pull["createdAt"]))).total_seconds() / 3600
    dependabot = ((pull.get("author") or {}).get("login") or "").startswith("dependabot")
    queued, armed = pull.get("mergeQueueEntry"), pull.get("autoMergeRequest")

    if queued:
        hours = (now - when(queued["enqueuedAt"])).total_seconds() / 3600
        if hours >= QUEUE_HOURS:
            return "queue", f"queued {hours:.0f} h ago, place {queued.get('position')}"
        return "recent", "in the merge queue"
    if pull["isDraft"]:
        return "draft", ""
    if dependabot and not armed:
        return "dependabot", rollup.get("state") or "NONE"

    waiting = sorted(
        {
            ((s.get("workflowRun") or {}).get("workflow") or {}).get("name") or "a workflow"
            for s in commit["checkSuites"]["nodes"]
            if s.get("conclusion") == "ACTION_REQUIRED"
        }
    )
    old = head_age > FRESH_DAYS * 24 and not armed
    if waiting:
        if old:
            return "old-head", "approval"
        if head_age >= APPROVAL_HOURS:
            return "approval", ", ".join(waiting)
        return "recent", "approval"

    if head_age >= NEVER_RAN_HOURS:
        missing = sorted(set(required()) - names)
        if codeql and not dependabot and not any(is_codeql(n or "") for n in names):
            missing.append("CodeQL")
        if missing:
            return ("old-head", "never-ran") if old else ("never-ran", ", ".join(missing))
    if armed and (now - when(armed["enabledAt"])).total_seconds() / 3600 >= ARMED_HOURS:
        threads = sum(not t["isResolved"] for t in pull["reviewThreads"]["nodes"])
        if pull["mergeable"] == "CONFLICTING":
            return "armed", "conflicts with main"
        if rollup.get("state") in ("FAILURE", "ERROR"):
            return "armed", "a check failed"
        if threads:
            return "armed", f"{threads} open review thread{'s' if threads != 1 else ''}"
        return "armed", f"GitHub says {pull['mergeStateStatus'].lower()}"
    if armed:
        return "recent", "armed"
    return "person", f"{rollup.get('state') or 'NONE'} {pull['mergeable']}"


def load_exceptions(path) -> list[dict]:
    items = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))["exceptions"]
    for item in items:
        if not all(item.get(k) for k in ("repo", "number", "reason", "until")):
            raise ValueError(f"an exception needs repo, number, reason and until: {item}")
        dt.date.fromisoformat(item["until"])
    return items


def excepted(finding: dict, exceptions: list[dict], today: dt.date):
    for item in exceptions:
        if (item["repo"], item["number"]) == (finding["repo"], finding["number"]):
            return item if today <= dt.date.fromisoformat(item["until"]) else None
    return None


def read_repo(org: str, repo: dict, now: dt.datetime) -> list[tuple[dict, str, str]]:
    """(pull request, cause, detail) for each open pull request in one repo."""
    name, cache = repo["name"], {}

    def required():
        if "checks" not in cache:
            cache["checks"] = required_checks(org, name, (repo.get("defaultBranchRef") or {}).get("name") or "main")
        return cache["checks"]

    codeql = repo_has_codeql(repo)
    rows = [(pull, *classify(pull, now, codeql, required)) for pull in list_pulls(org, name)]
    if repo.get("defaultBranchRef") and needs_codeql(repo) and not codeql:
        rows.append(({"number": 0, "url": f"https://github.com/{org}/{name}"}, "no-codeql", ""))
    return rows


def sweep(org: str, now: dt.datetime, exceptions: list[dict]) -> dict:
    result = {"findings": [], "kept": [], "unreadable": [], "counts": collections.Counter(), "repos": 0, "pulls": 0}
    repos = list_repos(org)
    result["expected"] = len(repos)
    with concurrent.futures.ThreadPoolExecutor(READERS) as pool:
        reads = [(repo["name"], pool.submit(read_repo, org, repo, now)) for repo in repos]
    for name, read in reads:
        try:
            rows = read.result()
        except (Unreadable, KeyError, TypeError, IndexError) as err:
            result["unreadable"].append(f"{name}: {type(err).__name__} {err}")
            continue
        result["repos"] += 1
        result["pulls"] += sum(1 for pull, _, _ in rows if pull["number"])
        for pull, cause, detail in rows:
            result["counts"][cause if cause in CAUSES else f"{cause}: {detail}"] += 1
            if cause not in CAUSES:
                continue
            finding = {"repo": name, "number": pull["number"], "url": pull["url"], "cause": cause, "detail": detail}
            item = excepted(finding, exceptions, now.date())
            if item:
                result["kept"].append(finding | {"reason": item["reason"], "until": item["until"]})
            else:
                result["findings"].append(finding)
    return result


def line(finding: dict) -> str:
    label = f"{finding['repo']} #{finding['number']}" if finding["number"] else finding["repo"]
    return f"- [{label}]({finding['url']})" + (f": {finding['detail']}" if finding["detail"] else "")


def key(finding: dict) -> str:
    return f"{finding['cause']} {finding['repo']}#{finding['number']}"


def issue_body(result: dict, now: dt.datetime) -> str:
    out = [MARKER, f"Checked {now:%Y-%m-%d %H:%M} UTC. This issue closes by itself when nothing is stuck.", ""]
    for cause, title in CAUSES.items():
        rows = [f for f in result["findings"] if f["cause"] == cause]
        if rows:
            out += [f"### {title} ({len(rows)})", ""] + [line(f) for f in rows[:MAX_ROWS]]
            if len(rows) > MAX_ROWS:
                out.append(f"- and {len(rows) - MAX_ROWS} more, listed in the run's log")
            out.append("")
    if result["unreadable"]:
        out += [f"### Could not be read ({len(result['unreadable'])})", ""] + [f"- {u}" for u in result["unreadable"][:MAX_ROWS]] + [""]
    if result["kept"]:
        out += ["### Left alone on purpose", ""] + [f"{line(f)}. {f['reason']} (until {f['until']})" for f in result["kept"]] + [""]
    out.append(f"Read {result['repos']} of {result['expected']} public repos and {result['pulls']} open pull requests. Private repos are not covered.")
    keys = sorted(key(f) for f in result["findings"])
    out.append(f"<!-- keys:{json.dumps(keys)} -->")
    return "\n".join(out)


def old_keys(body: str) -> set[str]:
    start = body.rfind("<!-- keys:")
    if start < 0:
        return set()
    try:
        return set(json.loads(body[start + len("<!-- keys:") : body.index(" -->", start)]))
    except ValueError:
        return set()


def find_issue(hub: str):
    for page in range(1, 31):
        batch = request("GET", f"{API}/repos/{hub}/issues?state=open&per_page=100&page={page}")
        for item in batch:
            if not item.get("pull_request") and MARKER in (item.get("body") or ""):
                return item
        if len(batch) < 100:
            return None
    raise Unreadable("the hub's issue list did not end")


def report(result: dict, hub: str, now: dt.datetime) -> str:
    """Open, update or close the one rolling issue. Returns what it did."""
    issue = find_issue(hub)
    base = f"{API}/repos/{hub}/issues"
    if not result["findings"]:
        if not issue:
            return "nothing stuck, no issue"
        if result["unreadable"]:
            return f"left #{issue['number']} open: not every repo could be read"
        request("POST", f"{base}/{issue['number']}/comments", {"body": "Nothing is stuck any more. Closing."})
        request("PATCH", f"{base}/{issue['number']}", {"state": "closed", "state_reason": "completed"})
        return f"closed #{issue['number']}"
    body = issue_body(result, now)
    if not issue:
        made = request("POST", base, {"title": TITLE, "body": body, "assignees": [ASSIGNEE], "labels": LABELS})
        return f"opened #{made['number']}"
    request("PATCH", f"{base}/{issue['number']}", {"body": body})
    # An edit notifies nobody, so new findings also get one comment.
    fresh = [f for f in result["findings"] if key(f) not in old_keys(issue["body"])]
    if fresh:
        more = [f"- and {len(fresh) - 20} more"] if len(fresh) > 20 else []
        text = "\n".join(["Newly stuck:", ""] + [line(f) for f in fresh[:20]] + more)
        request("POST", f"{base}/{issue['number']}/comments", {"body": text})
    return f"updated #{issue['number']} ({len(fresh)} new)"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--report-issue", action="store_true", help="write the rolling issue (the only write)")
    parser.add_argument("--exceptions", default=str(EXCEPTIONS))
    args = parser.parse_args()
    now = dt.datetime.now(dt.timezone.utc)
    try:
        exceptions = load_exceptions(args.exceptions)
        result = sweep(os.environ.get("ORG", "FreeForCharity"), now, exceptions)
    except (Unreadable, ValueError, KeyError, OSError) as err:
        print(f"::error::Could not check for stuck pull requests: {err}. This is not a clean result.")
        return 1
    print(f"760-read: {result['repos']} of {result['expected']} public repos, {result['pulls']} open pull requests")
    for name, count in sorted(result["counts"].items()):
        print(f"760-count: {count:5d} {name}")
    for finding in result["findings"]:
        print(f"760-stuck: {finding['cause']} {finding['url']} {finding['detail']}")
    for finding in result["kept"]:
        print(f"760-kept: {finding['cause']} {finding['url']} {finding['detail']} - {finding['reason']} (until {finding['until']})")
    for problem in result["unreadable"]:
        print(f"::error::Could not read {problem}")
    if args.report_issue:
        try:
            print(f"760-issue: {report(result, os.environ['HUB_REPO'], now)}")
        except (Unreadable, KeyError) as err:
            print(f"::error::The alert issue could not be written: {err}")
            return 1
    print(f"::notice::{len(result['findings'])} stuck, {len(result['kept'])} left alone on purpose, {len(result['unreadable'])} repos unread")
    return 1 if result["unreadable"] else 0


if __name__ == "__main__":
    sys.exit(main())
