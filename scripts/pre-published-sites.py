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

  python3 scripts/pre-published-sites.py            # report only, changes nothing
  python3 scripts/pre-published-sites.py --check    # same, and exit 1 when the team is out of date
  python3 scripts/pre-published-sites.py --apply    # make the team, add and remove sites

It changes which repositories this one team reaches, and nothing else. Who is in the team is
workflow 754's job. Anybody's own access, other teams, DNS and Pages are never touched.

GH_TOKEN needs organization members read for a report; --apply needs the writer PAT that 754 and
729 use. PAGES_TOKEN (default GH_TOKEN) reads the Pages settings of public repositories, which the
job's own token can do (workflow 129 does the same).

Exit 0 when the report is complete (and, with --apply, the team matches it), 1 otherwise.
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
from urllib.request import HTTPRedirectHandler, Request, build_opener

ORG = "FreeForCharity"
CONFIG = pathlib.Path(__file__).resolve().parents[1] / "config" / "pre-published-sites.json"
REPO = re.compile(r"FFC-EX-[A-Za-z0-9.-]+\Z")
ROLES = ("admin", "maintain", "push", "triage", "pull")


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
    if not re.fullmatch(r"[a-z0-9-]+", config["team_slug"]):
        raise Blocked("team_slug in the config is not a team slug")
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


def read_team(api, config):
    """The team's repositories as {name: role}, or None when there is no such team yet."""
    slug = config["team_slug"]
    # A 404 on one team can also mean "may not look", so the whole list decides.
    if slug not in {team.get("slug") for team in api.list(f"/orgs/{ORG}/teams")}:
        return None
    team = {}
    for repo in api.list(f"/orgs/{ORG}/teams/{slug}/repos"):
        granted = repo.get("permissions") or {}
        team[repo["name"]] = next((role for role in ROLES if granted.get(role)), "none")
    return team


def plan(waiting, unreadable, team):
    """(add, remove). A site we could not read is neither added nor removed."""
    unknown = {name for name, _ in unreadable}
    team = team or {}
    add = [name for name in waiting if team.get(name) != "push"]
    remove = sorted(set(team) - set(waiting) - unknown, key=str.casefold)
    return add, remove


def apply(api, config, add, remove, team):
    slug = config["team_slug"]
    if team is None:
        api.call(
            "POST",
            f"/orgs/{ORG}/teams",
            {
                "name": config["team_name"],
                "description": config["team_description"],
                "privacy": "closed",
            },
            expected=(201,),
        )
    # Live sites go out first, so a run that stops halfway has done the part that matters most.
    for name in remove:
        api.call("DELETE", f"/orgs/{ORG}/teams/{slug}/repos/{ORG}/{name}", expected=(204,))
    for name in add:
        api.call(
            "PUT",
            f"/orgs/{ORG}/teams/{slug}/repos/{ORG}/{name}",
            {"permission": "push"},
            expected=(204,),
        )


def report(config, waiting, left_out, unreadable, team, add, remove, applied):
    def site(name):
        return f"[{name[7:]}](https://github.com/{ORG}/{name}) ([preview](https://freeforcharity.github.io/{name}/))"

    done = "Added" if applied else "To add"
    gone = "Taken out" if applied else "To take out"
    out = [
        f"# {config['team_name']}: {len(waiting)} sites not live yet",
        "",
        f"- **{done}:** {len(add)}",
        f"- **{gone} (live now, or on the stay-out list):** {len(remove)}",
        f"- **Left out on purpose:** {len(left_out)}",
    ]
    if team is None:
        out.append(f"- The team {'was made by this run' if applied else 'does not exist yet'}.")
    if unreadable:
        out.append(f"- **Could not be read, so left as they were:** {len(unreadable)}")
    for title, rows in (
        (gone, [f"- {name}" for name in remove]),
        (done, [f"- {site(name)}" for name in add]),
        ("Could not be read", [f"- {name}: {why}" for name, why in unreadable]),
        ("Left out on purpose", [f"- {name}: {why}" for name, why in left_out]),
        ("Every site not live yet", [f"- {site(name)}" for name in waiting]),
    ):
        if rows:
            out += ["", f"## {title}", "", *rows]
    return "\n".join(out) + "\n"


def run(api, config, mode):
    waiting, left_out, unreadable = classify(api, config)
    if not waiting:
        raise Blocked("found no site at all that is not live yet, which cannot be right")
    team = read_team(api, config)
    add, remove = plan(waiting, unreadable, team)
    if mode == "apply":
        apply(api, config, add, remove, team)
        left = plan(waiting, unreadable, read_team(api, config))
        if left != ([], []):
            raise Blocked(f"the team still differs from the list after the run: {left}")
    text = report(config, waiting, left_out, unreadable, team, add, remove, mode == "apply")
    problems = [f"could not read {name}: {why}" for name, why in unreadable]
    # The daily check has nothing to keep true until the team exists.
    if mode == "check" and team is not None and (add or remove):
        problems.append(
            f"the team is out of date: {len(remove)} to take out, {len(add)} to add. "
            "Run workflow 761 with dry_run=false."
        )
    return text, problems


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check", action="store_true", help="exit 1 when the team is out of date")
    group.add_argument("--apply", action="store_true", help="make the team match")
    args = parser.parse_args(argv)
    mode = "apply" if args.apply else "check" if args.check else "report"
    try:
        api = GitHub(os.environ.get("GH_TOKEN"), os.environ.get("PAGES_TOKEN"))
        text, problems = run(api, load_config(), mode)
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
