#!/usr/bin/env python3
"""Read-only: public DNS of a list of domains, straight from their own name servers. No credentials."""
import concurrent.futures as cf, json, random, re, string, subprocess, sys, time, urllib.request

DOMAINS = open(sys.argv[1]).read().split()
TYPES = ["A", "AAAA", "CNAME", "MX", "TXT", "CAA", "SRV", "NS", "HTTPS", "SVCB", "TLSA", "PTR", "NAPTR", "URI", "SSHFP", "LOC"]
KEYTYPES = {"A", "AAAA", "CNAME", "MX", "TXT", "CAA", "SRV", "NS", "HTTPS", "SVCB", "TLSA", "PTR", "NAPTR", "URI", "SSHFP", "LOC", "DS"}
HOSTS = """www mail webmail smtp smtp2 imap pop pop3 mx mx1 mx2 mx3 email mailer mailserver autodiscover autoconfig ftp sftp ssh cpanel whm webdisk cpcalendars cpcontacts
da directadmin panel plesk server server1 server2 host host1 vps ns ns1 ns2 ns3 ns4 dns dns1 dns2 localhost api app apps admin portal intranet vpn remote owa exchange lyncdiscover sip
enterpriseregistration enterpriseenrollment msoid blog shop store news events event calendar drive docs sites groups staging stage dev test testing demo beta old new legacy backup cdn static assets
img images media files download downloads m mobile wp wordpress web web1 www1 www2 ww site home donate donation donations give giving fundraise fundraising volunteer volunteers join member members membership
secure login auth sso id account accounts my help support helpdesk status forum forums community wiki kb learn training courses education school classes library jobs careers survey forms form info link links go
url track tracking click clicks e em email1 newsletter mailing list lists lp landing pages campaign marketing promo ads analytics stats metrics matomo git gitlab jenkins db mysql sql phpmyadmin pma redis
crm erp billing pay payments checkout cart invoice whmcs client clients customer customers partner partners sponsor sponsors photo photos gallery video videos live stream streaming tv radio podcast music
chat meet meeting zoom teams crew staff team hr finance board directors about contact sermon sermons church bible prayer kids youth food pantry cottages booking reservations reserve
bounce bounces return returns send sender sendgrid mailgun mg mandrill postmark pm-bounces ses resend brevo sib mta mta-sts relay outbound inbound spf dkim
hub office studio art arts market academy foundation resources map maps go2 local internal private proxy gateway gw router firewall monitor nagios
cloud nextcloud owncloud share s3 origin origin-www direct direct-connect dc cf _dc-mx _dc-srv ghost n8n vercel netlify preview uat qa sandbox prod production
xn--80 us uk en es fr app1 api2 graphql ws socket mqtt fonts css js google facebook apple alabama arizona grafana db1 k8s redirect r t l a b c x w ww2 www3 wwww""".split()
UNDERS = """_dmarc _domainkey _tcp _udp _tls _smtp._tls _mta-sts _acme-challenge _acme-challenge.www _github-challenge-freeforcharity _github-challenge-freeforcharity-org _gh-freeforcharity-o _gh-freeforcharity _github-pages-challenge-freeforcharity _github-pages-challenge-FreeForCharity
_domainconnect _dnslink _atproto _vercel _netlify _cf-custom-hostname _cf-custom-hostname.www _amazonses _mailchannels default._bimi _bimi _report._dmarc _spf _adsp._domainkey _psl _google _globalsign-domain-verification _dnsauth _pki-validation _zoho _openai _discord
_autodiscover._tcp _sip._tls _sipfederationtls._tcp _sip._tcp _sip._udp _imaps._tcp _imap._tcp _pop3._tcp _pop3s._tcp _submission._tcp _submissions._tcp _smtp._tcp _caldav._tcp _caldavs._tcp _carddav._tcp _carddavs._tcp
_xmpp-client._tcp _xmpp-server._tcp _ldap._tcp _kerberos._tcp _http._tcp _https._tcp _matrix._tcp _minecraft._tcp _caldavs _carddavs _facebook _canva-domain-verify _canva-domain-verify.www _shopify _wix cv""".split()
SELS = """google selector1 selector2 default k1 k2 k3 k4 s1 s2 s3 s1024 s2048 zoho zoho1 zmail zohomail zcsend dkim dkim1 dkim2 mail mail1 mail2 smtp smtpapi mandrill mte1 mte2 resend brevo1 brevo2 brevo sib mxvault titan titan1 titan2
hostingermail hostingermail1 hostingermail-a hostingermail-b hostingermail-c cf2024-1 cf2025-1 cf2026-1 pm pic krs krs2 fm1 fm2 fm3 protonmail protonmail2 protonmail3 ctct1 ctct2 kl kl2 ml litesrv ml1 mlsend x everlytickey1 everlytickey2 zendesk1 zendesk2
hs1 hs2 turbo-smtp sm smtp2go em amazonses ses mg mailo mailgun email krs mx key1 key2 key dk sig1 mailjet sendinblue scph0220 scph0420 scph0522 scph1022 scph0123 gm 20161025 20210112 20230601 20120113 20150623 wix wixmail squarespace constantcontact
bk bulk mta m1 m2 mc us mailpoet mailpoet1 mailpoet2 dreamhost dreamhost1 godaddy secureserver server emailit loops postmark pmta spop1024 1 2 a b neo neo1 neo2 stripe hubspot shopify shopifyemail 1google google1 google2 google2048 2024 2025 2026 da directadmin namecheap privateemail""".split()

def dig(name, rtype, server=None, extra=(), tries=2, timeout=4):
    cmd = ["dig", "+noall", "+comments", "+answer", "+authority", f"+time={timeout}", f"+tries={tries}", *extra]
    if server: cmd += ["@" + server, "+norecurse"]
    cmd += ["-t", rtype, "-q", name + "."]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=30).stdout
    except subprocess.TimeoutExpired:
        return "TIMEOUT", [], []
    st = re.search(r"status: (\w+)", out)
    ans, auth, sec = [], [], None
    for l in out.splitlines():
        if "ANSWER SECTION" in l: sec = ans; continue
        if "AUTHORITY SECTION" in l: sec = auth; continue
        if l.startswith(";") or not l.strip() or sec is None: continue
        p = l.split(None, 4)
        if len(p) == 5: sec.append([p[0].rstrip(".").lower(), int(p[1]), p[3], p[4]])
    return (st[1] if st else "NOANSWER"), ans, auth

def get(url, limit=3_000_000, timeout=40):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; dns-inventory)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.geturl(), dict(r.headers), r.read(limit).decode("utf-8", "replace")

def tld_servers(tld):
    return sorted(a[3].rstrip(".") for a in dig(tld, "NS")[1])[:3]

def ct(domain):
    names, src = set(), []
    for i in range(4):
        try:
            _, _, b = get(f"https://crt.sh/?q=%25.{domain}&output=json", timeout=60)
            for c in json.loads(b): names.update(n.strip().lower() for n in c["name_value"].split("\n"))
            src.append("crt.sh"); break
        except Exception as e: err = str(e)[:80]; time.sleep(6 + 6 * i)
    else: src.append("crt.sh FAILED " + err)
    try:
        after = ""
        for _ in range(6):
            _, _, b = get(f"https://api.certspotter.com/v1/issuances?domain={domain}&include_subdomains=true&expand=dns_names{after}")
            j = json.loads(b)
            for c in j: names.update(n.lower() for n in c["dns_names"])
            if len(j) < 100: break
            after = "&after=" + j[-1]["id"]
        src.append("certspotter")
    except Exception as e: src.append("certspotter FAILED " + str(e)[:80])
    return sorted(n for n in names if n == domain or n.endswith("." + domain)), src

def site(domain):
    out = {}
    names = set()
    for u in (f"https://{domain}/", f"https://www.{domain}/", f"http://{domain}/"):
        try:
            final, h, b = get(u, timeout=20)
            t = re.search(r"<title[^>]*>(.*?)</title>", b, re.S | re.I)
            out[u] = {"final": final.split("?")[0], "server": h.get("Server"), "powered": h.get("X-Powered-By"), "via": h.get("Via"), "title": (t[1].strip()[:90] if t else None), "len": len(b)}
            names |= {m.lower() for m in re.findall(r"(?:[a-z0-9_-]+\.)+" + re.escape(domain), b, re.I)}
            for path in ("robots.txt", "sitemap.xml"):
                try: names |= {m.lower() for m in re.findall(r"(?:[a-z0-9_-]+\.)+" + re.escape(domain), get(u + path, timeout=15)[2], re.I)}
                except Exception: pass
        except Exception as e: out[u] = {"error": str(e)[:100]}
    return out, sorted(names)

def rdap(domain):
    try:
        base = "https://rdap.verisign.com/com/v1/domain/" if domain.endswith(".com") else "https://rdap.publicinterestregistry.org/rdap/domain/"
        j = json.loads(get(base + domain, timeout=20)[2])
        reg = [v[3] for e in j.get("entities", []) if "registrar" in e.get("roles", []) for v in e.get("vcardArray", [0, []])[1] if v[0] == "fn"]
        return {"registrar": reg, "status": j.get("status"), "events": {e["eventAction"]: e["eventDate"][:10] for e in j.get("events", [])},
                "ns": sorted(n["ldhName"].lower() for n in j.get("nameservers", [])), "signed": j.get("secureDNS", {}).get("delegationSigned")}
    except Exception as e: return {"error": str(e)[:100]}

def run(domain):
    r = {"domain": domain, "rdap": rdap(domain)}
    tlds = tld_servers(domain.split(".")[-1])
    for s in tlds:
        st, ans, auth = dig(domain, "NS", s)
        ns = sorted(a[3].rstrip(".").lower() for a in ans + auth if a[2] == "NS" and a[0] == domain)
        if ns: r["delegation"] = ns; break
    r["ds"] = [a[3] for a in dig(domain, "DS", tlds[0])[1] if a[2] == "DS"]
    ns = r.get("delegation", [])
    good = []
    for s in ns:
        st, ans, _ = dig(domain, "SOA", s)
        r.setdefault("ns_state", {})[s] = st + (" soa" if any(a[2] == "SOA" for a in ans) else "")
        if any(a[2] == "SOA" for a in ans): good.append(s); r["soa"] = ans[0][3]
    r["ct"], r["ct_src"] = ct(domain)
    r["site"], r["site_names"] = site(domain)
    recs = {}
    r["records"] = []
    if not good:
        r["note"] = "no authoritative server answers"
        for t in ("A", "MX", "TXT"): 
            st, a, _ = dig(domain, t); r["records"] += a
        return r
    srv = good[0]
    def add(ans):
        for n, ttl, t, v in ans:
            if t in KEYTYPES and (n == domain or n.endswith("." + domain)): recs.setdefault((n, t, v), ttl)
    # every server must agree at the apex
    apex = {}
    for s in good:
        got = []
        for t in TYPES:
            st, a, _ = dig(domain, t, s); add(a); got += [f"{x[0]} {x[2]} {x[3]}" for x in a if x[2] in KEYTYPES and x[2] not in ("NS",)]
        apex[s] = sorted(set(got))
    r["apex_servers_agree"] = len({json.dumps(v) for v in apex.values()}) == 1
    if not r["apex_servers_agree"]: r["apex_by_server"] = apex
    # wildcard and what 'not there' looks like
    rnd = lambda: "zq" + "".join(random.choices(string.ascii_lowercase, k=12))
    wild = {}
    for base in ("", "_domainkey.", "www."):
        nm = f"{rnd()}.{base}{domain}"
        res = {t: dig(nm, t, srv) for t in ("A", "AAAA", "CNAME", "TXT", "MX")}
        wild[base or "apex"] = {"status": res["A"][0], "answers": sorted({f"{a[2]} {a[3]}" for v in res.values() for a in v[1]})}
    r["wildcard"] = wild
    wa = set(wild["apex"]["answers"]); normal = wild["apex"]["status"] == "NXDOMAIN"
    r["nxdomain_works"] = normal
    if wa: r["records"] += [["*." + domain, 0, *x.split(" ", 1)] for x in wa]
    # transfer, for hosts that allow it
    if not any(s.endswith("cloudflare.com") for s in good):
        try:
            o = subprocess.run(["dig", "+noall", "+answer", "+time=6", "+tries=1", "@" + srv, "-t", "AXFR", "-q", domain + "."], capture_output=True, text=True, timeout=25).stdout
            ax = [l.split(None, 4) for l in o.splitlines() if l and not l.startswith(";")]
            r["axfr"] = len(ax)
            if len(ax) > 2: add([[p[0].rstrip(".").lower(), int(p[1]), p[3], p[4]] for p in ax if len(p) == 5])
        except Exception as e: r["axfr"] = str(e)[:60]
    names = {h.lower() + "." + domain for h in HOSTS + UNDERS}
    names |= {f"{s}._domainkey.{domain}" for s in SELS}
    names |= {n.replace("*.", "") for n in r["ct"]} | set(r["site_names"])
    names.discard(domain)
    seen, exist = set(), {}
    def probe(n):
        st, a, _ = dig(n, "A", srv)
        if st in ("TIMEOUT", "NOANSWER"): time.sleep(2); st, a, _ = dig(n, "A", srv)
        return n, st, a
    def full(n):
        o = []
        for t in TYPES:
            st, a, _ = dig(n, t, srv); o += a
        return o
    todo = names; rounds = 0; bad = []
    while todo and rounds < 5:
        rounds += 1
        with cf.ThreadPoolExecutor(8) as ex: res = list(ex.map(probe, sorted(todo)))
        seen |= todo; hit = []
        for n, st, a in res:
            if st in ("NOERROR",): hit.append(n)
            elif st != "NXDOMAIN": bad.append([n, st])
        with cf.ThreadPoolExecutor(8) as ex: fr = list(ex.map(full, hit))
        nxt = set()
        for n, a in zip(hit, fr):
            real = [x for x in a if not (f"{x[2]} {x[3]}" in wa and x[0] == n)]
            add(real); exist[n] = len(real)
            for x in a:
                v = x[3].rstrip(".").lower().split()[-1] if x[2] in ("CNAME", "MX", "SRV", "NS") else ""
                if v.endswith("." + domain): nxt.add(v)
        for (n, t, v) in recs:
            if t in ("MX", "SRV", "CNAME", "NS"):
                h = v.rstrip(".").lower().split()[-1]
                if h.endswith("." + domain): nxt.add(h)
            if t == "TXT":
                nxt |= {m.lower() for m in re.findall(r"(?:include:|a:|mx:|redirect=)((?:[a-z0-9_-]+\.)+" + re.escape(domain) + ")", v, re.I)}
        # one more ring: common names under names that exist
        for n in hit:
            if normal and not n.split(".")[0].startswith("_") and "_" not in n: nxt |= {f"www.{n}", f"_dmarc.{n}", f"_domainkey.{n}", f"_acme-challenge.{n}"}
            if n.endswith("._domainkey." + domain) or not n.startswith("_domainkey."): continue
            nxt |= {f"{s}.{n}" for s in SELS}
        todo = nxt - seen
    r["empty_names"] = sorted(n for n, c in exist.items() if c == 0) if normal else "n/a"
    r["odd"] = bad[:20]; r["odd_n"] = len(bad); r["probed"] = len(seen)
    r["records"] += [[n, ttl, t, v] for (n, t, v), ttl in sorted(recs.items())]
    return r

with cf.ThreadPoolExecutor(5) as ex:
    futs = {ex.submit(run, d): d for d in DOMAINS}
    for f in cf.as_completed(futs):
        try: res = f.result()
        except Exception as e: res = {"domain": futs[f], "FAILED": repr(e)}
        print("INV " + json.dumps(res), flush=True)
# sharded
