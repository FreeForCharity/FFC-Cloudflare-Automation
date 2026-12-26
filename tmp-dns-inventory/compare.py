"""Compare each prepared zone, asked at its FFC name server, with what the domain answers today."""
import concurrent.futures as cf, re, subprocess, sys
FFCS = sys.argv[2].split(','); FFC = FFCS[0]
def dig(n, t, s, tries=4):
    for _ in range(tries):
        o = subprocess.run(["dig", "+noall", "+comments", "+answer", "+norecurse", "+time=4", "+tries=2", "@" + s, "-t", t, "-q", n], capture_output=True, text=True).stdout
        m = re.search(r"status: (\w+)", o)
        if m: break
    a = set()
    for l in o.splitlines():
        p = l.split(None, 4)
        if len(p) == 5 and not l.startswith(";") and p[3] == t and p[0].rstrip(".").lower() == n.rstrip(".").lower():
            v = p[4]
            v = "".join(re.findall(r'"((?:[^"\\]|\\.)*)"', v)) if t == "TXT" else " ".join(v.split()).lower()
            a.add(v)
    return (m[1] if m else "NOANSWER"), a
def ns_of(d):
    o = subprocess.run(["dig", "+short", "NS", d], capture_output=True, text=True).stdout.split()
    return [x.rstrip(".") for x in o]
zones, cur = {}, None
for l in open(sys.argv[1]):
    if l.startswith("$ZONE"): cur = l.split()[1]; zones[cur] = set()
    elif l.strip():
        p = l.split(None, 4); zones[cur].add((cur if p[0] == "@" else f"{p[0]}.{cur}", p[3]))
def one(d):
    states = {s.split(".")[0]: dig(d, "SOA", s)[0] for s in FFCS}
    FFC = next((s for s in FFCS if states[s.split(".")[0]] == "NOERROR"), FFCS[0]); st = str(states)
    live = ns_of(d); ok = 0; bad = []
    for n, t in sorted(zones[d]):
        q = n.replace("*", "zq7probe")
        _, new = dig(q, t, FFC)
        old = dig(q, t, live[0])[1] if live else None
        if new and new == old: ok += 1
        else: bad.append(f"{n} {t}: new={sorted(new)} today={sorted(old) if old is not None else 'no name server'}")
    return d, st, ok, len(zones[d]), bad
with cf.ThreadPoolExecutor(8) as ex:
    for d, st, ok, n, bad in ex.map(one, zones):
        print(f"CMP {d} zone={st} same={ok}/{n}")
        for b in bad: print("CMP    ", b[:400])
