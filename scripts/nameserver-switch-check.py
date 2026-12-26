#!/usr/bin/env python3
"""Is it safe to hand these domains to FFC's nameservers? Used by workflow 131.

Two commands, both read-only:

  check    For each domain, read its zone in FFC's Cloudflare and ask the nameservers the registry
           lists today the same questions. Refuse a domain when visitors or mail would lose
           something: a record missing from the zone, a different value, or an address that is
           Cloudflare's proxy (the real server is then unknown). Writes the plan the approver reads.
  confirm  Straight before one domain is switched: wait until FFC's nameservers serve it, then check
           that they give what the plan showed, and that today's answers have not changed since.

A domain whose nameservers no longer answer has nothing to lose, so it passes. A domain named in
--accept passes with its differences listed as notes: somebody has decided they are wanted, for
example a holding page in place of a dead site.

Only names somebody can think of can be checked. PROBES asks for the usual ones beside every name
in the zone; a name nobody would guess can still be lost.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import pathlib
import re
import subprocess
import sys
import time

_HERE = pathlib.Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("cf_zones_prepare", _HERE / "cloudflare-zones-prepare.py")
prep = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(prep)
imp = prep.imp

MAX_DOMAINS = 60
TYPES = ("A", "AAAA", "CAA", "CNAME", "HTTPS", "MX", "SRV", "SVCB", "TXT")
PROBES = (
    [("", t) for t in ("A", "AAAA", "MX", "TXT", "CAA")]
    + [(n, t) for n in ("www", "mail", "webmail", "ftp", "smtp", "imap", "pop", "blog", "shop", "app",
                        "portal", "cpanel") for t in ("A", "AAAA", "CNAME")]
    + [(n, "CNAME") for n in ("autodiscover", "autoconfig", "lyncdiscover", "sip", "calendar", "drive",
                              "enterpriseregistration", "enterpriseenrollment")]
    + [("_dmarc", "TXT"), ("_autodiscover._tcp", "SRV"), ("_sip._tls", "SRV"),
       ("_sipfederationtls._tcp", "SRV")]
    + [(f"{s}._domainkey", t) for s in ("default", "google", "selector1", "selector2", "k1", "k2", "k3",
                                       "s1", "s2", "zmail", "zoho", "mail", "dkim", "dreamhost",
                                       "protonmail", "hostingermail-a", "titan1", "brevo1", "brevo2")
       for t in ("TXT", "CNAME")]
)


def dig(name: str, rtype: str, server: str | None) -> tuple[str, set[str]]:
    """(status, values). Status is NOANSWER when nobody replied."""
    cmd = ["dig", "+noall", "+comments", "+answer", "+time=4", "+tries=2"]
    if server:
        cmd += ["+norecurse", "@" + server]
    status, out = "NOANSWER", ""
    for _ in range(3):
        out = subprocess.run([*cmd, "-t", rtype, "-q", name], capture_output=True, text=True, encoding="utf-8", check=False).stdout
        m = re.search(r"status: (\w+)", out)
        if m:
            status = m[1]
            break
    got = set()
    for line in out.splitlines():
        p = line.split(None, 4)
        if len(p) == 5 and p[3] == rtype and p[0].rstrip(".").lower() == name.rstrip(".").lower():
            got.add(norm(rtype, p[4]))
    return status, got


def norm(rtype: str, value: str) -> str:
    if rtype == "TXT":
        parts = re.findall(r'"((?:[^"\\]|\\.)*)"', value)
        return "".join(parts) if parts else value
    return " ".join(w.rstrip(".") for w in value.lower().replace('"', "").split())


def delegation(domain: str) -> list[str]:
    """The nameservers the registry lists, asked at the registry, not at the domain itself."""
    tld = domain.split(".", 1)[1]
    parents = subprocess.run(["dig", "+short", "NS", tld + "."], capture_output=True, text=True, encoding="utf-8", check=False).stdout.split()
    for parent in parents[:4]:
        out = subprocess.run(
            ["dig", "+noall", "+authority", "+answer", "+norecurse", "+time=4", "@" + parent, "NS", domain],
            capture_output=True, text=True, encoding="utf-8", check=False).stdout
        got = {p[4].rstrip(".").lower() for p in (x.split(None, 4) for x in out.splitlines())
               if len(p) == 5 and p[3] == "NS" and p[0].rstrip(".").lower() == domain}
        if got:
            return sorted(got)
    return []


def zone_values(records: list[dict]) -> dict[tuple[str, str], set[str]]:
    out: dict[tuple[str, str], set[str]] = {}
    for r in records:
        value = r.get("content") or ""
        if r["type"] == "MX":
            value = f"{r.get('priority')} {value}"
        elif r["type"] == "SRV":
            d = r.get("data") or {}
            value = f"{d.get('priority')} {d.get('weight')} {d.get('port')} {d.get('target')}"
        elif r["type"] == "CAA":
            d = r.get("data") or {}
            value = f"{d.get('flags')} {d.get('tag')} {d.get('value')}" if d else value
        out.setdefault((r["name"].lower(), r["type"]), set()).add(norm(r["type"], value))
    return out


def is_proxy(rtype: str, values: set[str]) -> bool:
    return bool(prep.proxy_addresses([{"type": rtype, "name": "x", "content": v} for v in values]))


def differences(domain: str, zone: dict, servers: list[str], ask=dig) -> tuple[list[str], list[str], dict]:
    """(what would be lost or changed, notes, today's answers)."""
    server = next((s for s in servers if ask(domain, "SOA", s)[0] == "NOERROR"), None)
    if not server:
        return [], ["nobody answers for this domain today, so there is nothing to lose"], {}
    questions = {k for k in zone if k[1] in TYPES}
    questions |= {((n + "." if n else "") + domain, t) for n, t in PROBES}
    wild = {t: ask("zq7probe." + domain, t, server)[1] for t in ("A", "AAAA", "CNAME", "TXT", "MX")}
    bad, notes, today = [], [], {}
    for name, rtype in sorted(questions):
        want = zone.get((name, rtype), set())
        old = ask(name.replace("*", "zq7probe", 1), rtype, server)[1]
        if old:
            today[f"{name} {rtype}"] = sorted(old)
        if old == want or (not want and not name.startswith("*") and old and old == wild.get(rtype)
                           and ("*." + domain, rtype) in zone):
            continue
        if old and is_proxy(rtype, old):
            bad.append(f"{rtype} {name}: today's answer is a proxy, so the real server is not known")
        elif old and (name, "CNAME") in zone:
            notes.append(f"{rtype} {name}: will follow {', '.join(zone[(name, 'CNAME')])}")
        elif old and not want:
            bad.append(f"{rtype} {name}: not in FFC's zone, would be lost")
        elif old:
            bad.append(f"{rtype} {name}: FFC's zone holds a different value")
        else:
            notes.append(f"{rtype} {name}: new, nobody answers this today")
    return bad, notes, today


def split_domains(text: str) -> list[str]:
    out = [d.strip().rstrip(".").lower() for d in re.split(r"[,\s]+", text) if d.strip()]
    bad = [d for d in out if not prep._DOMAIN.fullmatch(d)]
    if bad:
        raise SystemExit("::error::not a domain name: " + ", ".join(bad))
    twice = sorted({d for d in out if out.count(d) > 1})
    if twice:
        raise SystemExit("::error::named more than once: " + ", ".join(twice))
    if len(out) > MAX_DOMAINS:
        raise SystemExit(f"::error::{len(out)} domains is more than the {MAX_DOMAINS} one run takes")
    return out


def check(domains: list[str], accept: list[str], target: list[str], token: str) -> dict:
    plan = {"target": target, "domains": []}
    for domain in domains:
        row: dict = {"domain": domain, "accepted": domain in accept, "stops": [], "notes": []}
        plan["domains"].append(row)
        z = prep.find_zone(domain, token)
        if not z:
            row["stops"].append("no zone in FFC's Cloudflare")
            continue
        zone = zone_values(imp.fetch_records(z["id"], token))
        servers = delegation(domain)
        row.update(records=sum(map(len, zone.values())), nameservers_now=servers,
                   zone={f"{n} {t}": sorted(v) for (n, t), v in zone.items() if t in TYPES})
        if not servers:
            row["stops"].append("the registry's nameservers could not be read")
            continue
        if servers == sorted(target):
            row["done"] = True
            row["notes"].append("already on FFC's nameservers")
            continue
        lost, notes, row["today"] = differences(domain, zone, servers)
        row["notes"] += notes
        row["notes" if row["accepted"] else "stops"] += lost
    return plan


def report(plan: dict) -> str:
    lines = ["### Nameserver switch to " + " and ".join(plan["target"]), "",
             "| Domain | Verdict | Today | Records in FFC's zone |", "| --- | --- | --- | --- |"]
    for r in plan["domains"]:
        verdict = "STOP" if r["stops"] else "already switched" if r.get("done") else (
            "switch, differences accepted" if r["accepted"] else "switch, answers the same")
        lines.append(f"| {r['domain']} | {verdict} | {', '.join(r.get('nameservers_now', []))} | {r.get('records', '')} |")
    for r in plan["domains"]:
        if r["stops"] or r["notes"]:
            lines += ["", f"**{r['domain']}**", ""]
            lines += [f"- STOP: {x}" for x in r["stops"]] + [f"- {x}" for x in r["notes"]]
    return "\n".join(lines) + "\n"


def confirm(plan: dict, domain: str, tries: int = 40, wait: float = 15, ask=dig) -> list[str]:
    """What stands in the way of switching this domain now. An empty list means go."""
    row = next((r for r in plan["domains"] if r["domain"] == domain), None)
    if not row or row["stops"]:
        return ["the plan does not cover this domain"]
    server = plan["target"][0]
    for left in range(tries - 1, -1, -1):
        if ask(domain, "SOA", server)[0] == "NOERROR":
            break
        if not left:
            return [f"{server} does not answer for it"]
        time.sleep(wait)
    out = []
    for key, want in row["zone"].items():
        name, rtype = key.split(" ")
        if (name, rtype) != (name, "CNAME") and f"{name} CNAME" in row["zone"]:
            continue
        got = ask(name.replace("*", "zq7probe", 1), rtype, server)[1]
        # Cloudflare answers a CNAME at the bare domain with the addresses behind it.
        if name == domain and rtype == "CNAME" and not got:
            got = set(want) if ask(domain, "A", server)[1] else got
        if got != set(want):
            out.append(f"{rtype} {name}: {server} does not give what the plan showed")
    old = next((s for s in row["nameservers_now"] if ask(domain, "SOA", s)[0] == "NOERROR"), None)
    if old and not row["accepted"]:
        for key, was in row.get("today", {}).items():
            name, rtype = key.split(" ")
            if f"{name} CNAME" in row["zone"] and rtype != "CNAME":
                continue
            if ask(name.replace("*", "zq7probe", 1), rtype, old)[1] != set(was):
                out.append(f"{rtype} {name}: changed since the check")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--domains", required=True)
    c.add_argument("--accept", default="")
    c.add_argument("--target", required=True, help="the two nameservers, comma separated")
    c.add_argument("--plan-out", required=True)
    f = sub.add_parser("confirm")
    f.add_argument("--plan", required=True)
    f.add_argument("--domain", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "confirm":
        plan = json.loads(pathlib.Path(a.plan).read_text(encoding="utf-8"))
        stops = confirm(plan, a.domain)
        for s in stops:
            print(f"::error::{a.domain}: {s}")
        return 1 if stops else 0
    domains, accept = split_domains(a.domains), split_domains(a.accept)
    target = split_domains(a.target)
    if not domains or len(target) != 2:
        print("::error::name at least one domain, and exactly two nameservers")
        return 1
    stray = sorted(set(accept) - set(domains))
    if stray:
        print("::error::accepted but not in the list: " + ", ".join(stray))
        return 1
    plan = check(domains, accept, target, os.environ["CLOUDFLARE_API_TOKEN_FFC"])
    pathlib.Path(a.plan_out).write_text(json.dumps(plan, indent=1), encoding="utf-8")
    print(report(plan))
    stopped = [r["domain"] for r in plan["domains"] if r["stops"]]
    if stopped:
        print("::error::nothing will be switched until these are settled or left out: " + ", ".join(stopped))
    return 1 if stopped else 0


if __name__ == "__main__":
    sys.exit(main())
