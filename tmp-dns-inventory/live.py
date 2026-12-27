import importlib.util,sys
from concurrent.futures import ThreadPoolExecutor as P
sp=importlib.util.spec_from_file_location("s","scripts/chk131tmp.py"); m=importlib.util.module_from_spec(sp); sp.loader.exec_module(m)
def one(l):
    d,ns=l.split()[0],l.split()[1].split(",")[0].rstrip(".")
    c=m.in_certificates(d); u,_=m.on_the_site(d); out=[]
    for n in sorted((c or set())|u):
        o={t:m.dig(n,t,ns) for t in ("A","CNAME")}; w={t:m.dig(n,t,"ns1.freeforcharity.org") for t in ("A","CNAME")}
        out.append(f"{n} old={o['A'].status}:{len(o['A'].values|o['CNAME'].values)} new={w['A'].status}:{len(w['A'].values|w['CNAME'].values)}")
    return [f"{d} @{ns} certs={'unread' if c is None else len(c)}"]+["   "+x for x in out]
with P(3) as p:
    for r in p.map(one,[l for l in open("tmp-dns-inventory/oldns.txt") if len(l.split())>1]): print("\n".join(r),flush=True)
