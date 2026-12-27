import subprocess,re,sys,html
from concurrent.futures import ThreadPoolExecutor
def get(u,follow=True):
    a=['curl','-sS','-m','25','-A','Mozilla/5.0','-D','-']+(['-L'] if follow else [])+['-w','\n@@%{http_code} %{url_effective}',u]
    try: p=subprocess.run(a,capture_output=True,timeout=40); return p.stdout.decode('utf8','replace') or 'ERR '+p.stderr.decode()[-90:]
    except Exception as e: return 'ERR '+str(e)[:80]
def summ(t):
    if t.startswith('ERR'): return t.strip()
    m=re.search(r'\n@@(\d+) (\S+)$',t); code,eff=m.groups() if m else('?','?')
    s=re.findall(r'(?im)^server:\s*(\S+)',t); g='gh' if re.search(r'(?im)^x-github-request-id',t) else ''
    ti=re.search(r'(?is)<title[^>]*>(.*?)</title>',t); ti=html.unescape(ti.group(1)).strip()[:60] if ti else ''
    return f"{code} {eff} [{','.join(s[-1:])} {g}] {ti!r}"
def one(d):
    loc=re.search(r'(?im)^location:\s*(\S+)',get(f'https://freeforcharity.github.io/FFC-EX-{d}/',False))
    prev=summ(get(f'https://freeforcharity.github.io/FFC-EX-{d}/'))
    live=summ(get(f'https://{d}/'))
    if live.startswith('ERR'): live+=' | http '+summ(get(f'http://{d}/'))
    return f"{d}\n   prev {prev}\n   live {live}"
names=open('trial/names.txt').read().split()
with ThreadPoolExecutor(16) as ex:
    for r in ex.map(one,names): print(r)
