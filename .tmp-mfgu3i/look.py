"""TEMPORARY, branch only. Reads public DNS and registry data for domains FFC is moving. Read-only."""
import concurrent.futures as cf, json, re, random, string, subprocess, sys, time, urllib.request
import dns.message, dns.query, dns.rdatatype, dns.rcode, dns.resolver, dns.flags

OURS = ["ns1.freeforcharity.org", "ns2.freeforcharity.org"]
TYPES = ["A", "AAAA", "CNAME", "MX", "TXT", "CAA", "SRV", "NS", "HTTPS", "TLSA", "DS"]
W = """www www2 mail mail1 mail2 webmail email e smtp smtps pop pop3 imap mx mx1 mx2 relay out ftp sftp ssh cpanel whm
webdisk cpcalendars cpcontacts autodiscover autoconfig calendar contacts drive docs sites groups start owa exchange remote vpn
lyncdiscover sip msoid enterpriseregistration enterpriseenrollment meet ns ns1 ns2 ns3 dns server server1 host web web1 old new
staging stage stg test testing dev beta demo preview sandbox backup temp tmp blog news shop store cart donate donations give giving
events event tickets register registration members member membership portal login account accounts admin app apps api cdn img images
static assets media files download downloads video videos tv live stream radio podcast forum community help support faq kb wiki docs2
status m mobile go link links click clicks track tracking t url info about contact forms form survey crm erp helpdesk ticket
volunteer volunteers training learn learning courses course lms academy school library archive gallery photos en es fr my secure ssl
pay payment payments billing invoice square paypal zeffy mta-sts newsletter mailer mailing lists list campaign em marketing bounce bounces
send sender mg mandrill mailgun sendgrid pm-bounces resend zoho zmail hub intranet office cloud git panel cp dashboard console
analytics stats data jobs careers partners board resources conference summit gala golf auction camp youth kids health care clinic
foundation fundraiser fundraising sponsors sponsor merch booking book schedule rsvp map maps local home main site website wordpress wp
cms joomla phpmyadmin mysql db localhost gateway proxy firewall monitor autoreply international north south east west
ffc fourthfest canada us uk il ca directory team staff hr finance outreach missions ministry prayer sermons church worship watch give2
_dmarc _domainkey _domainconnect _acme-challenge _acme-challenge.www _mta-sts _smtp._tls default._bimi _github-challenge-freeforcharity
_github-challenge-freeforcharity-org _github-pages-challenge-freeforcharity _github-pages-challenge-clarkemoyer _github-challenge-freeforcharity.www
_gh-freeforcharity-o _gh-freeforcharity-e _amazonses _vercel _dnsauth asuid _atproto _discord _twilio _netblocks _spf spf _spfv
_autodiscover._tcp _imap._tcp _imaps._tcp _pop3._tcp _pop3s._tcp _submission._tcp _submissions._tcp _smtp._tcp _caldav._tcp _caldavs._tcp
_carddav._tcp _carddavs._tcp _sip._tls _sip._tcp _sip._udp _sips._tcp _sipfederationtls._tcp _xmpp-client._tcp _xmpp-server._tcp _ldap._tcp
_kerberos._tcp _http._tcp _https._tcp _ftp._tcp _matrix._tcp _minecraft._tcp _stun._udp _turn._udp""".split()
SEL = """google google1 google2 20161025 20210112 20230601 default selector1 selector2 selector selector3 s1 s2 s3 s smtpapi m1 k1 k2 k3 k4 mail
mail1 mail2 dkim dkim1 dkim2 dkim-shared key key1 key2 zoho zoho1 zmail zohomail zohocampaigns zcsend zeptomail mandrill mte1 mte2 mx mxvault mg mailo pic
mailjet smtp smtp1 sm sendgrid sg brevo brevo1 brevo2 sib resend hostingermail hostingermail1 hostingermail2 hostingermail-a hostingermail-b hostingermail-c
hostinger titan titan1 titan2 neo neo1 fm1 fm2 fm3 mesmtp protonmail protonmail2 protonmail3 pm cf2024-1 cf2025-1 cf2026-1 cloudflare
everlytickey1 everlytickey2 eversrv ctct1 ctct2 litesrv ml ml1 mlsend hs1 hs2 hubspot cm klaviyo kl kl2 dk dk1 dk2 mta mta1 turbo-smtp
spacemail x main email e1 a1 a b x1 x2 private pps1 proofpoint 1 2 2020 2021 2022 2023 2024 2025 2026 200608 amazonses ses postmark intercom
cpanel wpmudev wpmu incsub zeffy givebutter bloomerang neon neoncrm blackbaud wix sq squarespace shopify godaddy secureserver dreamhost flock flockmail
s1024 s2048 s4096 krs scph0920 scph1220 sparkpost dka dkb authsmtp emailoctopus ortto acdkim1 acdkim2 activecampaign dynect sailthru bh mmdkim""".split()
NAMES = list(dict.fromkeys(["@"] + W + [f"{s}._domainkey" for s in SEL] + [f"_dmarc.{x}" for x in ("mail", "www", "em")] ))

ipc = {}
def ip(h):
    if h not in ipc:
        ipc[h] = [r.address for r in dns.resolver.resolve(h, "A")][0]
    return ipc[h]

def ask(name, t, server):
    q = dns.message.make_query(name, t); q.flags &= ~dns.flags.RD
    err = None
    for i in range(4):
        try:
            r, _ = dns.query.udp_with_fallback(q, ip(server), timeout=4)
            rc = dns.rcode.to_text(r.rcode())
            if rc == "SERVFAIL" and i < 3: time.sleep(.5); continue
            out, ttl = [], None
            for rr in r.answer:
                if rr.name.to_text().rstrip(".").lower() == name.lower():
                    if dns.rdatatype.to_text(rr.rdtype) == t or dns.rdatatype.to_text(rr.rdtype) == "CNAME":
                        ttl = rr.ttl
                        out += [(dns.rdatatype.to_text(rr.rdtype), rr.ttl, x.to_text()) for x in rr]
            deleg = [x.to_text() for rr in r.authority if dns.rdatatype.to_text(rr.rdtype) == "NS" and rr.name.to_text().rstrip(".").lower() == name.lower() for x in rr] if not r.answer else []
            if deleg and t == "NS": out += [("NS", rr.ttl, x) for x in deleg]
            return rc, out
        except Exception as e:
            err = type(e).__name__; time.sleep(.3 * (i + 1))
    return "ERR:" + str(err), []

def red(v): return re.sub(r"[\w.+%-]+@", "REDACTED@", v)

WILD = []
def scan(dom, server, names, ex):
    def one(n):
        f = dom if n == "@" else f"{n}.{dom}"
        rc, o = ask(f, "A", server)
        if WILD and n != "@" and rc == "NOERROR" and sorted(x[2] for x in o) == WILD and "_" not in n and n not in ("www", "mail"): return n, rc, {}
        if rc == "NXDOMAIN" or rc == "REFUSED" or rc.startswith("ERR"): return n, rc, {}
        got = {}
        for t in TYPES:
            rc2, o2 = (rc, o) if t == "A" else ask(f, t, server)
            if rc2.startswith("ERR") or rc2 == "SERVFAIL": got.setdefault("!", []).append(f"{t} {rc2}")
            for ty, ttl, v in o2:
                got.setdefault(ty, set()).add((ttl, red(v)))
        return n, rc, {k: sorted(v) for k, v in got.items()}
    res, bad = {}, []
    for n, rc, got in ex.map(one, names):
        if got: res[n] = got
        if rc not in ("NOERROR", "NXDOMAIN"): bad.append(f"{n}:{rc}")
    return res, bad

def http(u, t=25):
    r = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/rdap+json, application/json"})
    return json.load(urllib.request.urlopen(r, timeout=t))

def certs(dom):
    s, src = set(), []
    for lab, u in (("crt.sh", f"https://crt.sh/?q={dom}&output=json"),
                   ("certspotter", f"https://api.certspotter.com/v1/issuances?domain={dom}&include_subdomains=true&expand=dns_names")):
        for i in range(3):
            try:
                for c in http(u):
                    for n in (c.get("name_value", "").split("\n") if lab == "crt.sh" else c["dns_names"]):
                        n = n.lower().strip()
                        if n.endswith("." + dom) and "*" not in n and "@" not in n: s.add(n[:-len(dom) - 1])
                src.append(lab); break
            except Exception as e:
                last = f"{lab}!{type(e).__name__}{getattr(e,'code','')}"; time.sleep(6)
        else: src.append(last)
    return sorted(s), src

def reg(dom):
    tld = dom.rsplit(".", 1)[1]
    base = {"org": "https://rdap.publicinterestregistry.org/rdap", "com": "https://rdap.verisign.com/com/v1", "net": "https://rdap.verisign.com/net/v1"}.get(tld, "https://rdap.org")
    for i in range(3):
        try:
            j = http(f"{base}/domain/{dom}")
            rr = [e for e in j.get("entities", []) if "registrar" in e.get("roles", [])]
            nm = next((x[3] for x in rr[0]["vcardArray"][1] if x[0] == "fn"), None) if rr else None
            return {"registrar": nm, "events": {e["eventAction"]: e["eventDate"][:10] for e in j.get("events", [])}, "status": j.get("status"),
                    "ns": sorted(n["ldhName"].lower() for n in j.get("nameservers", [])), "dnssec": j.get("secureDNS", {}).get("delegationSigned")}
        except Exception as e:
            err = f"{type(e).__name__} {getattr(e,'code','')}"; time.sleep(3)
            if getattr(e, "code", 0) == 404: break
    return {"error": err}

def sub(dom, res):
    """Extra names worth asking for, from what the first look found."""
    x = set()
    for n in list(res):
        if n != "@" and not n.startswith("_") and "._" not in n:
            x |= {f"www.{n}", f"_dmarc.{n}", f"_acme-challenge.{n}", f"selector1._domainkey.{n}", f"selector2._domainkey.{n}", f"google._domainkey.{n}", f"default._domainkey.{n}"}
    return sorted(x)

def run(dom, extra):
    o = {"domain": dom, "reg": reg(dom)}
    ns = o["reg"].get("ns") or []
    if not ns:
        try: ns = sorted(r.target.to_text().rstrip(".").lower() for r in dns.resolver.resolve(dom, "NS"))
        except Exception as e: o["ns_error"] = type(e).__name__
    o["ns"] = ns
    ct, o["ct_src"] = certs(dom); o["ct"] = ct[:300]
    names = list(dict.fromkeys(NAMES + ct[:300] + extra))
    rnd = "zz" + "".join(random.choices(string.ascii_lowercase, k=12))
    with cf.ThreadPoolExecutor(24) as ex:
        good = []
        for s in ns:
            try:
                ip(s)
                if ask(dom, "SOA", s)[0].startswith(("ERR", "REFUSED")): o.setdefault("ns_bad", []).append(s + " no answer")
                else: good.append(s)
            except Exception as e: o.setdefault("ns_bad", []).append(s)
        if good:
            wc = ask(f"{rnd}.{dom}", "A", good[0]); o["wild"] = [wc[0], wc[1]]; WILD[:] = sorted(x[2] for x in wc[1])
            r1, b1 = scan(dom, good[0], names, ex)
            more = [n for n in sub(dom, r1) if n not in names]
            rm, _ = scan(dom, good[0], more, ex); r1.update(rm)
            r2, b2 = scan(dom, good[-1], names + more, ex)
            o["live"] = r1; o["bad"] = [b1[:8], len(b1), b2[:8], len(b2)]
            strip = lambda r: {n: {t: sorted(v for _, v in vs) if t != "!" else vs for t, vs in g.items()} for n, g in r.items()}
            a, b = strip(r1), strip(r2)
            o["pass2_diff"] = {n: [a.get(n), b.get(n)] for n in set(a) | set(b) if a.get(n) != b.get(n)}
        rc, _ = ask(dom, "SOA", OURS[0]); o["ours_rc"] = rc
        if rc == "NOERROR" and not set(OURS) & set(ns):
            o["ours"], ob = scan(dom, OURS[0], names, ex); o["ours_bad"] = len(ob)
    return o

if __name__ == "__main__":
    out = []
    for a in sys.argv[1:]:
        dom, *extra = a.split(",")
        t = time.time()
        try: o = run(dom, extra)
        except Exception as e: o = {"domain": dom, "fatal": f"{type(e).__name__}: {e}"}
        o["secs"] = round(time.time() - t)
        print("ROW " + json.dumps(o, separators=(",", ":")), flush=True)
