#!/usr/bin/env python3
"""Add GitHub Pages domain-verification TXT records to many Cloudflare zones in one run.

Used by workflow 129. GitHub proves an organization owns a domain by reading a TXT record at
`_github-pages-challenge-<org>.<domain>`. Verified, no other GitHub account can publish a Pages
site on that domain or on its immediate subdomains. The code for each domain is shown on the
organization's Pages settings page; GitHub has no API for that part. Which domains still need one is
listed by pages-claim-status.py.

Input, one domain per line:

    example.org          0123456789abcdef0123456789abcd
    staging.example.net  abcdef0123456789abcdef01234567

What it will and will not do:
- It writes one kind of record only: a TXT at the challenge name, holding a 30-character hex code.
  The name is built here, never taken from the input, so this lane cannot touch mail or a website.
- It only ADDS. A record that is already there with the same code is reported as `exists`. An older
  code at the same name is left in place and named in the log: GitHub accepts any one that matches.
- It refuses the whole run, before any write, when a line cannot be read, a domain is listed twice,
  no zone in either Cloudflare account holds the domain, or the challenge name is a CNAME.

Output: a JSON verdict on stdout, the human log on stderr. Exit 0 when every record was created or
already existed, 1 otherwise.

Auth: CLOUDFLARE_API_TOKEN_FFC and CLOUDFLARE_API_TOKEN_CM, exported by the
cloudflare-tokens-from-kv action. Each domain's zone is looked up in both accounts.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import pathlib
import re
import sys
import urllib.parse

# The API call, its paging and its total_count check already exist in 128's importer.
_spec = importlib.util.spec_from_file_location(
    "cf_dns_import", pathlib.Path(__file__).with_name("cloudflare-dns-import.py")
)
dns = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dns)

PlanError = dns.PlanError
log = dns.log

ACCOUNTS = ("FFC", "CM")
MAX_DOMAINS = 100
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_DOMAIN = re.compile(rf"(?:{_LABEL}\.)+[a-z]{{2,63}}")
_CODE = re.compile(r"[0-9a-f]{30}")
_ORG = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")


def parse_domains(text: str) -> list[tuple[str, str]]:
    """Parse `<domain> <code>` lines. Raises PlanError naming every bad line."""
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    errors: list[str] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        fields = line.split()
        if not fields or fields[0].startswith("#"):
            continue
        if len(fields) != 2:
            errors.append(f"line {lineno}: expected '<domain> <code>'")
            continue
        domain, code = fields[0].lower(), fields[1]
        if not _DOMAIN.fullmatch(domain):
            errors.append(f"line {lineno}: not a domain name: {domain}")
        elif not _CODE.fullmatch(code):
            errors.append(f"line {lineno}: the code for {domain} is not 30 hex characters")
        elif domain in seen:
            errors.append(f"line {lineno}: {domain} is listed twice")
        else:
            seen.add(domain)
            out.append((domain, code))
    if errors:
        raise PlanError("; ".join(errors))
    if not out:
        raise PlanError("the domain list is empty")
    if len(out) > MAX_DOMAINS:
        raise PlanError(f"{len(out)} domains is more than the {MAX_DOMAINS} one run may write")
    return out


def challenge_name(domain: str, org: str) -> str:
    if not _ORG.fullmatch(org):
        raise PlanError(f"not a GitHub organization name: {org}")
    return f"_github-pages-challenge-{org}.{domain}".lower()


def zone_candidates(domain: str) -> list[str]:
    """Longest first, so a delegated subdomain zone wins over its parent."""
    labels = domain.split(".")
    return [".".join(labels[i:]) for i in range(len(labels) - 1)]


def find_zone(domain: str, tokens: dict[str, str]) -> dict | None:
    for name in zone_candidates(domain):
        for account, token in tokens.items():
            query = "/zones?" + urllib.parse.urlencode({"name": name})
            res = dns._api("GET", query, token)["result"]
            if len(res) == 1:
                return {
                    "id": res[0]["id"],
                    "name": name,
                    "status": res[0].get("status"),
                    "account": account,
                }
    return None


def plan_one(name: str, code: str, existing: list[dict]) -> dict:
    """Decide what one domain needs, from the records already in its zone."""
    here = [r for r in existing if r["name"].lower() == name]
    if any(r["type"] == "CNAME" for r in here):
        raise PlanError(f"{name} is a CNAME, so a TXT cannot be added beside it")
    values = [str(r.get("content", "")).strip('"') for r in here if r["type"] == "TXT"]
    return {
        "action": "exists" if code in values else "create",
        "record": {"type": "TXT", "name": name, "content": code, "ttl": 1},
        "other_codes": len([v for v in values if v != code]),
    }


def build_plan(domains: list[tuple[str, str]], org: str, tokens: dict[str, str]) -> list[dict]:
    plan: list[dict] = []
    errors: list[str] = []
    for domain, code in domains:
        zone = find_zone(domain, tokens)
        if zone is None:
            errors.append(f"{domain}: no zone in either Cloudflare account holds it")
            continue
        try:
            step = plan_one(
                challenge_name(domain, org),
                code,
                dns.fetch_records(zone["id"], tokens[zone["account"]]),
            )
        except PlanError as exc:
            errors.append(str(exc))
            continue
        plan.append({"domain": domain, "zone": zone, **step})
    if errors:
        raise PlanError("; ".join(errors))
    return plan


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--domains-file", required=True, help="file holding '<domain> <code>' lines")
    ap.add_argument("--org", default="FreeForCharity", help="GitHub organization")
    ap.add_argument("--apply", action="store_true", help="create the records (default: plan only)")
    args = ap.parse_args(argv)

    tokens = {a: os.environ.get(f"CLOUDFLARE_API_TOKEN_{a}", "") for a in ACCOUNTS}
    missing = [a for a, t in tokens.items() if not t]
    if missing:
        log("::error::not set: " + ", ".join(f"CLOUDFLARE_API_TOKEN_{a}" for a in missing))
        return 1
    with open(args.domains_file, encoding="utf-8") as fh:
        text = fh.read()

    verdict: dict = {"apply": args.apply}
    try:
        domains = parse_domains(text)
        plan = build_plan(domains, args.org, tokens)
    except (PlanError, RuntimeError) as exc:
        verdict["error"] = str(exc)
        log(f"::error::{exc}")
        print(json.dumps(verdict, indent=2))
        return 1

    results = []
    failed = 0
    for step in plan:
        zone, record = step["zone"], step["record"]
        label = f"{record['name']} (zone {zone['name']}, {zone['account']}, {zone['status']})"
        entry = {"domain": step["domain"], "zone": zone["name"], "name": record["name"]}
        if step["other_codes"]:
            log(f"note      {label}: {step['other_codes']} other TXT value(s) here stay as they are")
        if step["action"] == "exists":
            status = "exists"
        elif not args.apply:
            status = "planned"
        else:
            try:
                dns._api(
                    "POST", f"/zones/{zone['id']}/dns_records", tokens[zone["account"]], record
                )
                status = "created"
            except (RuntimeError, OSError) as exc:
                failed += 1
                status = "failed"
                entry["error"] = str(exc)
                log(f"::error::FAILED {label}: {exc}")
        log(f"{status:<9} {label}")
        results.append({"status": status, **entry})
    verdict["domains"] = len(domains)
    verdict["to_create"] = sum(1 for s in plan if s["action"] == "create")
    verdict["already_present"] = sum(1 for s in plan if s["action"] == "exists")
    verdict["failed"] = failed
    verdict["results"] = results
    print(json.dumps(verdict, indent=2))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
