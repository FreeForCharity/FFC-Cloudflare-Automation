import sys,re,json,subprocess,concurrent.futures as cf
def one(d):
    out={"d":d}
    for k in ("","www."):
        for sch in ("https","http"):
            p=subprocess.run(["curl","-sL","-m","25","--max-redirs","8","-A","Mozilla/5.0 (X11; Linux x86_64) Chrome/130","-D","/tmp/h_"+k+d,"-w","\n@@%{http_code} %{url_effective}",f"{sch}://{k}{d}/"],capture_output=True,text=True,errors="replace")
            body,_,tail=p.stdout.rpartition("\n@@"); code,_,url=tail.partition(" ")
            if code!="000": break
        t=re.search(r"<title[^>]*>(.*?)</title>",body,re.S|re.I)
        try: h=open("/tmp/h_"+k+d,errors="replace").read()
        except Exception: h=""
        hd={x.split(":")[0].lower():x.split(":",1)[1].strip()[:60] for x in h.splitlines() if ":" in x and x.split(":")[0].lower() in("server","x-github-request-id","x-powered-by","x-served-by","via","x-hcdn-cache-status","platform","x-wix-request-id","location","x-turbo-charged-by","cf-cache-status")}
        gen=re.search(r'name="generator" content="([^"]{0,50})',body)
        out[k or "@"]={"c":code,"u":url,"t":re.sub(r"\s+"," ",t[1]).strip()[:80] if t else "","n":len(body),"h":hd,"g":gen and gen[1]}
    return out
ds=open(sys.argv[1]).read().split()
with cf.ThreadPoolExecutor(8) as ex:
    for r in ex.map(one,ds): print("RL "+json.dumps(r,separators=(",",":")),flush=True)
