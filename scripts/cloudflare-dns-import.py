#!/usr/bin/env python3
"""Copy a list of DNS records into an existing Cloudflare zone, before a nameserver move.

Used by workflow 128. The usual case: a domain whose DNS lives at another provider (Hostinger,
GoDaddy, a cPanel host) is being moved to FFC's Cloudflare. Workflow 110 creates the zone
(pending); this script recreates every record from the old provider in it, so the nameserver
switch at the registrar changes nothing that resolves.

Input is a BIND-style record list, one record per line:

    $ORIGIN example.org.
    example.org.          3600  IN  MX     10 mail.example.org.
    www.example.org.      300   IN  CNAME  example.github.io.
    @                     3600  IN  TXT    "v=spf1 include:_spf.google.com ~all"

Names may be absolute (trailing dot), relative to $ORIGIN, or @. The class (IN) and the TTL are
optional. Supported types: A, AAAA, CNAME, MX, TXT, CAA, SRV, NS (below the apex only).

What it will and will not do:
- Every record is created DNS-only (proxied=false). A copy must answer exactly as the old provider
  did, and GitHub Pages cannot issue its certificate behind the Cloudflare proxy.
- It only ADDS. It never edits or deletes a record already in the zone. A record that already
  exists with the same type, name and value is reported as `exists` and skipped.
- It refuses the whole run, before any write, when the list conflicts with itself or with the zone
  (a CNAME beside any other record at the same name, a line it cannot parse, a name outside the
  zone).
- It refuses to write into an ACTIVE zone unless --allow-active-zone is given: an active zone is
  already serving, and adding records there is a live DNS change rather than staging.

Output: a JSON verdict on stdout, the human log on stderr. Exit 0 when every planned record was
created or already existed, 1 otherwise.

Auth: CLOUDFLARE_API_TOKEN_FFC (or _CM with --account CM), exported by the
cloudflare-tokens-from-kv action.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import shlex
import sys
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.cloudflare.com/client/v4"
SUPPORTED = {"A", "AAAA", "CNAME", "MX", "TXT", "CAA", "SRV", "NS"}
MAX_RECORDS = 500


# One or more quoted strings, as a zone file writes a long TXT value.
_QUOTED = re.compile(r'(?:\s*"(?:[^"\\]|\\.)*")*')


class PlanError(Exception):
    """The record list cannot be imported as given. Nothing has been written."""


def log(msg: str) -> None:
    print(msg, file=sys.stderr)


def _abs_name(raw: str, origin: str) -> str:
    raw = raw.strip()
    if raw == "@":
        return origin
    if raw.endswith("."):
        return raw[:-1].lower()
    return f"{raw}.{origin}".lower()


def _txt_value(rest: str) -> str:
    """Join the quoted strings of a TXT record into the single value Cloudflare stores."""
    rest = rest.strip()
    if not rest.startswith('"'):
        if '"' in rest:
            raise PlanError(f"put the whole TXT value in quotes: {rest}")
        return rest
    quoted = _QUOTED.match(rest).group(0)
    after = rest[len(quoted) :].strip()
    # A comment after the value used to be joined onto it, which breaks an SPF record silently.
    if after and not after.startswith(";"):
        raise PlanError(f"unbalanced quotes, or text after the quoted TXT value: {rest}")
    try:
        parts = shlex.split(quoted, posix=True)
    except ValueError as exc:
        raise PlanError(f"unbalanced quotes in TXT value: {rest}") from exc
    # Zone files escape a semicolon even inside quotes; shlex leaves that backslash in the value.
    return "".join(parts).replace("\\;", ";")


def _is_ttl(field: str) -> bool:
    return re.fullmatch(r"\d+[smhdw]?", field, re.IGNORECASE) is not None


def _is_type(field: str) -> bool:
    return field.upper() == "IN" or field.upper() in SUPPORTED


def _has_no_name(fields: list[str]) -> bool:
    """True when an indented line starts at its TTL, class or type instead of a name."""
    if _is_ttl(fields[0]) or fields[0].upper() == "IN":
        return True
    if not _is_type(fields[0]):
        return False
    # "mx A 192.0.2.1" names a host called mx; "MX 10 mail" does not.
    after = fields[2:] if len(fields) > 1 and _is_ttl(fields[1]) else fields[1:]
    return not (after and _is_type(after[0]))


def _is_txt(line: str) -> bool:
    fields = [f for f in line.split()[1:4]]
    while fields and (_is_ttl(fields[0]) or fields[0].upper() == "IN"):
        fields.pop(0)
    return bool(fields) and fields[0].upper() == "TXT"


def parse_records(text: str, zone: str) -> list[dict]:
    """Parse a BIND-style record list into Cloudflare record dicts. Raises PlanError."""
    zone = zone.strip().rstrip(".").lower()
    origin = zone
    records: list[dict] = []
    errors: list[str] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        stripped = line.split(";", 1)[0].strip() if '"' not in line else line.strip()
        if not stripped or stripped.startswith(";"):
            continue
        if stripped.upper().startswith("$ORIGIN"):
            origin = stripped.split(None, 1)[1].strip().rstrip(".").lower()
            continue
        if stripped.upper().startswith("$TTL"):
            continue
        tokens = stripped.split(None, 1)
        # In a zone file an indented line means "the same name as the line above". Read as a name,
        # its TTL or type became the record's name.
        if line[:1].isspace() and _has_no_name(stripped.split()):
            errors.append(f"line {lineno}: starts with a space and gives no name, write the name out")
            continue
        if '"' not in line and ";" in line and _is_txt(stripped):
            errors.append(
                f"line {lineno}: a TXT value holding ';' (DKIM, DMARC) must be in quotes, or it is cut"
            )
            continue
        if len(tokens) < 2:
            errors.append(f"line {lineno}: cannot parse: {stripped}")
            continue
        name_raw, rest = tokens
        ttl = 1
        fields = rest.split(None, 1)
        if fields and fields[0].isdigit():
            ttl = int(fields[0])
            rest = fields[1] if len(fields) > 1 else ""
            fields = rest.split(None, 1)
        if fields and fields[0].upper() == "IN":
            rest = fields[1] if len(fields) > 1 else ""
            fields = rest.split(None, 1)
        if len(fields) < 2:
            errors.append(f"line {lineno}: missing type or value: {stripped}")
            continue
        rtype, value = fields[0].upper(), fields[1].strip()
        name = _abs_name(name_raw, origin)
        if name != zone and not name.endswith("." + zone):
            errors.append(f"line {lineno}: {name} is outside the zone {zone}")
            continue
        if rtype not in SUPPORTED:
            errors.append(f"line {lineno}: type {rtype} is not supported")
            continue
        if rtype == "NS" and name == zone:
            errors.append(f"line {lineno}: apex NS records are set by Cloudflare, leave them out")
            continue
        if ttl != 1 and not 60 <= ttl <= 86400:
            errors.append(f"line {lineno}: TTL {ttl} is outside Cloudflare's 60-86400 range")
            continue
        rec: dict = {"type": rtype, "name": name, "ttl": ttl}
        if rtype == "MX":
            parts = value.split()
            if len(parts) != 2 or not parts[0].isdigit():
                errors.append(f"line {lineno}: MX needs '<priority> <host>': {value}")
                continue
            rec["priority"] = int(parts[0])
            rec["content"] = parts[1].rstrip(".").lower()
        elif rtype in ("CNAME", "NS"):
            rec["content"] = value.split()[0].rstrip(".").lower()
        elif rtype == "TXT":
            rec["content"] = _txt_value(value)
        elif rtype == "CAA":
            caa = re.match(r'(\d+\s+\S+\s+(?:"[^"]*"|[^\s;]+))\s*(?:;.*)?$', value)
            if not caa:
                errors.append(f"line {lineno}: CAA needs '<flags> <tag> <value>': {value}")
                continue
            rec["content"] = caa.group(1)
        elif rtype == "SRV":
            srv = re.match(r"(\d+)\s+(\d+)\s+(\d+)\s+(\S+)\s*$", value)
            if not srv or any(int(n) > 65535 for n in srv.groups()[:3]):
                errors.append(
                    f"line {lineno}: SRV needs '<priority> <weight> <port> <target>': {value}"
                )
                continue
            if not re.match(r"_[^.]+\._[^.]+\.", name):
                errors.append(f"line {lineno}: an SRV name starts '_service._proto': {name}")
                continue
            priority, weight, port = (int(n) for n in srv.groups()[:3])
            # "." is the RFC 2782 way to say "this service is not offered here"; keep it.
            target = srv.group(4).rstrip(".").lower() or "."
            rec["priority"] = priority
            rec["content"] = f"{weight} {port} {target}"
            rec["data"] = {
                "priority": priority,
                "weight": weight,
                "port": port,
                "target": target,
            }
        else:
            rec["content"] = value.split()[0]
            try:
                version = ipaddress.ip_address(rec["content"]).version
            except ValueError:
                version = 0
            if version != (4 if rtype == "A" else 6):
                errors.append(f"line {lineno}: {rec['content']} is not an address for type {rtype}")
                continue
        if rtype in ("A", "AAAA", "CNAME"):
            rec["proxied"] = False
        records.append(rec)
    if errors:
        raise PlanError("; ".join(errors))
    if not records:
        raise PlanError("the record list is empty")
    if len(records) > MAX_RECORDS:
        raise PlanError(f"{len(records)} records is more than the {MAX_RECORDS} this tool imports")
    return records


def _key(rec: dict) -> tuple:
    content = str(rec.get("content", ""))
    if rec["type"] == "TXT":
        # Cloudflare hands a value over 255 bytes back as several quoted strings.
        content = re.sub(r'"\s+"', "", content.strip('"'))
    elif rec["type"] == "AAAA":
        content = str(ipaddress.ip_address(content)) if ":" in content else content
    elif rec["type"] in ("CNAME", "MX", "NS"):
        content = content.rstrip(".").lower()
    elif rec["type"] == "SRV":
        # Cloudflare returns the weight, port and target of an SRV separated by tabs or spaces.
        content = " ".join(content.split()).rstrip(".").lower()
    return (rec["type"], rec["name"].lower(), content, rec.get("priority"))


def build_plan(
    wanted: list[dict], existing: list[dict], beside_cname: frozenset = frozenset()
) -> list[dict]:
    """Return one {"action": create|exists, "record": ...} per wanted record. Raises PlanError.

    beside_cname names the types that may share a name with a CNAME. The DNS standard allows none.
    Cloudflare itself does take TXT and MX there, so a copy of a Cloudflare zone may need them.
    """
    have = {_key(r) for r in existing}
    seen: set = set()
    names_by_type: dict[str, set] = {}
    for r in existing + wanted:
        names_by_type.setdefault(r["name"].lower(), set()).add(r["type"])
    conflicts = [
        n
        for n, types in names_by_type.items()
        if "CNAME" in types and types - beside_cname != {"CNAME"}
    ]
    cname_counts: dict[str, int] = {}
    for r in wanted:
        if r["type"] == "CNAME":
            cname_counts[r["name"]] = cname_counts.get(r["name"], 0) + 1
    conflicts += [n for n, c in cname_counts.items() if c > 1]
    if conflicts:
        raise PlanError(
            "a CNAME cannot share its name with any other record: " + ", ".join(sorted(set(conflicts)))
        )
    plan = []
    for r in wanted:
        k = _key(r)
        if k in seen:
            raise PlanError(f"duplicate record in the list: {r['type']} {r['name']} {r['content']}")
        seen.add(k)
        plan.append({"action": "exists" if k in have else "create", "record": r})
    return plan


def _payload(rec: dict) -> dict:
    """The request body for one record. Cloudflare takes an SRV as `data`, not as content."""
    if rec["type"] != "SRV":
        return rec
    return {k: v for k, v in rec.items() if k not in ("content", "priority")}


def _api(method: str, path: str, token: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        API + path,
        data=data,
        method=method,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            payload = json.load(resp)
    except urllib.error.HTTPError as exc:
        try:
            payload = json.load(exc)
        except ValueError:
            raise RuntimeError(f"{method} {path}: HTTP {exc.code}") from exc
    if not payload.get("success"):
        msgs = "; ".join(e.get("message", "?") for e in payload.get("errors", [])) or "unknown error"
        raise RuntimeError(f"{method} {path}: {msgs}")
    return payload


def fetch_zone(zone: str, token: str) -> dict:
    res = _api("GET", "/zones?" + urllib.parse.urlencode({"name": zone}), token)["result"]
    if len(res) != 1:
        raise PlanError(f"zone {zone} not found in this Cloudflare account (create it with 110)")
    return res[0]


def fetch_records(zone_id: str, token: str) -> list[dict]:
    out: list[dict] = []
    page = 1
    while True:
        payload = _api("GET", f"/zones/{zone_id}/dns_records?per_page=100&page={page}", token)
        out.extend(payload["result"])
        info = payload.get("result_info") or {}
        if page >= int(info.get("total_pages") or 1):
            break
        page += 1
    if len(out) != int((payload.get("result_info") or {}).get("total_count", len(out))):
        raise RuntimeError("record count read back does not match total_count; refusing to plan")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--zone", required=True)
    ap.add_argument("--records-file", required=True, help="file holding the BIND-style list")
    ap.add_argument("--account", choices=["FFC", "CM"], default="FFC")
    ap.add_argument("--apply", action="store_true", help="create the records (default: plan only)")
    ap.add_argument("--allow-active-zone", action="store_true")
    args = ap.parse_args(argv)

    zone = args.zone.strip().rstrip(".").lower()
    token = os.environ.get(f"CLOUDFLARE_API_TOKEN_{args.account}", "")
    if not token:
        log(f"::error::CLOUDFLARE_API_TOKEN_{args.account} is not set.")
        return 1
    with open(args.records_file, encoding="utf-8") as fh:
        text = fh.read()

    verdict: dict = {"zone": zone, "apply": args.apply}
    try:
        wanted = parse_records(text, zone)
        z = fetch_zone(zone, token)
        verdict["zone_status"] = z.get("status")
        verdict["name_servers"] = z.get("name_servers")
        if z.get("status") == "active" and args.apply and not args.allow_active_zone:
            raise PlanError(
                f"zone {zone} is ACTIVE, so these records would go live at once; "
                "re-run with allow_active_zone=true if that is intended"
            )
        existing = fetch_records(z["id"], token)
        plan = build_plan(wanted, existing)
    except PlanError as exc:
        verdict["error"] = str(exc)
        log(f"::error::{exc}")
        print(json.dumps(verdict, indent=2))
        return 1

    verdict["existing_records"] = len(existing)
    verdict["to_create"] = sum(1 for p in plan if p["action"] == "create")
    verdict["already_present"] = sum(1 for p in plan if p["action"] == "exists")
    results = []
    failed = 0
    for p in plan:
        r = p["record"]
        label = f"{r['type']:<5} {r['name']} -> {r.get('priority', '')} {r['content']}".replace("  ", " ")
        if p["action"] == "exists":
            log(f"exists   {label}")
            results.append({"status": "exists", **r})
            continue
        if not args.apply:
            log(f"would add {label}")
            results.append({"status": "planned", **r})
            continue
        try:
            _api("POST", f"/zones/{z['id']}/dns_records", token, _payload(r))
            log(f"added    {label}")
            results.append({"status": "created", **r})
        except RuntimeError as exc:
            failed += 1
            log(f"::error::FAILED {label}: {exc}")
            results.append({"status": "failed", "error": str(exc), **r})
    verdict["failed"] = failed
    verdict["records"] = results
    print(json.dumps(verdict, indent=2))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
