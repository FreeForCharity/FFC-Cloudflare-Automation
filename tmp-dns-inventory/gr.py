import re,subprocess,difflib,html
L="https://greenrecon.org"; C="https://freeforcharity.github.io/FFC-EX-greenrecon.org"
def get(u):
    p=subprocess.run(["curl","-sL","-m","25","-A","Mozilla/5.0 Chrome/130","-w","\n@@%{http_code} %{url_effective} %{content_type}",u],capture_output=True,text=True,errors="replace"); b,_,t=p.stdout.rpartition("\n@@"); return b,t
def text(b):
    b=re.sub(r"(?is)<(script|style|svg).*?</\1>"," ",b); b=re.sub(r"(?s)<!--.*?-->"," ",b); b=re.sub(r"<[^>]+>","\n",b); return [re.sub(r"\s+"," ",html.unescape(x)).strip() for x in b.split("\n") if x.strip()]
seen,todo=set(),["/"]
while todo and len(seen)<60:
    p=todo.pop(0)
    if p in seen: continue
    seen.add(p); b,t=get(L+p); print("RL live",p,t,len(b))
    if "text/html" not in t: continue
    for h in re.findall(r'(?:href|src)="([^"#?]+)',b):
        if h.startswith(L): h=h[len(L):] or "/"
        if h.startswith("/") and not h.startswith("//") and h not in seen and "/cdn-cgi/" not in h: todo.append(h)
    if re.search(r"\.\w{2,5}$",p): continue
    b2,t2=get(C+p); 
    if t2.startswith("404") : b2,t2=get(C+p.rstrip("/")+"/index.html")
    d=[x for x in difflib.unified_diff(text(b),text(b2),lineterm="",n=0) if x[0] in "+-" and x[:3] not in("+++","---")]
    print("RL copy",t2,"text lines",len(text(b)),"differ",len(d))
    for x in d[:14]: print("RL    ",x[:150])
    print("RL forms/scripts",re.findall(r"<form[^>]*>",b)[:3],re.findall(r'<script[^>]*src="([^"]+)',b)[:6])
for p in ("/robots.txt","/sitemap.xml","/api","/.well-known/security.txt"): print("RL extra",p,get(L+p)[1])
b,_=get(L+"/"); print("RL head",re.findall(r'<link[^>]+>',b)[:12])
print("RL staging",get("https://staging.greenrecon.org/")[1])
