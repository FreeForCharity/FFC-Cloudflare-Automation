#!/usr/bin/env python3
"""Create many Cloudflare zones and load their DNS records in one approved run, ahead of a move.

Used by workflow 130. A domain whose DNS runs somewhere FFC cannot see (the charity's own
Cloudflare account, a web host, nobody) needs a zone in FFC's Cloudflare that already answers the
same before its nameservers are ever changed. 110 makes one zone per approval and 128 fills one zone
per approval, so 32 domains meant 64 approvals.

Input is one block per domain, each opened by a $ZONE line and followed by the BIND-style lines
that cloudflare-dns-import.py (workflow 128) reads:

    $ZONE example.org
    @                3600  IN  MX   10 mail.example.org.
    www              300   IN  CNAME example.github.io.
    $ZONE empty.example.net

A block with no records is allowed: the domain has no working DNS today and only the zone is wanted.

A second name that only points at the main site takes one more line, `$REDIRECT main.example.org`,
beside records for @ and www. The workflow then writes the redirect rule 111 writes, and turns
Cloudflare's proxy on for those two names, because a rule runs only behind it.

What it will and will not do:
- It creates a missing zone (type full, no auto-import) and ADDS records. It never edits or deletes
  a record, never removes a zone, and never touches a registrar, WHMCS or another account.
- The new zone stays PENDING until somebody changes the domain's nameservers. Nothing visitors or
  mail see changes. A zone that is already active is refused: records there would go live at once.
- It plans EVERY block before the first write and refuses the whole run on any bad line, any
  conflict, a zone that sits in the other FFC token's account, or an address that belongs to
  Cloudflare's own proxy (a public lookup of a proxied name returns that, never the real server).
- After writing it reads each zone back and compares it with the list, record by record.

Free-plan zones that stay pending for 28 days are deleted by Cloudflare, records and all.

Output: a JSON verdict on stdout, the human log on stderr. Exit 0 when every zone matches its list
(or, without --apply, when the plan is sound), 1 otherwise.
"""

from __future__ import annotations

import argparse
import importlib.util
import ipaddress
import json
import os
import pathlib
import re
import sys
import time
import urllib.parse

_HERE = pathlib.Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("cf_dns_import", _HERE / "cloudflare-dns-import.py")
imp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(imp)

PlanError = imp.PlanError
MAX_ZONES = 60
READ_TRIES, READ_WAIT = 10, 6  # Cloudflare lists a new zone's records a little late
BESIDE_CNAME = frozenset({"TXT", "MX"})  # Cloudflare allows these at a name that has a CNAME
OTHER = {"FFC": "CM", "CM": "FFC"}

# https://www.cloudflare.com/ips/ - what a public lookup returns for a proxied name.
CLOUDFLARE_PROXY = [
    ipaddress.ip_network(n)
    for n in (
        "173.245.48.0/20 103.21.244.0/22 103.22.200.0/22 103.31.4.0/22 141.101.64.0/18 "
        "108.162.192.0/18 190.93.240.0/20 188.114.96.0/20 197.234.240.0/22 198.41.128.0/17 "
        "162.158.0.0/15 104.16.0.0/13 104.24.0.0/14 172.64.0.0/13 131.0.72.0/22 "
        "2400:cb00::/32 2606:4700::/32 2803:f800::/32 2405:b500::/32 2405:8100::/32 "
        "2a06:98c0::/29 2c0f:f248::/32"
    ).split()
]
_DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]")


def split_redirects(text: str) -> tuple[str, dict[str, str]]:
    """Take the $REDIRECT lines out. Returns (the rest, line for line, {zone: main site})."""
    lines, found, zone = text.splitlines(), {}, None
    for i, line in enumerate(lines):
        parts = line.split()
        word = parts[0].upper() if parts else ""
        if word == "$ZONE":
            zone = parts[1].rstrip(".").lower() if len(parts) == 2 else None
        elif word == "$REDIRECT":
            target = parts[1].rstrip(".").lower() if len(parts) == 2 else ""
            if zone is None or zone in found or target in (zone, "www." + zone) or not _DOMAIN.fullmatch(target):
                raise PlanError(f"line {i + 1}: one '$REDIRECT main.example.org' in a block: {line.strip()}")
            found[zone] = target
            lines[i] = ""
    return "\n".join(lines), found


def split_blocks(text: str) -> list[tuple[str, str]]:
    """[(zone, its record lines)] in the order given. Raises PlanError."""
    blocks: list[tuple[str, list[str]]] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if stripped.upper().startswith("$ZONE"):
            parts = stripped.split()
            zone = parts[1].rstrip(".").lower() if len(parts) == 2 else ""
            if parts[0].upper() != "$ZONE" or not _DOMAIN.fullmatch(zone):
                raise PlanError(f"line {lineno}: a block opens with '$ZONE example.org': {stripped}")
            blocks.append((zone, [""] * lineno))
        elif not stripped or stripped.startswith(";"):
            if blocks:
                blocks[-1][1].append("")
        elif stripped.upper().startswith("$ORIGIN"):
            raise PlanError(f"line {lineno}: use $ZONE, not $ORIGIN")
        elif not blocks:
            raise PlanError(f"line {lineno}: a record stands before the first $ZONE line")
        else:
            blocks[-1][1].append(line)
    if not blocks:
        raise PlanError("no $ZONE block in the list")
    names = [z for z, _ in blocks]
    twice = sorted({z for z in names if names.count(z) > 1})
    if twice:
        raise PlanError("a zone has more than one block: " + ", ".join(twice))
    if len(blocks) > MAX_ZONES:
        raise PlanError(f"{len(blocks)} zones is more than the {MAX_ZONES} this tool takes")
    # Each body keeps its place in the file, so a record error names the line the operator sees.
    return [(z, "\n".join(lines)) for z, lines in blocks]


def proxy_addresses(records: list[dict]) -> list[str]:
    """Names whose address is Cloudflare's proxy: the real server is unknown, so refuse them."""
    bad = []
    for r in records:
        if r["type"] not in ("A", "AAAA"):
            continue
        ip = ipaddress.ip_address(r["content"])
        if any(ip.version == n.version and ip in n for n in CLOUDFLARE_PROXY):
            bad.append(r["name"])
    return sorted(set(bad))


def parse_blocks(text: str) -> list[tuple[str, list[dict]]]:
    out, errors = [], []
    for zone, body in split_blocks(text):
        try:
            records = imp.parse_records(body, zone) if body.strip() else []
            hidden = proxy_addresses(records)
            if hidden:
                raise PlanError(
                    "the address is Cloudflare's proxy, not the real server: " + ", ".join(hidden)
                )
            imp.build_plan(records, [], BESIDE_CNAME)
        except PlanError as exc:
            errors.append(f"{zone}: {exc}")
            continue
        out.append((zone, records))
    if errors:
        raise PlanError(" | ".join(errors))
    return out


def find_zone(zone: str, token: str) -> dict | None:
    res = imp._api("GET", "/zones?" + urllib.parse.urlencode({"name": zone}), token)["result"]
    return res[0] if res else None


def plan_zone(
    zone: str, records: list[dict], token: str, other_token: str, redirect: str | None = None
) -> dict:
    z = find_zone(zone, token)
    twin = find_zone(zone, other_token)
    if twin and (z is None or twin["id"] != z["id"]):
        raise PlanError(f"{zone}: already a zone in FFC's other Cloudflare account")
    if z is not None and z.get("status") != "pending":
        raise PlanError(f"{zone}: the zone is {z.get('status')}, not pending; this run only prepares")
    existing = imp.fetch_records(z["id"], token) if z else []
    # This run only adds. What it could never put right is refused here, before any write.
    listed = {(r["type"], r["name"]) for r in records}
    wanted = {imp._key(r) for r in records}
    stale = sorted(
        f"{r['type']} {r['name']} {r.get('content')}"
        for r in existing
        if (r["type"], r["name"].lower()) in listed and imp._key(r) not in wanted
    )
    if stale:
        raise PlanError(f"{zone}: already holds a different value than the list: " + ", ".join(stale))
    fronted = {zone, f"www.{zone}"} if redirect else set()
    addressed = {r["name"] for r in records if r["type"] in ("A", "AAAA", "CNAME")}
    if fronted - addressed:
        raise PlanError(f"{zone}: a redirect needs a record at " + ", ".join(sorted(fronted - addressed)))
    proxied = sorted({r["name"] for r in existing if r.get("proxied")} - fronted)
    if proxied:
        raise PlanError(f"{zone}: already holds a proxied record: " + ", ".join(proxied))
    return {"zone": z, "existing": existing, "plan": imp.build_plan(records, existing, BESIDE_CNAME)}


def account_id(token: str) -> str:
    res = imp._api("GET", "/accounts", token)["result"]
    if len(res) != 1:
        raise RuntimeError(f"the token reaches {len(res)} accounts; expected exactly one")
    return res[0]["id"]


def compare(wanted: list[dict], live: list[dict]) -> dict:
    want = {imp._key(r): r for r in wanted}
    have = {imp._key(r): r for r in live}
    label = lambda r: f"{r['type']} {r['name']} {r.get('content')}"  # noqa: E731
    return {
        "match": sum(1 for k in want if k in have),
        "missing": sorted(label(r) for k, r in want.items() if k not in have),
        "extra": sorted(label(r) for k, r in have.items() if k not in want),
        "proxied": sorted(r["name"] for r in live if r.get("proxied")),
        "ttl_differs": sorted(
            f"{label(r)}: {have[k].get('ttl')} not {r['ttl']}"
            for k, r in want.items()
            if k in have and have[k].get("ttl") != r["ttl"]
        ),
    }


def read_back(records: list[dict], zone_id: str, token: str, failed: int) -> dict:
    """Compare the zone with its list, giving Cloudflare up to a minute to catch up.

    Right after the writes the record list and its own total can disagree, and records can be
    absent. The first live run (2026-12-26) called 20 good zones failed for that reason.
    """
    for left in range(READ_TRIES - 1, -1, -1):
        try:
            res = compare(records, imp.fetch_records(zone_id, token))
            if len(res["missing"]) <= failed or not left:
                return res
        except RuntimeError:
            if not left:
                raise
        time.sleep(READ_WAIT)
    raise AssertionError("unreachable")


def apply_zone(zone: str, records: list[dict], step: dict, account: str, token: str) -> dict:
    z = step["zone"]
    out: dict = {"zone": zone, "created": z is None, "failed": []}
    if z is None:
        body = {"name": zone, "type": "full", "account": {"id": account}, "jump_start": False}
        z = imp._api("POST", "/zones", token, body)["result"]
        imp.log(f"created  zone {zone}")
    out["status"] = z.get("status")
    out["assigned_name_servers"] = z.get("name_servers")
    if z.get("status") == "active":
        raise RuntimeError(f"{zone} came up active; no record written")
    plan = step["plan"]
    if out["created"]:
        # Cloudflare gives a zone it deleted earlier its old records back (greenrecon.org).
        try:
            old = imp.fetch_records(z["id"], token)
            plan = imp.build_plan(records, old, BESIDE_CNAME) if old else plan
        except (PlanError, RuntimeError) as exc:
            out["failed"].append(f"the new zone came with records that do not fit the list: {exc}")
            return out
    for p in plan:
        r = p["record"]
        if p["action"] == "exists":
            continue
        try:
            imp._api("POST", f"/zones/{z['id']}/dns_records", token, imp._payload(r))
        except RuntimeError as exc:
            out["failed"].append(f"{r['type']} {r['name']}: {exc}")
            imp.log(f"::error::FAILED {r['type']} {r['name']} in {zone}: {exc}")
    try:
        out.update(read_back(records, z["id"], token, len(out["failed"])))
    except RuntimeError as exc:
        out["failed"].append(f"could not be read back: {exc}")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--zones-file", required=True, help="file holding the $ZONE blocks")
    ap.add_argument("--account", choices=["FFC", "CM"], default="FFC")
    ap.add_argument("--apply", action="store_true", help="create and fill (default: plan only)")
    ap.add_argument("--names-out", help="write the name of every zone that now exists here")
    args = ap.parse_args(argv)

    tokens = {a: os.environ.get(f"CLOUDFLARE_API_TOKEN_{a}", "") for a in ("FFC", "CM")}
    if not all(tokens.values()):
        imp.log("::error::both CLOUDFLARE_API_TOKEN_FFC and _CM are needed (duplicate-zone check).")
        return 1
    token, other = tokens[args.account], tokens[OTHER[args.account]]
    with open(args.zones_file, encoding="utf-8") as fh:
        text = fh.read()

    verdict: dict = {"apply": args.apply, "account": args.account}
    try:
        text, redirects = split_redirects(text)
        blocks = parse_blocks(text)
        steps, errors = [], []
        for zone, records in blocks:
            try:
                steps.append((zone, records, plan_zone(zone, records, token, other, redirects.get(zone))))
            except PlanError as exc:
                errors.append(str(exc))
        if errors:
            raise PlanError(" | ".join(errors))
        account = account_id(token) if args.apply else ""
    except (PlanError, RuntimeError, OSError) as exc:
        verdict["error"] = str(exc)
        imp.log(f"::error::{exc}")
        print(json.dumps(verdict, indent=2))
        return 1

    verdict["zones"], bad = [], 0
    for zone, records, step in steps:
        add = [p["record"] for p in step["plan"] if p["action"] == "create"]
        imp.log(
            f"{zone}: {'zone exists (pending)' if step['zone'] else 'new zone'}, "
            f"{len(add)} record(s) to add, {len(step['plan']) - len(add)} already there"
        )
        if zone in redirects:
            imp.log(f"  {zone} and www.{zone} redirect to https://{redirects[zone]}, path kept")
        for r in add:
            imp.log(f"  {'add' if args.apply else 'would add'} {r['type']:<5} {r['name']} -> "
                    f"{r.get('priority', '')} {r['content']} (ttl {r['ttl']})")
        if not args.apply:
            verdict["zones"].append(
                {
                    "zone": zone,
                    "new_zone": step["zone"] is None,
                    "to_add": len(add),
                    "redirect": redirects.get(zone),
                    **compare(records, step["existing"]),
                }
            )
            continue
        try:
            res = apply_zone(zone, records, step, account, token)
        except (RuntimeError, OSError) as exc:
            res = {"zone": zone, "failed": [str(exc)]}
            imp.log(f"::error::{zone}: {exc}")
        res["redirect"] = redirects.get(zone)
        if res["redirect"]:
            res["proxied"] = [n for n in res.get("proxied", []) if n not in (zone, f"www.{zone}")]
        # A zone made just now holds nothing but its list, unless Cloudflare brought old records back.
        left_over = res.get("created") and res.get("extra")
        res["ok"] = not left_over and not any(res.get(k) for k in ("failed", "missing", "proxied"))
        bad += not res["ok"]
        verdict["zones"].append(res)
    verdict["count"], verdict["not_ok"] = len(steps), bad
    if args.names_out:
        names = [z["zone"] for z in verdict["zones"] if z.get("status") == "pending"]
        pathlib.Path(args.names_out).write_text("".join(n + "\n" for n in names), encoding="utf-8")
    print(json.dumps(verdict, indent=2))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
