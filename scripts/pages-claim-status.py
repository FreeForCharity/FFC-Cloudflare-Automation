#!/usr/bin/env python3
"""List the organization's GitHub Pages domains that nobody has claimed yet, and confirm claims.

Used by workflow 129, first job. Needs no secret: the job's own token reads every public repo.

A "claimed" domain is one GitHub calls verified for Pages. Unclaimed, any GitHub account can take
the name the moment our site lets go of it. GitHub gives the code for a claim on the organization's
Pages settings page only. Neither API returns it (checked 2026-12-30): REST has no such endpoint,
and GraphQL's `VerifiableDomain` belongs to the organization's profile badge, which is a separate
list with separate records. What REST does give is `protected_domain_state` on each repo's Pages
site, and this script reads that.

Three groups, because pressing Verify on the wrong name takes a live site down:

- claim: a repo of ours holds the domain and it points at GitHub. Safe to claim.
- check_first: a repo of ours holds it, but GitHub does not serve it (another host still does, or
  the site is down).
- do_not_claim: a FFC-EX-<domain> repo exists, the domain points at GitHub, and no repo of ours
  holds it. Another GitHub account serves that site, or nobody does.

Output: JSON on stdout, the human log on stderr, Markdown to --summary when given.
Exit 0 when every repo was read (and every --confirm domain is claimed), 1 otherwise.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import http.client
import importlib.util
import json
import pathlib
import re
import socket
import sys
import time
import urllib.error
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent


def _load(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


gh = _load("gh_paginate", "gh_paginate.py")
pages_ips = _load("gh_pages_ip_consistency", "check-github-pages-ip-consistency.py")

ATTEMPTS = 3
WORKERS = 8
WEB_TIMEOUT = 10
_NAMED = re.compile(r"FFC-EX-((?:[a-z0-9-]+\.)+[a-z]{2,63})", re.IGNORECASE)
_DOMAIN = re.compile(r"(?:[a-z0-9-]+\.)+[a-z]{2,63}")


def log(message: str) -> None:
    print(message, file=sys.stderr)


def claim_name(cname: str) -> str:
    """The name to enter on GitHub: a claim covers a domain and its immediate subdomains."""
    name = cname.lower().rstrip(".")
    return name.removeprefix("www.")


def github_ips() -> set[str]:
    """GitHub Pages' addresses, from the one file in this repo that holds them."""
    text = (HERE.parent / pages_ips.PS_LIB).read_text(encoding="utf-8")
    ipv4, ipv6, _ = pages_ips.parse_ps_targets(text)
    return set(ipv4) | {ip.lower() for ip in ipv6}


def resolve(domain: str) -> set[str]:
    """The domain's addresses. Empty when it has none; an unreachable resolver raises."""
    try:
        rows = socket.getaddrinfo(domain, 443, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        if exc.errno in (socket.EAI_NONAME, getattr(socket, "EAI_NODATA", socket.EAI_NONAME)):
            return set()
        raise
    return {row[4][0].lower() for row in rows}


def answered_by_github(domain: str) -> bool:
    """Whether GitHub answers for the site. A proxy hides its address, not GitHub's request id."""
    request = urllib.request.Request(f"https://{domain}/", headers={"User-Agent": "ffc-claim-status"})
    try:
        with urllib.request.urlopen(request, timeout=WEB_TIMEOUT) as answer:
            return "x-github-request-id" in answer.headers
    except urllib.error.HTTPError as exc:
        return "x-github-request-id" in exc.headers
    except (OSError, ValueError, http.client.HTTPException):
        return False


def points_at(domain: str, ips: set[str], resolver=resolve, web=answered_by_github) -> str:
    try:
        found = resolver(domain)
    except OSError:
        return "unknown"
    if not found:
        return "nothing"
    return "github" if found <= ips or web(domain) else "elsewhere"


def read_pages(org: str, repo: str, runner=gh.run_gh, sleep=time.sleep) -> dict:
    """One repo's Pages site. Raises RuntimeError rather than report an unread site as unclaimed."""
    err = ""
    for attempt in range(ATTEMPTS):
        if attempt:
            sleep(2**attempt)
        rc, out, err = runner(["gh", "api", f"repos/{org}/{repo}/pages"])
        if rc == 0:
            page = json.loads(out)
            if "protected_domain_state" not in page:
                raise RuntimeError("GitHub's answer has no protected_domain_state")
            return page
        if "HTTP 404" in err:
            break
    raise RuntimeError(err.strip()[:200] or "no answer")


def collect(org: str, runner=gh.run_gh, sleep=time.sleep) -> tuple[list[dict], list[dict], list[str]]:
    """(repos, sites with a custom domain, repos that could not be read)."""
    repos = gh.paginate(f"orgs/{org}/repos?type=public", runner=runner).items
    with_pages = [r["name"] for r in repos if r.get("has_pages")]
    sites, unread = [], []
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
        jobs = {name: pool.submit(read_pages, org, name, runner, sleep) for name in with_pages}
        for name, job in jobs.items():
            try:
                page = job.result()
            except (RuntimeError, ValueError) as exc:
                log(f"::error::{name}: could not read its Pages site: {exc}")
                unread.append(name)
                continue
            if page.get("cname"):
                sites.append(
                    {
                        "repo": name,
                        "domain": claim_name(page["cname"]),
                        "state": page["protected_domain_state"] or "never claimed",
                    }
                )
    return repos, sites, unread


def classify(
    repos: list[dict], sites: list[dict], ips: set[str], resolver=resolve, web=answered_by_github
) -> dict:
    held = {s["domain"] for s in sites}
    ours = sorted((s for s in sites if s["state"] != "verified"), key=lambda s: s["domain"])
    named = []
    for repo in sorted(repos, key=lambda r: r["name"].lower()):
        match = _NAMED.fullmatch(repo["name"])
        if match and claim_name(match[1]) not in held:
            named.append({"repo": repo["name"], "domain": claim_name(match[1])})
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
        look = {
            s["domain"]: pool.submit(points_at, s["domain"], ips, resolver, web)
            for s in [*ours, *named]
        }
        target = {domain: job.result() for domain, job in look.items()}
    report: dict = {
        "claimed": sorted(
            (s for s in sites if s["state"] == "verified"), key=lambda s: s["domain"]
        ),
        "claim": [],
        "check_first": [],
        "do_not_claim": [s for s in named if target[s["domain"]] == "github"],
    }
    for site in ours:
        where = target[site["domain"]]
        report["claim" if where == "github" else "check_first"].append({**site, "points_at": where})
    return report


def markdown(report: dict, org: str) -> str:
    lines = ["### Domain claims on GitHub Pages", "", f"{len(report['claimed'])} claimed.", ""]
    if report["claim"]:
        lines += [
            f"**{len(report['claim'])} to claim.** Enter each one at",
            "",
            f"https://github.com/organizations/{org}/settings/pages",
            "",
            "```text",
            *(s["domain"] for s in report["claim"]),
            "```",
            "",
        ]
    else:
        lines += ["Nothing is waiting to be claimed.", ""]
    if report["check_first"]:
        lines += [
            "**Look before claiming.** Our repo holds these, but GitHub doesn't serve them yet.",
            "",
            *(
                f"- {s['domain']} (`{s['repo']}`, points at: {s['points_at']}, {s['state']})"
                for s in report["check_first"]
            ),
            "",
        ]
    if report["do_not_claim"]:
        lines += [
            "**Do not claim.** GitHub serves these, but no public repo of ours holds them. "
            "Pressing Verify takes the site down if another account serves it.",
            "",
            *(f"- {s['domain']} (`{s['repo']}`)" for s in report["do_not_claim"]),
            "",
        ]
    if report["unread"]:
        lines += ["**Could not read:** " + ", ".join(f"`{r}`" for r in report["unread"]), ""]
    if report["confirm"]:
        lines += ["**Asked to confirm:**", ""]
        lines += [f"- {d}: {state}" for d, state in report["confirm"].items()]
        lines += [""]
    return "\n".join(lines)


def main(
    argv: list[str] | None = None,
    runner=gh.run_gh,
    resolver=resolve,
    web=answered_by_github,
    sleep=time.sleep,
) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--org", default="FreeForCharity", help="GitHub organization")
    ap.add_argument("--confirm", default="", help="domains that must be claimed by now")
    ap.add_argument("--summary", help="append the Markdown report to this file")
    args = ap.parse_args(argv)

    asked = [claim_name(d) for d in re.split(r"[\s,]+", args.confirm) if d]
    bad = [d for d in asked if not _DOMAIN.fullmatch(d)]
    if bad:
        log("::error::not a domain name: " + ", ".join(bad))
        return 1

    try:
        repos, sites, unread = collect(args.org, runner, sleep)
    except gh.GhPaginationError as exc:
        log(f"::error::could not list the organization's repos: {exc}")
        return 1
    report = {**classify(repos, sites, github_ips(), resolver, web), "unread": unread}
    states = {s["domain"]: s["state"] for s in sites}
    report["confirm"] = {d: states.get(d, "no public repo of ours holds it") for d in asked}

    print(json.dumps(report, indent=2))
    if args.summary:
        with open(args.summary, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(markdown(report, args.org) + "\n")
    unconfirmed = [d for d, state in report["confirm"].items() if state != "verified"]
    for domain in unconfirmed:
        log(f"::error::{domain} is not claimed: {report['confirm'][domain]}")
    return 1 if unread or unconfirmed else 0


if __name__ == "__main__":
    sys.exit(main())
