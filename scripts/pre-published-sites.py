#!/usr/bin/env python3
"""Keep one GitHub team equal to the FFC charity sites that are not live yet.

Clarke, 2027-01-02: new volunteers start in "a new pre published group that shows all the sites
that are on a GitHub pages URL and not live yet". The team holds Write on those repositories, so a
new volunteer can work on any of them. A live site is never in it.

A site belongs in the team when its FFC-EX repository is public, not archived, has GitHub Pages
on, and Pages has no address of its own for it (or only a `staging.` one). Such a site can only be
reached at freeforcharity.github.io. The moment workflow 120, or anybody by any other route,
connects the real domain, the site stops qualifying. `stay_out` in config/pre-published-sites.json
lists the few that qualify and must still be left out.

Two things come before a volunteer reaches a site ("Get the group ready and safe", 2027-01-02):

- No saved key. Anybody with Write can read every Actions key their site's workflows can, without
  a review: the repository's own, the organization's that are shared with it, and an environment's
  that waits for no reviewer. A site with one is left out and the key is reported by name. Only
  names are ever read; GitHub does not hand out values.
- An approver. Each site gets a branch rule: a pull request needs the approval of the
  `site-approvers` team, which gets Write there because GitHub counts no other approval. Site
  managers (Maintain) and FFC's admins are exempt, so they merge as before.

  python3 scripts/pre-published-sites.py                  # report only, changes nothing
  python3 scripts/pre-published-sites.py --check          # same, exit 1 when something is wrong
  python3 scripts/pre-published-sites.py --apply          # make it so
  ... --only example.org                                  # the same for one site, the trial
  ... --apply --take-out [--only example.org]             # the undo: no site, or not this one

It changes which repositories these two teams reach, and that one rule. Who is in a team is
workflow 754's job. Anybody's own access, other teams, DNS and Pages are never touched.

GH_TOKEN needs organization members read for a report; --apply needs the writer PAT that 754 and
729 use, and it must be able to list keys: a site whose keys cannot be listed is not added.
PAGES_TOKEN (default GH_TOKEN) reads the Pages settings of public repositories, which the job's own
token can do (workflow 129 does the same).

Exit 0 when nothing is wrong (and, with --apply, GitHub shows the result), 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import sys
import time
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener

ORG = "FreeForCharity"
CONFIG = pathlib.Path(__file__).resolve().parents[1] / "config" / "pre-published-sites.json"
REPO = re.compile(r"FFC-EX-[A-Za-z0-9.-]+\Z")


class Blocked(Exception):
    """An error safe to print: it never carries a token or a response body."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class GitHub:
    def __init__(self, token, pages_token=None):
        if not token:
            raise Blocked("GH_TOKEN is missing")
        self.token = token
        self.pages_token = pages_token or token
        self.opener = build_opener(NoRedirect())

    def call(self, method, path, data=None, expected=(200,), token=None):
        req = Request(
            "https://api.github.com" + path,
            data=None if data is None else json.dumps(data).encode(),
            method=method,
            headers={
                "Authorization": f"Bearer {token or self.token}",
                "Accept": "application/vnd.github+json",
                "Content-Type": "application/json",
                "User-Agent": "ffc-pre-published-sites",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        for attempt in (1, 2, 3):
            try:
                with self.opener.open(req, timeout=30) as resp:
                    status, raw = resp.status, resp.read()
            except HTTPError as exc:
                status, raw = exc.code, b""
            except OSError:
                status, raw = 0, b""
            # Only a broken answer is worth asking again. 4xx is an answer.
            if status and status < 500:
                break
            time.sleep(2 * attempt)
        if status not in expected:
            raise Blocked(f"GitHub answered HTTP {status or 'nothing'} to {method} {path.split('?')[0]}")
        try:
            return status, json.loads(raw) if raw else None
        except ValueError:
            raise Blocked("GitHub sent an answer that is not JSON") from None

    def list(self, path):
        rows = []
        for page in range(1, 51):
            sep = "&" if "?" in path else "?"
            _, data = self.call("GET", f"{path}{sep}per_page=100&page={page}")
            if not isinstance(data, list):
                raise Blocked(f"GitHub sent no list for {path}")
            rows += data
            if len(data) < 100:
                return rows
        raise Blocked(f"the list at {path} did not end")

    def pages(self, repo):
        return self.call(
            "GET", f"/repos/{ORG}/{repo}/pages", expected=(200, 404), token=self.pages_token
        )


def load_config(path=CONFIG):
    config = json.loads(path.read_text(encoding="utf-8"))
    for key in ("team_slug", "approvers_team_slug"):
        if not re.fullmatch(r"[a-z0-9-]+", config[key]):
            raise Blocked(f"{key} in the config is not a team slug")
    for repo, reason in config["stay_out"].items():
        if not REPO.fullmatch(repo) or not str(reason).strip():
            raise Blocked(f"stay_out needs an exact FFC-EX name and a reason: {repo}")
    return config


def classify(api, config):
    """Split FFC's charity repositories into waiting, left out and unreadable."""
    stay_out = {name.casefold(): reason for name, reason in config["stay_out"].items()}
    waiting, left_out, unreadable = [], [], []
    for repo in api.list(f"/orgs/{ORG}/repos?type=public"):
        name = repo.get("name") or ""
        if not REPO.fullmatch(name) or repo.get("archived") or repo.get("private") is not False:
            continue
        if not repo.get("has_pages"):
            continue
        try:
            status, pages = api.pages(name)
        except Blocked as exc:
            unreadable.append((name, str(exc)))
            continue
        if status == 404 or not isinstance(pages, dict) or "cname" not in pages:
            unreadable.append((name, "GitHub gave no Pages settings"))
            continue
        domain = (pages["cname"] or "").casefold()
        if domain and not domain.startswith("staging."):
            continue
        if name.casefold() in stay_out:
            left_out.append((name, stay_out[name.casefold()]))
        else:
            waiting.append(name)
    key = str.casefold
    return sorted(waiting, key=key), sorted(left_out), sorted(unreadable)


def saved_keys(api, repo):
    """Names of the Actions keys somebody with Write on this repository can reach.

    Dependabot's and Codespaces' own key lists are separate and are not read here.
    """
    base = f"/repos/{ORG}/{repo}"
    found = []
    for path, where in (
        (f"{base}/actions/secrets", "this site"),
        (f"{base}/actions/organization-secrets", "the whole organization"),
    ):
        _, data = api.call("GET", f"{path}?per_page=100")
        found += [(key["name"], where) for key in data["secrets"]]
    _, data = api.call("GET", f"{base}/environments?per_page=100")
    for env in data["environments"]:
        # A key behind a reviewer is not handed to a job until that person says yes.
        if any(rule.get("type") == "required_reviewers" for rule in env["protection_rules"]):
            continue
        _, keys = api.call("GET", f"{base}/environments/{quote(env['name'], safe='')}/secrets?per_page=100")
        found += [(key["name"], f"environment {env['name']}") for key in keys["secrets"]]
    return found


def approver_rule(config, team_id):
    """The branch rule each site carries while volunteers can reach it."""
    return {
        "name": config["rule_name"],
        "target": "branch",
        "enforcement": "active",
        "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
        # GitHub's own numbers for the roles Admin (5) and Maintain (2). Write is 4 and must never
        # be here. "exempt" means the rule is not run for them at all.
        "bypass_actors": [
            {"actor_id": role, "actor_type": "RepositoryRole", "bypass_mode": "exempt"}
            for role in (5, 2)
        ],
        "rules": [
            {
                "type": "pull_request",
                "parameters": {
                    "allowed_merge_methods": ["merge"],
                    # A change pushed after the approval needs a new one.
                    "dismiss_stale_reviews_on_push": True,
                    "require_code_owner_review": False,
                    "require_last_push_approval": False,
                    "required_approving_review_count": 1,
                    "required_review_thread_resolution": True,
                    "required_reviewers": [
                        {
                            # .gitignore syntax: every file, dotfiles and folders included.
                            "file_patterns": ["*"],
                            "minimum_approvals": 1,
                            "reviewer": {"id": team_id, "type": "Team"},
                        }
                    ],
                },
            }
        ],
    }


def rule_holds(found, config, team_id):
    """Whether a rule GitHub shows us does what approver_rule asks."""
    want = approver_rule(config, team_id)
    if any(found.get(key) != want[key] for key in ("target", "enforcement", "conditions")):
        return False
    # GitHub shows who is exempt only to somebody who may edit the rule.
    if "bypass_actors" in found:
        pairs = [
            {(a["actor_type"], a["actor_id"], a["bypass_mode"]) for a in rule["bypass_actors"]}
            for rule in (found, want)
        ]
        if pairs[0] != pairs[1]:
            return False
    rules = {rule["type"]: rule.get("parameters") or {} for rule in found.get("rules") or []}
    got, asked = rules.get("pull_request"), want["rules"][0]["parameters"]
    return bool(got) and all(got.get(key) == value for key, value in asked.items())


def read_rule(api, config, repo):
    """The site's approver rule in full, or None."""
    base = f"/repos/{ORG}/{repo}/rulesets"
    for rule in api.list(f"{base}?includes_parents=false"):
        if rule.get("name") == config["rule_name"]:
            return api.call("GET", f"{base}/{rule['id']}")[1]
    return None


def read_team(api, slug):
    """{"id", "repos"} of a team, or None when there is no such team yet."""
    # A 404 on one team can also mean "may not look", so the whole list decides.
    for team in api.list(f"/orgs/{ORG}/teams"):
        if team.get("slug") == slug:
            repos = {repo["name"] for repo in api.list(f"/orgs/{ORG}/teams/{slug}/repos")}
            return {"id": team["id"], "repos": repos}
    return None


def look(api, config, only=None, take_out=False, strict=False):
    """Read everything and decide. Changes nothing.

    strict is the live run: there, a key list that cannot be read keeps the site out.
    """
    waiting, left_out, unreadable = classify(api, config)
    if not waiting:
        raise Blocked("found no site at all that is not live yet, which cannot be right")
    volunteers = read_team(api, config["team_slug"])
    approvers = read_team(api, config["approvers_team_slug"])
    inside = volunteers["repos"] if volunteers else set()
    reached = inside | (approvers["repos"] if approvers else set())
    unknown = {name for name, _ in unreadable}
    if only:
        match = {n.casefold(): n for n in [*waiting, *reached, *unknown]}.get(f"ffc-ex-{only}".casefold())
        if not match:
            raise Blocked(f"{only} is not a site that is waiting to go live, or it is on the stay-out list")
    scope = {match} if only else None

    def chosen(names):
        return {name for name in names if scope is None or name in scope}

    keys, no_list = {}, {}
    for name in [] if take_out else sorted(chosen(waiting)):
        try:
            found = saved_keys(api, name)
        except (Blocked, KeyError, TypeError) as exc:
            no_list[name] = str(exc) if isinstance(exc, Blocked) else "GitHub sent no key list"
            continue
        if found:
            keys[name] = found
    ready = set() if take_out else chosen(waiting) - set(keys)
    if strict:
        ready -= set(no_list)
        unknown |= set(no_list)
    bare = set()
    if approvers:
        for name in sorted(ready):
            rule = read_rule(api, config, name)
            if rule is None or not rule_holds(rule, config, approvers["id"]):
                bare.add(name)
    return {
        "waiting": waiting,
        "left_out": left_out,
        "unreadable": unreadable,
        "volunteers": volunteers,
        "approvers": approvers,
        "keys": keys,
        "no_list": no_list,
        "ready": ready,
        "bare": bare,
        "add": ready - inside,
        "remove": chosen(inside) - ready - unknown,
        # A site that left the volunteers' team when it went live still has these two.
        "tidy": chosen(reached - inside) - ready - unknown,
    }


def by_name(names):
    return sorted(names, key=str.casefold)


def write_rule(api, config, repo, team_id):
    base = f"/repos/{ORG}/{repo}/rulesets"
    rule = read_rule(api, config, repo)
    if rule is not None and rule_holds(rule, config, team_id):
        return
    wanted = approver_rule(config, team_id)
    if rule is None:
        api.call("POST", base, wanted, expected=(201,))
    else:
        api.call("PUT", f"{base}/{rule['id']}", wanted)
    rule = read_rule(api, config, repo)
    if rule is None or not rule_holds(rule, config, team_id):
        raise Blocked(f"{repo}: GitHub does not show the approver rule as it was asked for")


def apply(api, config, seen):
    def team_repo(slug, name):
        return f"/orgs/{ORG}/teams/{slug}/repos/{ORG}/{name}"

    volunteers, approvers = config["team_slug"], config["approvers_team_slug"]
    # Out first, and volunteers before the rule, so nobody is ever in without it.
    for name in by_name(seen["remove"] | seen["tidy"]):
        if name in seen["remove"]:
            api.call("DELETE", team_repo(volunteers, name), expected=(204,))
        if seen["approvers"] and name in seen["approvers"]["repos"]:
            api.call("DELETE", team_repo(approvers, name), expected=(204,))
        rule = read_rule(api, config, name)
        if rule is not None:
            api.call("DELETE", f"/repos/{ORG}/{name}/rulesets/{rule['id']}", expected=(204,))
    if not seen["ready"]:
        return
    if seen["approvers"] is None:
        raise Blocked(f"there is no {approvers} team yet, so nobody could approve. Make it with workflow 754")
    people = api.list(f"/orgs/{ORG}/teams/{approvers}/members")
    if len(people) < 2:
        raise Blocked(f"{approvers} needs two people, because nobody approves their own work")
    if seen["volunteers"] is None:
        api.call(
            "POST",
            f"/orgs/{ORG}/teams",
            {"name": config["team_name"], "description": config["team_description"], "privacy": "closed"},
            expected=(201,),
        )
    # Every site, not only the new ones: it is the same call, and it puts a role that somebody
    # changed by hand back to Write.
    for name in by_name(seen["ready"]):
        write_rule(api, config, name, seen["approvers"]["id"])
        for slug in (approvers, volunteers):
            api.call("PUT", team_repo(slug, name), {"permission": "push"}, expected=(204,))


def report(config, seen, mode):
    def site(name):
        return f"[{name[7:]}](https://github.com/{ORG}/{name}) ([preview](https://freeforcharity.github.io/{name}/))"

    applied = mode == "apply"
    done, gone = ("Added", "Taken out") if applied else ("To add", "To take out")
    organization = sorted({k for found in seen["keys"].values() for k, where in found if where == "the whole organization"})
    out = [
        f"# {config['team_name']}: {len(seen['waiting'])} sites not live yet",
        "",
        f"- **{done}:** {len(seen['add'])}",
        f"- **{gone} (live, left out, or has a saved key):** {len(seen['remove'])}",
        f"- **Kept out because of a saved key:** {len(seen['keys'])}",
        f"- **Approver rule {'written' if applied else 'to write'}:** {len(seen['bare'])}",
        f"- **Left out on purpose:** {len(seen['left_out'])}",
    ]
    if seen["tidy"]:
        out.append(f"- **Live now, approver rule {'removed' if applied else 'still to remove'}:** {len(seen['tidy'])}")
    if seen["approvers"] is None:
        out.append(f"- There is no `{config['approvers_team_slug']}` team yet. Make it first, with workflow 754.")
    if seen["volunteers"] is None:
        out.append(f"- There was no `{config['team_slug']}` team {'before this run' if applied else 'yet'}.")
    if seen["no_list"]:
        out.append(
            f"- **Keys not checked on {len(seen['no_list'])} sites**, because this credential may not list them. "
            + ("They were left as they were." if applied else "The live run checks with its own, and adds no site it cannot check.")
        )
    if organization:
        out += [
            "",
            "## Keys shared with these sites by the whole organization",
            "",
            *[f"- `{name}`" for name in organization],
            "",
            "An organization owner limits each one: organization **Settings**, **Secrets and variables**, "
            "**Actions**, the key, **Repository access**, **Selected repositories**, then only the "
            "repositories whose workflows use it. Then run this again.",
        ]
    for title, rows in (
        ("Kept out because of a saved key", [
            f"- {name}: " + ", ".join(f"`{key}` ({where})" for key, where in found)
            for name, found in sorted(seen["keys"].items())
        ]),
        (gone, [f"- {name}" for name in by_name(seen["remove"])]),
        (done, [f"- {site(name)}" for name in by_name(seen["add"])]),
        ("Could not be read, so left as they were", [f"- {name}: {why}" for name, why in seen["unreadable"]]),
        ("Left out on purpose", [f"- {name}: {why}" for name, why in seen["left_out"]]),
        ("Every site not live yet", [f"- {site(name)}" for name in seen["waiting"]]),
    ):
        if rows:
            out += ["", f"## {title}", "", *rows]
    return "\n".join(out) + "\n"


def run(api, config, mode, only=None, take_out=False):
    seen = look(api, config, only, take_out, strict=mode == "apply")
    problems = [f"could not read {name}: {why}" for name, why in seen["unreadable"]]
    if mode == "apply":
        apply(api, config, seen)
        after = look(api, config, only, take_out, strict=True)
        if after["add"] or after["remove"] or after["tidy"] or after["bare"]:
            raise Blocked("GitHub does not show the result this run asked for. Run it again, or undo it")
        problems += [f"{name} was left as it was, because its keys could not be listed: {why}" for name, why in seen["no_list"].items()]
    # The daily check has nothing to keep true until a site is in the team.
    if mode == "check" and seen["volunteers"] and seen["volunteers"]["repos"]:
        unruled = seen["bare"] & seen["volunteers"]["repos"]
        if seen["approvers"] is None:
            problems.append(f"the {config['approvers_team_slug']} team is gone, so nobody can approve")
        if unruled:
            problems.append(f"no working approver rule on: {', '.join(by_name(unruled))}")
        if seen["add"] or seen["remove"]:
            problems.append(
                f"the team is out of date: {len(seen['remove'])} to take out, {len(seen['add'])} to add. "
                "Run workflow 761 with dry_run=false."
            )
    return report(config, seen, mode), problems


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check", action="store_true", help="exit 1 when something is wrong")
    group.add_argument("--apply", action="store_true", help="make it so")
    parser.add_argument("--take-out", action="store_true", help="undo: take sites out, add none")
    parser.add_argument("--only", default="", help="one site, as its domain")
    args = parser.parse_args(argv)
    mode = "apply" if args.apply else "check" if args.check else "report"
    try:
        api = GitHub(os.environ.get("GH_TOKEN"), os.environ.get("PAGES_TOKEN"))
        text, problems = run(api, load_config(), mode, args.only.strip() or None, args.take_out)
    except Blocked as exc:
        print(f"::error::{exc}")
        return 1
    print(text)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(text)
    for problem in problems:
        print(f"::error::{problem}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
