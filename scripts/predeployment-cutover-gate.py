#!/usr/bin/env python3
"""Remove only FFC's pre-deployment team/repository association before 120 goes live.

Run inside workflow 120's existing github-prod approval gate. No member, direct
collaborator, unrelated team, repository settings, or domain changes occur here.
GitHub API denial, incomplete inventory, or unexpected state stops the cutover.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


ORG = "FreeForCharity"
TEAM = "ffc-predeployment-volunteers"
PREFIX = f"orgs/{ORG}/teams"
DOMAIN = re.compile(r"([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}\Z")
LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})\Z")
MAX_PAGES = 100
PAGE_SIZE = 100


class Refusal(RuntimeError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Keep the writer credential on the one expected API host.
        return None


class Github:
    def __init__(self, token):
        if not token:
            raise Refusal("GitHub writer credential missing")
        self.token = token
        self.opener = build_opener(NoRedirect())

    def request(self, method, path):
        req = Request(
            f"https://api.github.com/{path}",
            method=method,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "ffc-predeployment-cutover-gate",
            },
        )
        try:
            with self.opener.open(req, timeout=30) as resp:
                raw = resp.read(10_000_001)
                if len(raw) > 10_000_000:
                    raise Refusal("GitHub response exceeded the safety cap")
                data = json.loads(raw) if raw else None
                return resp.status, data
        except HTTPError as exc:
            # The response body is not needed and can have private information.
            return exc.code, None
        except (URLError, OSError, ValueError):
            raise Refusal("GitHub request failed or returned invalid JSON") from None


def require(api, method, path, status):
    code, data = api.request(method, path)
    if code != status:
        raise Refusal(f"GitHub {method}: expected HTTP {status}, got {code}")
    return data


def list_all(api, path):
    """Read every page, including an empty terminal page when exactly full."""
    rows, seen = [], set()
    for page in range(1, MAX_PAGES + 1):
        batch = require(api, "GET", f"{path}?per_page={PAGE_SIZE}&page={page}", 200)
        if not isinstance(batch, list) or len(batch) > PAGE_SIZE:
            raise Refusal("GitHub list returned an invalid page")
        for item in batch:
            if not isinstance(item, dict) or type(item.get("id")) is not int or item["id"] <= 0:
                raise Refusal("GitHub list row has no verified ID")
            if item["id"] in seen:
                raise Refusal("GitHub list changed or repeated an ID during pagination")
            seen.add(item["id"])
            rows.append(item)
        if len(batch) < PAGE_SIZE:
            return rows
    raise Refusal("GitHub list did not end within the pagination safety cap")


def targets(raw, defaults):
    # Use workflow 120's checked-in fleet defaults, never a second list.
    values = re.split(r"[,\s]+", raw.strip()) if raw else defaults
    if not isinstance(values, list) or not values:
        raise Refusal("No cutover domain given")
    domains = []
    for value in values:
        if not isinstance(value, str):
            raise Refusal("Invalid cutover domain")
        d = value.lower()
        if not DOMAIN.fullmatch(d) or len(d) > 253 or any(len(x) > 63 for x in d.split(".")):
            raise Refusal("Invalid cutover domain")
        full = f"{ORG}/FFC-EX-{d}"
        if full not in domains:
            domains.append(full)
    return domains


def team_state(api):
    # A hidden team can return 404. Only an authenticated active organization
    # owner, a complete successful organization-team list, AND a matching
    # direct lookup may establish that this team genuinely does not exist.
    identity = require(api, "GET", "user", 200)
    username = identity.get("login") if isinstance(identity, dict) else None
    if not isinstance(username, str) or not LOGIN.fullmatch(username):
        raise Refusal("GitHub identity not verified")
    role = require(api, "GET", f"orgs/{ORG}/memberships/{username}", 200)
    if not isinstance(role, dict) or role.get("role") != "admin" or role.get("state") != "active":
        raise Refusal("GitHub writer is not a verified active organization owner")
    org_teams = list_all(api, PREFIX)
    if any(not isinstance(t.get("slug"), str) for t in org_teams):
        raise Refusal("Team slug missing in organization inventory")
    matches = [t for t in org_teams if t["slug"] == TEAM]
    if len(matches) > 1:
        raise Refusal("Team slug repeated in organization inventory")
    status, team = api.request("GET", f"{PREFIX}/{TEAM}")
    if not matches:
        if status == 404:
            return None
        raise Refusal("Team direct lookup disagreed with organization inventory")
    if status != 200 or not isinstance(team, dict):
        raise Refusal("Team listed but direct lookup not verified")
    if (
        team.get("id") != matches[0]["id"]
        or team.get("slug") != TEAM
        or "parent" not in team
        or team["parent"] is not None
    ):
        raise Refusal("Team identity or parent inheritance not verified")
    if list_all(api, f"{PREFIX}/{TEAM}/teams"):
        raise Refusal("Training team has child teams; removal needs human review")
    return team["id"]


def team_repositories(api):
    rows = list_all(api, f"{PREFIX}/{TEAM}/repos")
    if any(
        not isinstance(r.get("full_name"), str)
        or not r["full_name"].casefold().startswith(f"{ORG}/".casefold())
        for r in rows
    ):
        raise Refusal("Team repository inventory has unexpected owner or name")
    names = {r["full_name"].casefold() for r in rows}
    if len(names) != len(rows):
        raise Refusal("Team repository inventory contains duplicate names")
    return names


def remove_access(api, repos):
    # No mutation until ALL targets have proved readable/admin-accessible
    # and the direct association check agrees with the complete team list.
    team_id = team_state(api)
    if team_id is None:
        # Pre-rollout cutovers may continue only when a missing team is
        # positively established, not when scopes deny a membership read.
        return [(repo, "team absent (verified before rollout)") for repo in repos]

    initial = team_repositories(api)
    changes = []
    for repo in repos:
        meta = require(api, "GET", f"repos/{repo}", 200)
        if (
            not isinstance(meta, dict)
            or (meta.get("full_name") or "").casefold() != repo.casefold()
            or (meta.get("permissions") or {}).get("admin") is not True
        ):
            raise Refusal("Canonical repository identity or administration access not verified")
        status, _ = api.request("GET", f"{PREFIX}/{TEAM}/repos/{repo}")
        associated = repo.casefold() in initial
        if status != (204 if associated else 404):
            raise Refusal("Team repository direct check disagreed with complete inventory")
        if associated:
            changes.append(repo)

    # Exact association removal only; the repository is not deleted. A partial
    # batch failure leaves earlier revocations in place, stops cutover, and can
    # be rerun idempotently. Never automatically re-grant.
    for repo in changes:
        require(api, "DELETE", f"{PREFIX}/{TEAM}/repos/{repo}", 204)

    if team_state(api) != team_id:
        raise Refusal("Team identity changed during revocation")
    final = team_repositories(api)
    for repo in repos:
        if repo.casefold() in final:
            raise Refusal("Target remains in the training team repository inventory")
        require(api, "GET", f"{PREFIX}/{TEAM}/repos/{repo}", 404)
    return [(repo, "revoked and verified" if repo in changes else "absent (verified)") for repo in repos]


def main():
    try:
        # A missing env mapping must never become a fleet-wide selection.
        if sys.argv[1:] != ["--apply"] or os.environ.get("IN_DRY_RUN") != "false":
            raise Refusal("Refusing mutation outside explicit live cutover mode")
        raw = os.environ["IN_DOMAINS"]
        defaults = json.loads(Path("config/ffc-ex-cutover-domains.json").read_text())["domains"]
        repos = targets(raw, defaults)
        rows = remove_access(Github(os.environ["GH_TOKEN"]), repos)
    except (Refusal, KeyError, OSError, ValueError, TypeError, AttributeError) as exc:
        # Only controlled Refusal messages are safe to print. No API bodies,
        # credentials, or membership identities go to the public workflow log.
        reason = str(exc) if isinstance(exc, Refusal) else "Malformed or missing setup evidence"
        print(f"::error::Pre-deployment team revocation not verified: {reason}", file=sys.stderr)
        return 1
    for repo, state in rows:
        print(f"{repo}: {state}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as file:
            file.write("\n### Pre-deployment volunteer team access\n")
            for repo, state in rows:
                file.write(f"- {repo}: {state}\n")
            file.write("- Other access grants are not changed by this gate.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
