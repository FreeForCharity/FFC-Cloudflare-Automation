import subprocess,sys,re,difflib
def g(u,ip=None):
    h=u.split("/")[2]
    return subprocess.run(["curl","-s","-m","25"]+(["--resolve",f"{h}:443:{ip}"] if ip else [])+[u],capture_output=True,text=True,errors="replace").stdout
for u in sys.argv[1:]:
    a,b=g(u),g(u,"192.64.86.202")
    f=lambda x:[l for l in x.replace("><",">\n<").splitlines() if l.strip()]
    d=[l for l in difflib.unified_diff(f(a),f(b),"live","server",lineterm="",n=0) if l[0] in "+-" and l[:3] not in("+++","---")]
    print("HD",u,len(a),len(b),"changed lines",len(d))
    for l in d[:14]: print("HD  ",re.sub(r"\S+@\S+","MAIL",l)[:260])
