import sys,time,json,importlib.util,pathlib,concurrent.futures as cf
H=pathlib.Path(__file__).parent
sp=importlib.util.spec_from_file_location("sw",H/"nameserver-switch-check.py"); sw=importlib.util.module_from_spec(sp); sp.loader.exec_module(sw)
z=dict(sw.prep.parse_blocks((H.parent/"zones.txt").read_text())); z["facinggiantsnc.com"]=[{"type":"A","name":n+"facinggiantsnc.com","content":"192.0.2.1","proxied":True} for n in("","www.")]
sw.prep.find_zone=lambda d,t:{"id":d}
sw.imp.fetch_records=lambda i,t:z[i]
def one(d):
    t=time.time()
    try: p=sw.check([d],[],["ns1.freeforcharity.org","ns2.freeforcharity.org"],"")
    except Exception as e: return d,repr(e),0,None
    return d,p,time.time()-t,sw.confirm(p,d,tries=1,wait=0)
with cf.ThreadPoolExecutor(10) as ex:
    for d,p,t,c in ex.map(one,sorted(z)):
        print("RL ==",d,round(t))
        if isinstance(p,str): print("RL ",p); continue
        r=p["domains"][0]
        print("RL ",sw.verdict(r),r.get("nameservers_now"))
        for x in r["stops"]: print("RL  STOP",x)
        for x in r["notes"]: print("RL  note",x)
        for x in c: print("RL  confirm",x)
