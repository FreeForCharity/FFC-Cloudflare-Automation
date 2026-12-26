#!/usr/bin/env python3
"""Is it safe to hand these domains to FFC's nameservers? Used by workflow 131.

Three commands, all read-only:

  check    For each domain, read its zone in FFC's Cloudflare and ask the nameservers the registry
           lists today the same questions. Refuse a domain when visitors or mail would lose
           something, or when the answers could not be read. Writes the plan the approver reads.
  confirm  Straight before one domain is switched: FFC's nameservers must serve it and give what the
           plan showed, the registry must still list the same nameservers, and today's answers must
           be the ones the plan recorded.
  landed   After it: wait until the registry lists FFC's pair and nothing else.

A lookup that fails is never read as "no record". A domain nobody answers for passes only when
public resolvers find nothing either. A domain named in --accept passes with its differences listed
as notes: somebody has decided they are wanted, for example a holding page in place of a dead site.
Nothing waives a DNSSEC record left at the registry: it would take the whole domain down.

Only names somebody can think of can be checked. PROBES asks for the usual ones beside every name
in the zone, and every host today's records point at is followed. A name nobody would guess can
still be lost. The plan and the logs are public, so a record of the zone that nobody can look up is
counted, not named, and the address behind Cloudflare's proxy is never printed.
"""

from __future__ import annotations

import argparse
import collections
import concurrent.futures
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
ADDRESS = ("A", "AAAA")
TYPES = ("A", "AAAA", "CAA", "CNAME", "HTTPS", "MX", "NS", "SRV", "SVCB", "TXT")
READ = ("NOERROR", "NXDOMAIN")
PUBLIC = ("1.1.1.1", "8.8.8.8")
PROXIED = "behind Cloudflare's proxy"
# Every host is asked for its address as well as its CNAME: behind a proxy only the address shows.
HOSTS = (
    "www mail webmail email ftp sftp ssh smtp imap pop mx blog shop store app portal cpanel whm admin "
    "api dev staging test old new m forum wiki docs support help donate events news calendar drive "
    "remote vpn autodiscover autoconfig lyncdiscover sip enterpriseregistration enterpriseenrollment"
).split()
SELECTORS = (
    "default google selector1 selector2 k1 k2 k3 s1 s2 zmail zoho mail dkim dreamhost protonmail "
    "hostingermail-a titan1 brevo1 brevo2"
).split()
PROBES = (
    [("", t) for t in ("A", "AAAA", "MX", "TXT", "CAA", "HTTPS")]
    + [(n, t) for n in HOSTS for t in ("A", "AAAA", "CNAME")]
    + [("_dmarc", "TXT"), ("_autodiscover._tcp", "SRV"), ("_sip._tls", "SRV"),
       ("_sipfederationtls._tcp", "SRV")]
    + [(f"{s}._domainkey", t) for s in SELECTORS for t in ("TXT", "CNAME")]
)


Answer = collections.namedtuple("Answer", "status values auth referral", defaults=(frozenset(), True, False))


def dig(name: str, rtype: str, server: str) -> Answer:
    """One question to one server. Status is NOANSWER when nobody replied."""
    cmd = ["dig", "+noall", "+comments", "+answer", "+authority", "+time=4", "+tries=2", "@" + server]
    if server not in PUBLIC:
        cmd.append("+norecurse")
    status, out = "NOANSWER", ""
    for pause in (0, 1, 3):  # the last try goes over TCP, which a busy network does not drop
        time.sleep(pause)
        over = ["+tcp"] if pause == 3 else []
        out = subprocess.run([*cmd, *over, "-t", rtype, "-q", name],
                             capture_output=True, text=True, encoding="utf-8", check=False).stdout
        m = re.search(r"status: (\w+)", out)
        if m:
            status = m[1]
            if status in READ:
                break
    got, referral, section = set(), False, ""
    for line in out.splitlines():
        if line.startswith(";; ") and line.endswith("SECTION:"):
            section = line.split()[1]
            continue
        p = line.split(None, 4)
        if line.startswith(";") or len(p) != 5:
            continue
        if section == "ANSWER" and p[3] == rtype and p[0].rstrip(".").lower() == name.rstrip(".").lower():
            got.add(norm(rtype, p[4]))
        referral = referral or (section == "AUTHORITY" and p[3] == "NS")
    auth = bool(re.search(r"flags:[^;]*\baa\b", out))
    return Answer(status, frozenset(got), auth, referral and not auth and not got)


def norm(rtype: str, value: str) -> str:
    if rtype == "TXT":
        parts = re.findall(r'"((?:[^"\\]|\\.)*)"', value)
        return "".join(parts) if parts else value
    return " ".join(w.rstrip(".") for w in value.lower().replace('"', "").split())


def registry(domain: str, ask=dig) -> tuple[list[str], bool | None]:
    """(nameservers the registry lists, is there a DNSSEC record), asked at the registry itself.

    ([], None) when it could not be read.
    """
    tld = domain.split(".", 1)[1]
    parents = sorted(ask(tld, "NS", PUBLIC[0]).values)
    for parent in parents[:4]:
        out = subprocess.run(
            ["dig", "+noall", "+authority", "+answer", "+norecurse", "+time=4", "@" + parent, "NS", domain],
            capture_output=True, text=True, encoding="utf-8", check=False).stdout
        got = {p[4].rstrip(".").lower() for p in (x.split(None, 4) for x in out.splitlines())
               if len(p) == 5 and p[3] == "NS" and p[0].rstrip(".").lower() == domain}
        ds = ask(domain, "DS", parent)
        if got and ds.status in READ:
            return sorted(got), bool(ds.values)
    return [], None


def zone_values(records: list[dict]) -> dict[tuple[str, str], set[str]]:
    """{(name, type): values}. A proxied record's own value stays out: it is the hidden server."""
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
        value = PROXIED if r.get("proxied") else norm(r["type"], value)
        out.setdefault((r["name"].lower(), r["type"]), set()).add(value)
    return out


def is_proxy(rtype: str, values) -> bool:
    return bool(rtype in ADDRESS and prep.proxy_addresses([{"type": rtype, "name": "x", "content": v} for v in values]))


def targets(domain: str, values: dict) -> set[tuple[str, str]]:
    """Address questions for every host inside the domain that a record points at."""
    out = set()
    for (_, rtype), vals in values.items():
        if rtype in ("CNAME", "MX", "SRV", "NS"):
            for v in vals:
                host = v.split()[-1] if v.split() else ""
                if host == domain or host.endswith("." + domain):
                    out |= {(host, t) for t in ("A", "AAAA", "CNAME")}
    return out


def read_name(name: str, types: list[str], server: str, failed: list[str], ask=dig) -> list[tuple[str, str, Answer]]:
    """The answers for one name. Stops at "no such name", which holds for every type."""
    out = []
    for rtype in types:
        if failed:
            break  # one unanswered question already stops the domain
        a = ask(name.replace("*", "zq7probe", 1), rtype, server)
        if a.status not in READ:
            failed.append(f"{rtype} {name}: today's nameserver did not answer ({a.status})")
            break
        out.append((name, rtype, a))
        if a.status == "NXDOMAIN":
            break
    return out


def read_today(domain: str, zone: dict, servers: list[str], ask=dig) -> tuple[dict, list[str], bool]:
    """(today's answers, why they can't be relied on, does anybody answer)."""
    alive = [s for s in servers if (lambda a: a.status == "NOERROR" and a.auth and a.values)(ask(domain, "SOA", s))]
    if not alive:
        for server in PUBLIC:
            for rtype in ("NS", "A", "MX", "TXT"):
                a = ask(domain, rtype, server)
                if a.values or a.status == "NOANSWER":
                    return {}, ["today's nameservers did not answer, but it can't be called dead: "
                                f"{server} gave {'an answer' if a.values else 'no reply'} for {rtype}"], False
        return {}, [], False
    ask_for = {k for k in zone if k[1] in TYPES and k != (domain, "NS")}
    ask_for |= {((n + "." if n else "") + domain, t) for n, t in PROBES}
    ask_for |= {(n + domain, t) for n in ("*.", "www.") for t in ("A", "AAAA", "CNAME", "TXT", "MX")}
    ask_for |= targets(domain, zone)
    today, why, seen, failed = {}, [], set(), []
    while ask_for - seen:
        batch = collections.defaultdict(list)
        for name, rtype in sorted(ask_for - seen):
            batch[name].append(rtype)
        seen |= ask_for
        with concurrent.futures.ThreadPoolExecutor(6) as pool:
            replies = [r for rs in pool.map(lambda n: read_name(n, batch[n], alive[0], failed, ask), batch) for r in rs]
        for name, rtype, a in replies:
            if a.referral:
                why.append(f"{name}: handed to other nameservers today, compare it by hand")
            elif a.values:
                today[(name, rtype)] = set(a.values)
        ask_for |= targets(domain, today)
    if failed:
        return today, sorted(set(why)) + [f"{failed[0]}. Nothing more was read, run it again"], True
    for other in alive[1:]:
        for name in (domain, "www." + domain):
            for rtype in ("A", "AAAA", "MX", "TXT"):
                a = ask(name, rtype, other)
                follows = rtype in ADDRESS and (name, "CNAME") in zone
                if a.status not in READ or (not follows and set(a.values) != today.get((name, rtype), set())):
                    why.append(f"{rtype} {name}: today's nameservers do not give the same answer")
    # A wildcard answers for every name that has nothing of its own.
    for (name, rtype), vals in list(today.items()):
        if not name.startswith("*") and (name, rtype) not in zone and name != domain and vals == today.get(("*." + domain, rtype)):
            del today[(name, rtype)]
    return today, sorted(set(why)), True


def differences(zone: dict, today: dict, ask=dig) -> tuple[list[str], list[str]]:
    """(what would be lost or changed, notes)."""
    bad, notes, quiet = [], [], 0
    for name, rtype in sorted(set(zone) | set(today)):
        if rtype not in TYPES:
            continue
        want, old = zone.get((name, rtype), set()), today.get((name, rtype), set())
        if is_proxy(rtype, old) or is_proxy(rtype, want - {PROXIED}):
            bad.append(f"{rtype} {name}: today's answer is a proxy, so the real server is not known")
        elif PROXIED in want:
            bad.append(f"{rtype} {name}: FFC's zone answers through Cloudflare's proxy, for example a redirect")
        elif want == old:
            continue
        elif not old:
            # A name that has an address today and a CNAME in the zone is judged on its address.
            quiet += not (rtype == "CNAME" and any(today.get((name, t)) for t in ADDRESS))
        elif rtype in ADDRESS and (name, "CNAME") in zone:
            host = min(zone[(name, "CNAME")])
            now = set() if host == PROXIED else set(ask(host, rtype, PUBLIC[0]).values)
            if now & old:
                notes.append(f"{rtype} {name}: follows {host}, which gives today's address")
            else:
                bad.append(f"{rtype} {name}: would follow {host}, which gives a different address")
        elif not want:
            bad.append(f"{rtype} {name}: not in FFC's zone, would be lost")
        else:
            bad.append(f"{rtype} {name}: FFC's zone holds a different value")
    if quiet:
        notes.append(f"{quiet} record set(s) in FFC's zone that nobody answers for today")
    return bad, notes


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


def check(domains: list[str], accept: list[str], target: list[str], token: str, ask=dig) -> dict:
    plan = {"target": sorted(target), "domains": []}
    for domain in domains:
        row: dict = {"domain": domain, "accepted": domain in accept, "stops": [], "notes": []}
        plan["domains"].append(row)
        z = prep.find_zone(domain, token)
        if not z:
            row["stops"].append("no zone in FFC's Cloudflare")
            continue
        zone = zone_values(imp.fetch_records(z["id"], token))
        servers, signed = registry(domain)
        row.update(records=sum(map(len, zone.values())), nameservers_now=servers)
        if not servers:
            row["stops"].append("the registry could not be read")
            continue
        if servers == plan["target"]:
            row["done"] = True
            row["notes"].append("already on FFC's nameservers")
            continue
        if signed:
            row["stops"].append("the registry holds a DNSSEC record from the old provider: remove it first")
        today, why, row["alive"] = read_today(domain, zone, servers, ask)
        row["stops"] += why
        if not row["alive"] and not why:
            row["notes"].append("nobody answers for this domain today, so there is nothing to lose")
        lost, notes = differences(zone, today, ask)
        row["notes"] += notes
        row["notes" if row["accepted"] else "stops"] += lost
        row["today"] = {f"{n} {t}": sorted(v) for (n, t), v in today.items()}
        # Only what anybody can look up, or a proxied name whose server is left out, is written down.
        row["zone"] = {f"{n} {t}": sorted(v) for (n, t), v in zone.items() if (n, t) in today or PROXIED in v}
    return plan


def verdict(row: dict) -> str:
    if row["stops"]:
        return "STOP"
    if row.get("done"):
        return "already switched"
    if row["accepted"]:
        return "switch, differences accepted"
    return "switch, answers the same" if row.get("alive") else "switch, nobody answers today"


def report(plan: dict) -> str:
    lines = ["### Nameserver switch to " + " and ".join(plan["target"]), "",
             "| Domain | Verdict | Today | Records in FFC's zone |", "| --- | --- | --- | --- |"]
    for r in plan["domains"]:
        lines.append(f"| {r['domain']} | {verdict(r)} | {', '.join(r.get('nameservers_now', []))} | {r.get('records', '')} |")
    for r in plan["domains"]:
        if r["stops"] or r["notes"]:
            lines += ["", f"**{r['domain']}**", ""]
            lines += [f"- STOP: {x}" for x in r["stops"]] + [f"- {x}" for x in r["notes"]]
    return "\n".join(lines) + "\n"


def serves(domain: str, zone: dict, target: list[str], ask=dig) -> list[str]:
    """What FFC's nameservers do not give as the plan showed it."""
    out = []
    for server in target:
        a = ask(domain, "NS", server)
        if a.status != "NOERROR" or not a.auth or sorted(a.values) != target:
            return [f"{server} does not answer for it with FFC's pair"]
    for (name, rtype), want in zone.items():
        a = ask(name.replace("*", "zq7probe", 1), rtype, target[0])
        got = set(a.values)
        if a.status not in READ:
            out.append(f"{rtype} {name}: {target[0]} did not answer")
        elif PROXIED in want or (rtype == "CNAME" and not got):
            # Cloudflare answers these with addresses, never with the stored value.
            shown = ask(name.replace("*", "zq7probe", 1), "A", target[0]).values
            if not shown or (PROXIED in want and not is_proxy("A", shown)):
                out.append(f"{rtype} {name}: {target[0]} gives no address for it")
        elif not (want <= got if rtype == "CAA" else want == got):
            out.append(f"{rtype} {name}: {target[0]} does not give what the plan showed")
    return out


def keyed(flat: dict) -> dict[tuple[str, str], set[str]]:
    return {tuple(k.split(" ")): set(v) for k, v in flat.items()}


def confirm(plan: dict, domain: str, tries: int = 20, wait: float = 15, ask=dig) -> list[str]:
    """What stands in the way of switching this domain now. An empty list means go."""
    row = next((r for r in plan["domains"] if r["domain"] == domain), None)
    if not row or row["stops"] or row.get("done"):
        return ["the plan does not cover this domain"]
    zone, before = keyed(row["zone"]), keyed(row["today"])
    out: list[str] = []
    for left in range(tries - 1, -1, -1):  # the Cloudflare job may still be setting the pair
        out = serves(domain, zone, plan["target"], ask)
        if not out or not left:
            break
        time.sleep(wait)
    servers, signed = registry(domain)
    if servers != row["nameservers_now"]:
        out.append("the registry's nameservers are not the ones in the plan")
    if signed is not False:
        out.append("the registry holds a DNSSEC record, or it could not be read")
    now, why, alive = read_today(domain, zone, servers, ask)
    out += why
    if alive != row["alive"]:
        out.append("somebody answers for it now" if alive else "nobody answers for it any more")
    for name, rtype in sorted(set(now) | set(before)):
        if rtype in ADDRESS and (name, "CNAME") in zone and now.get((name, rtype)):
            continue  # an address that follows another name may rotate
        if now.get((name, rtype)) != before.get((name, rtype)):
            out.append(f"{rtype} {name}: changed since the check")
    return out


def landed(target: list[str], domain: str, tries: int = 20, wait: float = 15) -> list[str]:
    servers: list[str] = []
    for left in range(tries - 1, -1, -1):
        servers = registry(domain)[0]
        if servers == sorted(target):
            return []
        if left:
            time.sleep(wait)
    return [f"the registry still lists {', '.join(servers) or 'nothing readable'}"]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--domains", required=True)
    c.add_argument("--accept", default="")
    c.add_argument("--target", required=True, help="the two nameservers, comma separated")
    c.add_argument("--plan-out", required=True)
    for name in ("confirm", "landed"):
        f = sub.add_parser(name)
        f.add_argument("--plan", required=True)
        f.add_argument("--domain", required=True)
    a = ap.parse_args(argv)
    if a.cmd != "check":
        plan = json.loads(pathlib.Path(a.plan).read_text(encoding="utf-8"))
        stops = confirm(plan, a.domain) if a.cmd == "confirm" else landed(plan["target"], a.domain)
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
