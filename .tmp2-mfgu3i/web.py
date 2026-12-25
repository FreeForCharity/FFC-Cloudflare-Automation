"""TEMPORARY, branch only. Compares a public site through today's address and through its own server. Read-only."""
import re, subprocess, sys, difflib, time
IP="192.64.86.202"
UA="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
def get(u, ip=None):
    h=u.split("/")[2]; c=["curl","-sS","-m","25","-A",UA,"-D","-","-o","/tmp/b"]
    if ip: c+=["--resolve",f"{h}:443:{ip}","--resolve",f"{h}:80:{ip}"]
    r=subprocess.run(c+[u],capture_output=True,text=True,errors="replace")
    try: b=open("/tmp/b",errors="replace").read()
    except OSError: b=""
    H={}
    for l in r.stdout.splitlines():
        if ":" in l and not l.startswith("HTTP"): k,v=l.split(":",1); H[k.lower()]=v.strip()
    st=(re.findall(r"^HTTP/\S+ (\d+)",r.stdout,re.M) or ["ERR "+r.stderr.strip()[:90]])[-1]
    return st,H,b
def text(b):
    b=re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>"," ",b); b=re.sub(r"<[^>]+>"," ",b)
    return re.sub(r"\S*\[email.protected\]\S*|\S+@\S+","MAIL",re.sub(r"\s+"," ",re.sub(r"&\S+?;"," ",b))).strip()
def refs(b): return {re.sub(r"\?.*","",x) for x in re.findall(r"""(?:src|href)=["']([^"'#]+)""",b) if "/cdn-cgi/" not in x and not x.startswith("mailto")}
for d in sys.argv[1:]:
    st,H,home=get(f"https://{d}/")
    pages=[p for p in dict.fromkeys(re.findall(rf"""href=["'](https://(?:www\.)?{re.escape(d)}/[^"'#?]*)""",home)) if not re.search(r"\.\w{2,5}$|wp-json|wp-content|feed|xmlrpc",p)][:12]
    urls=[f"http://{d}/",f"http://www.{d}/",f"https://www.{d}/",f"https://{d}/",f"http://{d}/robots.txt",f"https://{d}/robots.txt",f"https://{d}/wp-login.php",f"https://{d}/wp-admin/",f"https://{d}/no-such-page-xyz/",f"https://{d}/wp-sitemap.xml"]
    if d=="cucu-il.org": urls+=["http://staging.cucu-il.org/","https://staging.cucu-il.org/"]
    if d=="amplifiedaid.org": urls+=["https://bots.amplifiedaid.org/"]
    for u in dict.fromkeys(urls+pages):
        a=get(u); b=get(u,IP); time.sleep(.6)
        ta,tb=text(a[2]),text(b[2]); s=difflib.SequenceMatcher(None,ta.split(),tb.split(),autojunk=False).ratio() if len(ta)<60000 else -1
        hk=[k for k in("strict-transport-security","content-security-policy","x-frame-options","cf-mitigated","cf-cache-status","via") if a[1].get(k)!=b[1].get(k)]
        same=a[0]==b[0] and a[1].get("location")==b[1].get("location") and s>.98
        ra,rb=refs(a[2]),refs(b[2])
        print("WEB","SAME" if same else "DIFF",u,"live",a[0],a[1].get("location",""),len(ta),"| server",b[0],b[1].get("location",""),len(tb),"text=%.3f"%s,"refs only live",sorted(ra-rb)[:4],"only server",sorted(rb-ra)[:4],"hdr",{k:(a[1].get(k,"-")[:60],b[1].get(k,"-")[:60]) for k in hk},flush=True)
    for h in (d,"www."+d):
        o=subprocess.run(f"echo | timeout 8 openssl s_client -connect {IP}:443 -servername {h} -verify_hostname {h} 2>/dev/null",shell=True,capture_output=True,text=True).stdout
        e=subprocess.run("openssl x509 -noout -issuer -enddate",shell=True,input=o,capture_output=True,text=True).stdout.replace("\n"," ")
        print("CERT",h,e,re.findall(r"Verify return code: .*",o)[:1],flush=True)
    m=re.findall(r"cdn-cgi/[\w/\-.]+|\[email&#160;protected\]|__cf_email__",home); print("CFX",d,sorted(set(m))[:8])
