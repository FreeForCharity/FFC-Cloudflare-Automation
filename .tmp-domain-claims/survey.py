import csv, json, os, re, subprocess, concurrent.futures as cf, random, string, sys
def sh(*a, t=40):
    try: return subprocess.run(a, capture_output=True, text=True, timeout=t).stdout
    except Exception as e: return ''
def api(p):
    r = subprocess.run(['gh','api',p], capture_output=True, text=True, timeout=60)
    if r.returncode: return {'_err': (r.stderr or r.stdout)[:120]}
    return json.loads(r.stdout)
def dig(n, t):
    for i in range(2):
        o = subprocess.run(['dig','+short','+time=4','+tries=2','@1.1.1.1',n,t], capture_output=True, text=True)
        if o.returncode == 0: return [x for x in o.stdout.split('\n') if x and not x.startswith(';')]
    return ['ERR']
def curl(u):
    o = sh('curl','-s','-o','/dev/null','-m','20','-D','-','-w','\nZZ %{http_code} %{redirect_url} %{ssl_verify_result}', u)
    m = re.search(r'ZZ (\S+) (\S*) ?(\S+)', o)
    h = {k: v.strip() for k, v in re.findall(r'^(server|x-github-request-id|location|last-modified|etag|cf-ray):(.*)$', o, re.M|re.I)}
    return {'code': m and m[1], 'to': m and m[2], 'server': h.get('server') or h.get('Server'), 'gh': any(k.lower()=='x-github-request-id' for k in h), 'lm': next((v for k,v in h.items() if k.lower()=='last-modified'), None)}
repos = []
for p in range(1, 5):
    r = api(f'orgs/FreeForCharity/repos?type=public&per_page=100&page={p}')
    if isinstance(r, dict): print(r); break
    repos += r
    if len(r) < 100: break
print('repos', len(repos))
def repo(x):
    n = x['name']; o = {'repo': n, 'archived': x['archived'], 'has_pages': x['has_pages'], 'homepage': x['homepage'], 'forks': []}
    d = api(f'repos/FreeForCharity/{n}/deployments?environment=github-pages&per_page=5')
    if isinstance(d, list):
        for dep in d:
            s = api(f"repos/FreeForCharity/{n}/deployments/{dep['id']}/statuses?per_page=10")
            u = [y for y in s if y['state']=='success'] if isinstance(s, list) else []
            if u: o['deploy_url'], o['deploy_at'] = u[0]['environment_url'], u[0]['created_at']; break
    c = sh('gh','api',f'repos/FreeForCharity/{n}/contents/public/CNAME','-H','Accept: application/vnd.github.raw') or ''
    o['cname_file'] = c.strip() if '"message"' not in c else ''
    if x['has_pages']: o['io'] = curl(f'https://freeforcharity.github.io/{n}/')
    if x['forks_count']:
        f = api(f'repos/FreeForCharity/{n}/forks?per_page=100')
        for k in (f if isinstance(f, list) else []):
            e = {'full': k['full_name'], 'has_pages': k['has_pages']}
            if k['has_pages']: e['io'] = curl(f"https://{k['owner']['login'].lower()}.github.io/{k['name']}/")
            o['forks'].append(e)
    return o
with cf.ThreadPoolExecutor(12) as ex: R = list(ex.map(repo, repos))
doms = {r['Domain'].strip().lower() for r in csv.DictReader(open('sites-list/sites_list.csv')) if '.' in r['Domain']}
for r in R:
    m = re.match(r'FFC-EX-(.+\..+)$', r['repo'])
    if m: doms.add(m[1].lower())
    for u in (r.get('cname_file'), r.get('deploy_url'), (r.get('io') or {}).get('to')):
        h = re.sub(r'^https?://', '', u or '').split('/')[0].lower()
        if h and '.' in h and not h.endswith('github.io'): doms.add(re.sub(r'^www\.', '', h))
SUBS = 'www staging dev test beta blog shop store donate events app portal docs new old members wiki forum media mail go links form forms apply volunteer training learn academy status api'.split()
def dom(d):
    o = {'domain': d, 'ns': dig(d,'NS'), 'a': dig(d,'A'), 'aaaa': dig(d,'AAAA')}
    o['challenge'] = dig('_github-pages-challenge-freeforcharity.'+d, 'TXT')
    rnd = ''.join(random.choices(string.ascii_lowercase, k=14))
    o['wild'] = dig(f'{rnd}.{d}', 'A')
    o['subs'] = {}
    for s in SUBS:
        v = dig(f'{s}.{d}', 'A')
        if v and v != o['wild']: o['subs'][s] = v
    o['http'] = curl(f'https://{d}/')
    o['www'] = curl(f'https://www.{d}/') if 'www' in o['subs'] else None
    return o
with cf.ThreadPoolExecutor(16) as ex: D = list(ex.map(dom, sorted(doms)))
json.dump({'repos': R, 'domains': D}, open(sys.argv[1], 'w'), indent=0)
print(len(R), len(D))
