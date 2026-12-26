import sys,time,json,importlib.util,pathlib,concurrent.futures as cf
H=pathlib.Path(__file__).parent
sp=importlib.util.spec_from_file_location("sw",H/"nameserver-switch-check.py"); sw=importlib.util.module_from_spec(sp); sp.loader.exec_module(sw)
z=dict(sw.prep.parse_blocks((H.parent/"zones.txt").read_text())); z["facinggiantsnc.com"]=[{"type":"A","name":n+"facinggiantsnc.com","content":"192.0.2.1","proxied":True} for n in("","www.")]
sw.prep.find_zone=lambda d,t:{"id":d}
sw.imp.fetch_records=lambda i,t:z[i]
T0=time.time()
for d in open(H.parent/"ten.txt").read().split()[:10]: z.setdefault(d,[])
p=sw.check(sorted(z),["facinggiantsnc.com"],[],["ns1.freeforcharity.org","ns2.freeforcharity.org"],"")
print("RL check",round(time.time()-T0),"s")
for r in p["domains"]:
    c=[] if r["stops"] else sw.confirm(p,r["domain"],tries=1,wait=0)
    print("RL ==",r["domain"],"|",sw.verdict(r)," ".join(r.get("nameservers_now",[]))[:60])
    for x in r["stops"]: print("RL  STOP",x)
    for x in r["notes"]: print("RL  note",x)
    for x in c: print("RL  confirm",x)
print("RL total",round(time.time()-T0),"s")
