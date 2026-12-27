import importlib.util,sys,time
from concurrent.futures import ThreadPoolExecutor as P
sp=importlib.util.spec_from_file_location("s","scripts/chk131tmp.py"); m=importlib.util.module_from_spec(sp); sp.loader.exec_module(m)
def one(d):
    t=time.time(); u,r=m.on_the_site(d); t2=time.time(); c=m.in_certificates(d)
    return f"{d}: read={r} used={sorted(u)} certs={None if c is None else sorted(c)[:15]} {t2-t:.0f}s {time.time()-t2:.0f}s"
with P(4) as p:
    for x in p.map(one,sys.argv[1:]): print(x)
