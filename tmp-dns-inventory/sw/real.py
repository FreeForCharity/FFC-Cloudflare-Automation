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
T0=time.time()
orig=sw.confirm
def show(d):
    r=one(d); d,p,t,c=r; out=[f"RL == {d} {round(t)}s"]
    if isinstance(p,str): out.append("RL  "+p)
    else:
        q=p["domains"][0]; out.append(f"RL  {sw.verdict(q)} {q.get('nameservers_now')}")
        out+=["RL  STOP "+x for x in q["stops"]]+["RL  note "+x for x in q["notes"]]+["RL  confirm "+x for x in c]
    print("\n".join(out),flush=True)
for d in sorted(z):
    if time.time()-T0>650: print("RL out of time at",d); break
    show(d)
print("RL total",round(time.time()-T0),"s")
