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
public resolvers find nothing either. A domain named in --accept passes with its website differences
listed as notes: somebody has decided they are wanted, for example a holding page in place of a dead
site. Differences that can reach mail need the domain named as `one.example.org+mail`. Nothing waives
a DNSSEC record, a failed lookup, old nameservers that disagree or a subdomain handed elsewhere:
switch such a domain by hand with 102.

Names are found in four ways: the ones in the zone, the usual ones in PROBES, every host today's
records point at, and every host inside the domain that the live site's own pages or the public
certificate logs name. A name the live site's pages use stops the domain while FFC's zone has nothing
for it, and --accept does not waive that: add the record first. A name that shows up in none of these
can still be lost. The plan and the logs are public, so a record of the zone that nobody can look up is
counted, not named, and an address that is hidden today is never printed.
"""

from __future__ import annotations

import argparse
import collections
import concurrent.futures
import html
import http.client
import importlib.util
import ipaddress
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request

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
ANY = "an address, not shown"
WEB = ("A", "AAAA", "CNAME", "HTTPS", "SVCB")
MAIL_HOSTS = ("mail", "smtp", "imap", "pop", "mx", "autodiscover", "autoconfig")
# Every host is asked for its address as well as its CNAME: behind a proxy only the address shows.
HOSTS = (
    "www mail webmail email ftp sftp ssh smtp imap pop mx blog shop store app portal cpanel whm admin "
    "api dev staging test old new m forum wiki docs support help donate events news calendar drive "
    "remote vpn autodiscover autoconfig lyncdiscover sip enterpriseregistration enterpriseenrollment "
    # Files and images a site loads, newsletters, and what people run at home or in an office.
    "cdn static assets media images img files file video download downloads "
    "newsletter send go link links click track bounce bounces mta-sts "
    "cloud nextcloud nas home server office share photos plex jellyfin git n8n proxy vault auth sso login "
    "uptime status monitor grafana dashboard homeassistant ha rdp gateway router tunnel "
    "secure pay payments give register registration members member crm intranet hub learn training "
    "survey booking book tickets gallery archive library jobs careers community "
    "www2 web site web1 beta demo preview sandbox backup db sql mysql phpmyadmin plesk webdisk cpcontacts "
    "cpcalendars ns1 ns2 relay mx1 mx2 mail2 exchange owa chat meet voip pbx phone"
).split()
SELECTORS = (
    "default google selector1 selector2 k1 k2 k3 s1 s2 zmail zoho mail dkim dreamhost protonmail "
    "hostingermail-a titan1 brevo1 brevo2 ctct1 ctct2 pm mandrill mte1 mte2 sig1 fm1 fm2 fm3"
).split()
MAX_PAGES = 12
MAX_NAMES = 300
MEDIA = re.compile(r"\.(?:avif|gif|ico|jpe?g|mp[34]|pdf|png|svg|ttf|webp|woff2?|zip)$", re.I)
PROBES = (
    [("", t) for t in ("A", "AAAA", "MX", "TXT", "CAA", "HTTPS")]
    + [(n, t) for n in HOSTS for t in ("A", "AAAA", "CNAME")]
    + [("_dmarc", "TXT"), ("_autodiscover._tcp", "SRV"), ("_sip._tls", "SRV"),
       ("_sipfederationtls._tcp", "SRV")]
    + [(f"{s}._domainkey", t) for s in SELECTORS for t in ("TXT", "CNAME")]
)


Answer = collections.namedtuple(
    "Answer", "status values auth referral alias", defaults=(frozenset(), True, False, frozenset()))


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
            if status in (*READ, "REFUSED"):
                break
    got, alias, referral, section = set(), set(), False, ""
    for line in out.splitlines():
        if line.startswith(";; ") and line.endswith("SECTION:"):
            section = line.split()[1]
            continue
        p = line.split(None, 4)
        if line.startswith(";") or len(p) != 5:
            continue
        if section == "ANSWER" and p[0].rstrip(".").lower() == name.rstrip(".").lower():
            if p[3] == rtype:
                got.add(norm(rtype, p[4]))
            if p[3] == "CNAME":  # it answers for every type, so whoever asks is told
                alias.add(norm("CNAME", p[4]))
        referral = referral or (section == "AUTHORITY" and p[3] == "NS")
    auth = bool(re.search(r"flags:[^;]*\baa\b", out))
    return Answer(status, frozenset(got), auth, referral and not auth and not got, frozenset(alias))


def norm(rtype: str, value: str) -> str:
    if rtype == "TXT":
        parts = re.findall(r'"((?:[^"\\]|\\.)*)"', value)
        return "".join(parts) if parts else value
    if rtype == "AAAA":
        return str(ipaddress.ip_address(value))
    if rtype in ("HTTPS", "SVCB"):  # Cloudflare changes this public key every few hours
        value = re.sub(r"\sech=\S+", "", value)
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


def fetch(url: str, timeout: float = 25, limit: int = 3_000_000) -> tuple[str, str]:
    """(address after redirects, text). Raises OSError or ValueError when it can't be read."""
    ask = urllib.request.Request(url, headers={"User-Agent": "FFC-nameserver-switch-check"})
    try:
        with urllib.request.urlopen(ask, timeout=timeout) as reply:
            return reply.geturl(), reply.read(limit).decode("utf-8", "replace")
    except http.client.HTTPException as exc:  # a link with a space in it, or an answer cut short
        raise OSError(str(exc)) from exc


def hosts_in(domain: str, text: str) -> set[str]:
    """Every host below the domain that a text names, whatever way its links are escaped."""
    text = re.sub(r"\\u002f", "/", urllib.parse.unquote(text), flags=re.I).replace("\\/", "/").lower()
    label = r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?"
    return set(re.findall(rf"(?<![\w.-])(?:{label}\.)+{re.escape(domain)}(?![\w-]|\.\w)", text))


def on_the_site(domain: str) -> tuple[set[str], bool]:
    """(hosts of the domain that the live site's pages use, could a page be read).

    A redirect is followed, so for a domain that only forwards the other site's pages are read: that
    site may load its images or styles from here.
    """
    found, links, read = set(), {}, False
    for host in (domain, "www." + domain):
        for scheme in ("https", "http"):
            try:
                url, text = fetch(f"{scheme}://{host}/")
            except (OSError, ValueError):
                continue
            read = True
            found |= hosts_in(domain, text) | hosts_in(domain, url)
            for link in re.findall(r"""(?:href|src)\s*=\s*["']([^"'#]+)""", text, re.I):
                full = urllib.parse.urljoin(url, html.unescape(link))
                at = urllib.parse.urlsplit(full)
                if at.scheme in ("http", "https") and at.hostname == urllib.parse.urlsplit(url).hostname and not MEDIA.search(at.path):
                    links[full] = None
            break

    def names(link: str) -> set[str]:
        try:
            return hosts_in(domain, fetch(link)[1])
        except (OSError, ValueError):
            return set()

    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        found = found.union(*pool.map(names, list(links)[:MAX_PAGES]))
    return found, read


def in_certificates(domain: str) -> set[str] | None:
    """Hosts below the domain in the public certificate logs, or None when no log could be read."""
    crt = "https://crt.sh/?output=json&q=%25." + domain
    spot = "https://api.certspotter.com/v1/issuances?include_subdomains=true&expand=dns_names&domain=" + domain
    # Both are free services that turn a busy caller away for a while, so a batch needs patience.
    for pause, url in ((0, crt), (0, spot), (15, crt), (30, crt), (60, crt), (0, spot)):
        time.sleep(pause)
        try:
            rows = json.loads(fetch(url, timeout=45, limit=60_000_000)[1])
            named = " ".join(n for r in rows for n in [r.get("name_value") or "", *(r.get("dns_names") or [])])
        except (OSError, ValueError, AttributeError, TypeError):
            continue
        return hosts_in(domain, named.replace("*.", " "))
    return None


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
    inside = lambda host: host == domain or host.endswith("." + domain)  # noqa: E731
    for (_, rtype), vals in values.items():
        for v in vals if rtype == "TXT" else ():
            if v.lower().startswith("v=spf1"):
                hosts = re.findall(r"(?:include|redirect|a|mx|exists)[:=]([^\s/]+)", v.lower())
                out |= {(h.rstrip("."), t) for h in hosts if inside(h.rstrip(".")) for t in ("A", "AAAA", "MX", "TXT")}
        if rtype in ("CNAME", "MX", "SRV", "NS"):
            for v in vals:
                host = v.split()[-1] if v.split() else ""
                if inside(host):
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


def read_today(domain: str, zone: dict, servers: list[str], ask=dig, also=()) -> tuple[dict, list[str], bool]:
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
    ask_for |= targets(domain, zone) | {k for k in also if k[1] in TYPES}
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
            if a.alias:
                today[(name, "CNAME")] = set(a.alias)
        ask_for |= targets(domain, today)
    if failed:
        return today, sorted(set(why)) + [f"{failed[0]}. Nothing more was read, run it again"], True
    same = {k for k in today if not k[0].startswith("*")}
    same |= {(n, t) for n in (domain, "www." + domain) for t in ("A", "AAAA", "CNAME", "MX", "TXT")}
    for other in alive[1:]:
        with concurrent.futures.ThreadPoolExecutor(6) as pool:
            for (name, rtype), a in zip(sorted(same), pool.map(lambda k: ask(k[0], k[1], other), sorted(same))):
                follows = rtype in ADDRESS and (name, "CNAME") in zone
                if a.status not in READ or (not follows and set(a.values) != today.get((name, rtype), set())):
                    why.append(f"{rtype} {name}: today's nameservers do not give the same answer")
    # A wildcard answers for every name that has nothing of its own. Where FFC's zone holds anything at
    # or below such a name, its own wildcard stops there, so that name is still compared.
    own = lambda name: any(n == name or n.endswith("." + name) for n, _ in zone)  # noqa: E731
    for (name, rtype), vals in list(today.items()):
        if not name.startswith("*") and name != domain and not own(name) and vals == today.get(("*." + domain, rtype)):
            del today[(name, rtype)]
    return today, sorted(set(why)), True


def covered(zone: dict, name: str, rtype: str) -> set[str]:
    """What FFC's zone answers: its own records, or those of the nearest wildcard above the name."""
    parts = name.split(".")
    for i in range(len(parts)):
        here = ".".join(parts[i:])
        if any(n == here or n.endswith("." + here) for n, _ in zone):
            return zone.get((here if i == 0 else "*." + here, rtype), set())
    return set()


def differences(zone: dict, today: dict, ask=dig) -> tuple[list[tuple[str, str, str]], list[str]]:
    """([(name, type, what would be lost or changed)], notes)."""
    bad, notes, quiet = [], [], 0
    wild = any(n.startswith("*.") for n, _ in today)
    for name, rtype in sorted(set(zone) | set(today)):
        if rtype not in TYPES:
            continue
        want, old = covered(zone, name, rtype), today.get((name, rtype), set())
        text = ""
        if is_proxy(rtype, old) or is_proxy(rtype, want - {PROXIED}):
            text = "today's answer is a proxy, so the real server is not known"
        elif PROXIED in want:
            text = ("FFC's zone answers through Cloudflare's proxy, for example a redirect. Until Cloudflare "
                    "marks the zone active, visitors get the stored address instead")
        elif want == old:
            continue
        elif not old:
            address = any(today.get((name, t)) for t in ADDRESS)
            if rtype == "CNAME" and address:
                continue  # judged on its address
            if today and (
                (rtype in ADDRESS and address)
                or rtype in ("MX", "CAA")
                or (rtype == "TXT" and any(re.match(r"v=(spf1|dmarc1)", v, re.I) for v in want))
                or (wild and not name.startswith(("_", "*")) and not any(n == name for n, _ in today))
            ):
                text = "new in FFC's zone, and it would change what visitors or mail get"
            else:
                quiet += 1
        elif rtype in ADDRESS and (name, "CNAME") in zone:
            host = min(zone[(name, "CNAME")])
            now = set() if host == PROXIED else set(ask(host, rtype, PUBLIC[0]).values)
            if now & old:
                notes.append(f"{rtype} {name}: follows a CNAME that gives today's address")
            else:
                text = "would follow a CNAME that gives a different address"
        elif not want:
            text = "not in FFC's zone, would be lost"
        else:
            text = "FFC's zone holds a different value"
        if text:
            bad.append((name, rtype, text))
    if quiet:
        notes.append(f"{quiet} record set(s) in FFC's zone that nobody answers for today")
    return bad, notes


def web_only(name: str, rtype: str) -> bool:
    """Can this difference reach the website and nothing else?"""
    return rtype in WEB and not name.startswith("_") and "._" not in name and name.split(".")[0] not in MAIL_HOSTS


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


def check_one(domain: str, web: bool, mail: bool, target: list[str], token: str, ask=dig) -> dict:
    row: dict = {"domain": domain, "accepted": web, "stops": [], "notes": []}
    z = prep.find_zone(domain, token)
    if not z:
        row["stops"].append("no zone in FFC's Cloudflare")
        return row
    zone = zone_values(imp.fetch_records(z["id"], token))
    servers, signed = registry(domain)
    row.update(records=sum(map(len, zone.values())), nameservers_now=servers)
    if not servers:
        row["stops"].append("the registry could not be read")
        return row
    if servers == target:
        row["done"] = True
        row["notes"].append("already on FFC's nameservers")
        return row
    if signed or any(ask(domain, "DS", p).values for p in PUBLIC):
        row["stops"].append("the registry holds a DNSSEC record from the old provider, or resolvers still "
                            "remember one: remove it, then wait a day")
    row.update(today={}, zone={}, alive=True)
    if z.get("status") == "active" and servers == sorted(z.get("name_servers") or []):
        row["same_zone"] = True
        row["notes"].append("this same zone already answers for it, under Cloudflare's own nameserver names")
        return row
    used, read = on_the_site(domain)
    issued = in_certificates(domain)
    more = sorted(used | (issued or set()))
    if len(more) > MAX_NAMES:
        row["stops"].append(f"{len(more)} names found on its site and in certificates, more than one run can compare")
        more = more[:MAX_NAMES]
    today, why, row["alive"] = read_today(domain, zone, servers, ask, also={(n, t) for n in more for t in (*ADDRESS, "CNAME")})
    row["stops"] += why
    if row["alive"] and issued is None:
        row["stops"].append("the certificate logs could not be read, so a name could be missed. Run it again")
    if row["alive"] and not read:
        row["notes"].append("no page of its site could be read, so its links were not checked")
    if not row["alive"] and not why:
        row["notes"].append("nobody answers for this domain today, so there is nothing to lose")
    lost, notes = differences(zone, today, ask)
    row["notes"] += notes
    live = {n for n, t in today if t in (*ADDRESS, "CNAME")}
    if any(("*." + domain, t) in today for t in (*ADDRESS, "CNAME")):
        live |= used  # the old wildcard answers for every one of them
    left_out = {n for n in used & live if not any(covered(zone, n, t) for t in (*ADDRESS, "CNAME"))}
    row["stops"] += [f"{n}: the live site's own pages use it, and FFC's zone has nothing for it. Add the record first"
                     for n in sorted(left_out)]
    unseen = 0
    for name, rtype, text in lost:
        if name in left_out and rtype in (*ADDRESS, "CNAME"):
            continue
        ok = web and (mail or web_only(name, rtype))
        if (name, rtype) not in today and name not in (domain, "www." + domain) and PROXIED in zone[(name, rtype)]:
            unseen += 1
            continue
        line = f"{rtype} {name}: {text}"
        row["notes" if ok else "stops"].append(line if web_only(name, rtype) or not ok else "ACCEPTED, MAIL: " + line)
    if unseen:
        row["notes" if web and mail else "stops"].append(f"{unseen} proxied record(s) at names nobody answers for today")
    row["today"] = {f"{n} {t}": sorted(v) for (n, t), v in today.items()}
    # Only what anybody can look up is written down. A server that is hidden today stays hidden.
    for (name, rtype), vals in zone.items():
        seen = today.get((name, rtype), set())
        if PROXIED in vals and (seen or name in (domain, "www." + domain)) or is_proxy(rtype, seen):
            row["zone"][f"{name} {rtype}"] = [ANY]
        elif seen:
            row["zone"][f"{name} {rtype}"] = sorted(vals)
        elif rtype == "CNAME" and any((name, t) in today for t in ADDRESS):
            row["zone"][f"{name} CNAME"] = [ANY]
    missing = serves(domain, keyed(row["zone"]), target, ask)
    if missing:
        row["notes"].append(f"FFC's nameservers do not serve it yet ({len(missing)} answers short); the zone job turns them on")
    return row


def check(domains: list[str], accept: list[str], mail: list[str], target: list[str], token: str, ask=dig) -> dict:
    target = sorted(target)

    def one(domain: str) -> dict:
        row = check_one(domain, domain in accept or domain in mail, domain in mail, target, token, ask)
        print(f"{domain}: {verdict(row)}", file=sys.stderr, flush=True)
        return row

    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        return {"target": target, "domains": list(pool.map(one, domains))}


def verdict(row: dict) -> str:
    if row["stops"]:
        return "STOP"
    if row.get("done"):
        return "already switched"
    if row["accepted"]:
        return "switch, differences accepted"
    if row.get("same_zone"):
        return "switch, same zone"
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
        asked = name.replace("*", "zq7probe", 1)
        a = ask(asked, rtype, target[0])
        got = set(a.values)
        if a.status not in READ:
            out.append(f"{rtype} {name}: {target[0]} did not answer")
        elif want == {ANY}:
            # Through the proxy, or as stored while the zone is still pending: an address, or an alias.
            if not a.alias and not any(ask(asked, t, target[0]).values for t in ADDRESS):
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
    if row.get("same_zone"):
        return out
    now, why, alive = read_today(domain, zone, servers, ask, also=before)
    out += why
    if alive != row["alive"]:
        out.append("somebody answers for it now" if alive else "nobody answers for it any more")
    for name, rtype in sorted(set(now) | set(before)):
        if rtype in ADDRESS and (name, "CNAME") in zone and now.get((name, rtype)):
            continue  # an address that follows another name may rotate
        if now.get((name, rtype)) != before.get((name, rtype)):
            out.append(f"{rtype} {name}: changed since the check")
    return out


def landed(target: list[str], domain: str, tries: int = 60, wait: float = 15) -> list[str]:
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
    domains = split_domains(a.domains)
    named = re.split(r"[,\s]+", a.accept.strip().lower())
    mail = split_domains(" ".join(x.removesuffix("+mail") for x in named if x.endswith("+mail")))
    accept = split_domains(" ".join(x for x in named if not x.endswith("+mail")))
    target = split_domains(a.target)
    if not domains or len(target) != 2:
        print("::error::name at least one domain, and exactly two nameservers")
        return 1
    stray = sorted((set(accept) | set(mail)) - set(domains))
    if stray:
        print("::error::accepted but not in the list: " + ", ".join(stray))
        return 1
    plan = check(domains, accept, mail, target, os.environ["CLOUDFLARE_API_TOKEN_FFC"])
    pathlib.Path(a.plan_out).write_text(json.dumps(plan, indent=1), encoding="utf-8")
    print(report(plan))
    stopped = [r["domain"] for r in plan["domains"] if r["stops"]]
    if stopped:
        print("::error::nothing will be switched until these are settled or left out: " + ", ".join(stopped))
    return 1 if stopped else 0


if __name__ == "__main__":
    sys.exit(main())
