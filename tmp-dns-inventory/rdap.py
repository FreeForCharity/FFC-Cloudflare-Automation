"""Read public registry (RDAP) facts for each domain. Prints domain facts only, no contacts."""
import json, sys, time, urllib.request, concurrent.futures as cf
boot = json.load(urllib.request.urlopen("https://data.iana.org/rdap/dns.json", timeout=30))
base = {t: s[1][0] for s in boot["services"] for t in s[0]}
def one(d):
    b = base.get(d.rsplit(".", 1)[1])
    if not b: return {"d": d, "err": "no rdap"}
    err = None
    for n in range(5):
        try:
            req = urllib.request.Request(b.rstrip("/") + "/domain/" + d, headers={"Accept": "application/rdap+json", "User-Agent": "curl/8"})
            j = json.load(urllib.request.urlopen(req, timeout=20))
            ev = {e["eventAction"]: e["eventDate"][:10] for e in j.get("events", [])}
            reg = [v[3] for e in j.get("entities", []) if "registrar" in e.get("roles", []) for v in e.get("vcardArray", [0, []])[1] if v[0] == "fn"]
            return {"d": d, "reg": reg[:1], "cre": ev.get("registration"), "exp": ev.get("expiration"), "chg": ev.get("last changed"), "xfr": ev.get("transfer"), "st": j.get("status"), "ns": [x["ldhName"].lower() for x in j.get("nameservers", [])], "sec": (j.get("secureDNS") or {}).get("delegationSigned")}
        except Exception as e:
            err = repr(e)[:80]; time.sleep(3 * (n + 1))
    return {"d": d, "err": err}
ds = open(sys.argv[1]).read().split()
with cf.ThreadPoolExecutor(3) as ex:
    for r in ex.map(one, ds): print("RDAP " + json.dumps(r, separators=(",", ":")), flush=True)
