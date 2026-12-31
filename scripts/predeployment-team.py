#!/usr/bin/env python3
"""Gated management of the one FFC pre-deployment volunteer team.

No membership changes, invitations, direct collaborator edits, DNS or Pages writes.
The reviewed registry is deliberately empty/disabled until cutover coverage and
repo safety have been independently verified. API response failures fail closed.
"""
import argparse
import json
import os
import re
import sys
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, build_opener, HTTPRedirectHandler

ORG = "FreeForCharity"
TEAM = "ffc-predeployment-volunteers"
ROOT = f"/orgs/{ORG}/teams"
GATES = (
    "authoritative_dns_not_live", "preview_verified", "no_cutover_or_hold",
    "owner_approved", "review_and_ci_verified", "workflow_secret_deploy_isolation",
    "nonmaintainer_permission_test", "effective_access_audited",
)
MAX_AGE = timedelta(hours=1)
REQUIRED_PATHS = ('102', '103', '105', '106', '110', '111', '112', '119', '120', '128', '129', '130', '131', '701', '702', '706', '707', '708', '720', '721', '732', '746', 'template-deploy', 'legacy-branch-pages', 'manual-pages', 'manual-dns', 'other-repo-copies', '753', 'ffcadmin-provision', 'onboarding-conductor')
REVIEWED_TREES = ('.github/workflows', 'scripts', '.claude/skills')


class Blocked(Exception):
    """Controlled error: never echo token or arbitrary response content."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class GitHub:
    def __init__(self, token):
        if not token:
            raise Blocked("GH_TOKEN missing")
        self.token = token
        self.opener = build_opener(NoRedirect())

    def call(self, method, path, data=None, expected=(200,), accept="application/vnd.github+json"):
        if not path.startswith("/") or path.startswith("//"):
            raise Blocked("invalid API path")
        req = Request("https://api.github.com" + path,
                      data=None if data is None else json.dumps(data).encode(),
                      method=method, headers={"Authorization": f"Bearer {self.token}",
                          "Accept": accept, "Content-Type": "application/json",
                          "User-Agent": "ffc-predeployment-team",
                          "X-GitHub-Api-Version": "2022-11-28"})
        try:
            with self.opener.open(req, timeout=20) as resp:
                status, raw, link = resp.status, resp.read(), resp.headers.get("Link", "")
        except HTTPError as exc:
            status, raw, link = exc.code, b"", ""
        except OSError:
            raise Blocked("GitHub network failure") from None
        if status not in expected:
            raise Blocked(f"GitHub API HTTP {status}; refusing to infer access or absence")
        try:
            return status, json.loads(raw) if raw else None, link
        except ValueError:
            raise Blocked("invalid GitHub response") from None

    def get(self, path, expected=(200,), accept="application/vnd.github+json"):
        return self.call("GET", path, expected=expected, accept=accept)[:2]

    def list(self, path):
        result = []
        for page in range(1, 21):
            status, data, link = self.call("GET", f"{path}?per_page=100&page={page}")
            if not isinstance(data, list) or any(not isinstance(x, dict) for x in data):
                raise Blocked("incomplete GitHub list")
            result.extend(data)
            if 'rel="next"' not in link:
                return result
        raise Blocked("GitHub pagination limit reached")


def require(value, reason):
    if not value:
        raise Blocked(reason)


def member_owner(api):
    _, m = api.get(f"/user/memberships/orgs/{ORG}")
    require(isinstance(m, dict) and m.get("state") == "active" and m.get("role") == "admin",
            "active organization owner identity not verified")


def read_team(api):
    member_owner(api)
    teams = [t for t in api.list(ROOT) if t.get("slug") == TEAM]
    require(len(teams) <= 1, "duplicate team slug")
    status, t = api.get(f"{ROOT}/{TEAM}", expected=(200, 404))
    if not teams:
        require(status == 404, "team enumeration disagrees with lookup")
        return None
    require(status == 200 and isinstance(t, dict) and t.get("id") == teams[0].get("id")
            and type(t.get("id")) is int and t.get("slug") == TEAM
            and t.get("privacy") == "closed" and t.get("parent") is None,
            "existing team identity/privacy/parent not verified")
    require(not api.list(f"{ROOT}/{TEAM}/teams"), "team has child teams; cannot safely manage")
    return t


def repo_role(api, repo):
    return api.get(f"{ROOT}/{TEAM}/repos/{ORG}/{repo}", expected=(200, 404),
                   accept="application/vnd.github.v3.repository+json")


def exact_write(record, expected_id):
    p = record.get("permissions") if isinstance(record, dict) else None
    return (isinstance(p, dict) and record.get("id") == expected_id and
            p.get("push") is True and p.get("admin") is False and
            p.get("maintain") is False and record.get("role_name") in ("write", "push"))


def parse_utc(value):
    try:
        t = datetime.fromisoformat(value.replace("Z", "+00:00"))
        require(t.utcoffset() == timedelta(0), "evidence must be UTC")
        return t
    except (AttributeError, ValueError):
        raise Blocked("invalid evidence time") from None


def validate_activation_register(register, observed_trees):
    """A changed workflow, script or skill tree invalidates the reviewed audit."""
    require(isinstance(register, dict) and register.get("version") == 1 and
            register.get("audit_completed") is True, "activation path audit not complete")
    paths = register.get("paths")
    require(isinstance(paths, list) and all(isinstance(p, dict) for p in paths),
            "activation register malformed")
    ids = [p.get("id") for p in paths]
    require(len(ids) == len(set(ids)) and set(REQUIRED_PATHS) <= set(ids),
            "activation path missing or duplicate")
    for p in paths:
        # Only reviewed non-activation routes can be excepted from revocation.
        state = "verified-nonactivation" if p.get("kind") in ("preview", "staging") else "verified-guarded"
        require(p.get("status") == state and isinstance(p.get("verification"), str)
                and bool(p["verification"].strip()), "activation route unverified")
    reviewed = register.get("reviewed_trees")
    require(isinstance(reviewed, dict) and isinstance(observed_trees, dict) and
            set(reviewed) == set(REVIEWED_TREES) and reviewed == observed_trees and
            all(isinstance(v, str) and re.fullmatch(r"[0-9a-f]{40}", v) for v in reviewed.values()),
            "workflow/script/skill tree changed; repeat activation audit")


def checked_out_trees():
    def rev(ref):
        try:
            return subprocess.check_output(["git", "rev-parse", ref], text=True, timeout=10).strip()
        except (OSError, subprocess.SubprocessError):
            raise Blocked("cannot verify checked-out main tree") from None
    require(os.environ.get("GITHUB_REF") == "refs/heads/main" and
            rev("HEAD") == os.environ.get("GITHUB_SHA"), "grant must use actual reviewed main checkout")
    return {p: rev("HEAD:" + p) for p in REVIEWED_TREES}


def validate_repo(api, registry, repo, now):
    require(registry.get("grants_enabled") is True and registry.get("activation_paths_verified") is True,
            "grants disabled until all activation paths and permission controls are reviewed")
    require(isinstance(repo, str) and re.fullmatch(r"FFC-EX-[A-Za-z0-9.-]+", repo)
            and ".." not in repo, "not a valid exact FFC-EX repository")
    entries = registry.get("repositories")
    require(isinstance(entries, list), "registry malformed")
    matches = [x for x in entries if isinstance(x, dict) and x.get("repository") == repo]
    require(len(matches) == 1, "repository not uniquely approved in reviewed registry")
    e = matches[0]
    require(type(e.get("repo_id")) is int and all(e.get(k) is True for k in GATES),
            "repository eligibility or permission gates unverified")
    checked = parse_utc(e.get("checked_at"))
    require(timedelta(0) <= now - checked <= MAX_AGE, "repository approval evidence stale or future")
    require(isinstance(e.get("default_head_sha"), str) and re.fullmatch(r"[0-9a-f]{40}", e["default_head_sha"]),
            "reviewed default head not pinned")
    _, r = api.get(f"/repos/{ORG}/{repo}")
    require(isinstance(r, dict) and r.get("full_name") == f"{ORG}/{repo}" and r.get("id") == e["repo_id"]
            and r.get("visibility") == "public" and r.get("archived") is False
            and r.get("disabled") is False and r.get("has_pages") is True, "repo identity/state changed")
    branch = r.get("default_branch")
    require(isinstance(branch, str) and branch, "default branch unknown")
    _, b = api.get(f"/repos/{ORG}/{repo}/branches/{quote(branch, safe='')}")
    require(isinstance(b, dict) and b.get("commit", {}).get("sha") == e["default_head_sha"]
            and b.get("protected") is True, "default branch changed or unprotected")
    _, tree = api.get(f"/repos/{ORG}/{repo}/git/trees/{e['default_head_sha']}?recursive=1")
    require(isinstance(tree, dict) and tree.get("truncated") is False and isinstance(tree.get("tree"), list)
            and not any(item.get("path", "").casefold().split("/")[-1] == "cname" for item in tree["tree"]),
            "CNAME found or source scan incomplete")
    _, pages = api.get(f"/repos/{ORG}/{repo}/pages")
    require(isinstance(pages, dict) and "cname" in pages and pages["cname"] is None
            and pages.get("status") == "built" and
            pages.get("html_url", "").casefold().rstrip("/") == f"https://freeforcharity.github.io/{repo}".casefold(),
            "default-preview-only Pages status not verified")
    return e


def run(api, registry, action, repo, dry, now, path_register=None, observed_trees=None):
    require(type(dry) is bool and registry.get("version") == 1 and registry.get("team_slug") == TEAM,
            "registry or dry-run invalid")
    require(action in ("audit", "create", "grant"), "unknown action")
    require(action == "grant" or not repo, "repository input only permitted for grant")
    t = read_team(api)
    if action == "audit":
        if not t:
            return {"action": "audit", "team_exists": False, "repositories": []}
        attached = api.list(f"{ROOT}/{TEAM}/repos")
        return {"action": "audit", "team_exists": True, "team_id": t["id"],
                "repository_count": len(attached),
                "public_repositories": [a.get("full_name") for a in attached if a.get("visibility") == "public"],
                "nonpublic_or_unknown_count": sum(a.get("visibility") != "public" for a in attached)}
    if action == "create":
        if t:
            return {"action": "create", "already_exists": True, "team_id": t["id"]}
        if dry:
            return {"action": "create", "would_create": TEAM, "dry_run": True}
        _, created, _ = api.call("POST", ROOT, {"name": TEAM, "privacy": "closed",
                         "description": "Verified FFC pre-deployment volunteer access; scoped repository grants only."}, expected=(201,))
        t = read_team(api)
        require(t and isinstance(created, dict) and t["id"] == created.get("id")
                and not api.list(f"{ROOT}/{TEAM}/repos"), "created team postcheck failed")
        return {"action": "create", "team_id": t["id"], "repository_count": 0}
    require(t is not None and type(registry.get("team_id")) is int and t["id"] == registry["team_id"],
            "team not created and pinned by reviewed registry")
    require(registry.get('grants_enabled') is True and registry.get('activation_paths_verified') is True,
            'grants disabled until all activation paths and permission controls are reviewed')
    validate_activation_register(path_register, observed_trees)
    e = validate_repo(api, registry, repo, now)
    attached = api.list(f"{ROOT}/{TEAM}/repos")
    attached_ids = {a.get("id") for a in attached}
    allowed_ids = {x.get("repo_id") for x in registry["repositories"] if isinstance(x, dict)}
    require(None not in attached_ids and attached_ids <= allowed_ids, "unexpected team repository association; audit first")
    status, current = repo_role(api, repo)
    if status == 200:
        require(exact_write(current, e["repo_id"]) and e["repo_id"] in attached_ids,
                "existing association is not exact Write; manual review")
        return {"action": "grant", "repository": repo, "already_write": True}
    require(e["repo_id"] not in attached_ids, "team repo list disagrees with lookup")
    if dry:
        return {"action": "grant", "repository": repo, "would_grant": "write", "dry_run": True}
    path = f"{ROOT}/{TEAM}/repos/{ORG}/{repo}"
    # Only rollback the association proven absent before this run. If a PUT or
    # verification fails ambiguously, recheck under the same owner gate.
    try:
        api.call("PUT", path, {"permission": "push"}, expected=(204,))
        status, current = repo_role(api, repo)
        require(status == 200 and exact_write(current, e["repo_id"]), "grant role postcheck failed")
        require(e["repo_id"] in {a.get("id") for a in api.list(f"{ROOT}/{TEAM}/repos")},
                "grant list postcheck failed")
    except Blocked:
        try:
            api.call("DELETE", path, expected=(204, 404))
            status, _ = repo_role(api, repo)
            require(status == 404 and e["repo_id"] not in
                    {a.get("id") for a in api.list(f"{ROOT}/{TEAM}/repos")},
                    "rollback could not be verified")
        except Blocked:
            raise Blocked("grant verification failed; rollback unverified, owner intervention required") from None
        raise Blocked("grant verification failed; new team association rolled back and verified absent") from None
    return {"action": "grant", "repository": repo, "verified_role": "write"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--action", choices=("audit", "create", "grant"), required=True)
    parser.add_argument("--repo", default="")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        registry = json.loads(Path("config/predeployment-volunteer-sites.json").read_text())
        if args.apply and os.environ.get("GITHUB_REF") != "refs/heads/main":
            raise Blocked("live execution only on reviewed default branch")
        path_register = json.loads(Path("config/predeployment-activation-paths.json").read_text())
        observed_trees = checked_out_trees() if args.action == "grant" else None
        result = run(GitHub(os.environ.get("GH_TOKEN")), registry, args.action, args.repo,
                     not args.apply, datetime.now(timezone.utc), path_register, observed_trees)
        print(json.dumps(result, indent=2))
        return 0
    except (Blocked, ValueError, TypeError, AttributeError, OSError) as exc:
        print(f"::error::{exc if isinstance(exc, Blocked) else 'invalid or unavailable input'}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
