#!/usr/bin/env bash
chk(){ local o=""; for h in greenrecon.org www.greenrecon.org; do for ip in 185.199.108.153 185.199.111.153; do s=$(echo | timeout 10 openssl s_client -connect $ip:443 -servername $h 2>/dev/null | openssl x509 -noout -subject 2>/dev/null); case "$s" in *greenrecon.org*) o="$o 1";; *) o="$o 0";; esac; done; done; echo "Q $(date -u +%H:%M:%S) apex,www cert:$o https $(curl -s -o /dev/null -m 10 -w '%{http_code}' https://greenrecon.org/) http $(curl -s -o /dev/null -m 10 -w '%{http_code}' http://greenrecon.org/)"; }
chk
for n in 1 2 3; do c=$(curl -s -m 25 -o c.json -w '%{http_code}' 'https://crt.sh/?q=greenrecon.org&output=json'); echo "Q crt.sh $c"; [ "$c" = 200 ] && break; sleep 5; done
c=$(curl -s -m 25 -o s.json -w '%{http_code}' 'https://api.certspotter.com/v1/issuances?domain=greenrecon.org&include_subdomains=true&expand=dns_names&expand=issuer'); echo "Q spotter $c"
python3 - <<'P'
import json
try:
    for x in json.load(open('s.json'))[-15:]: print('Q ct2',x['not_before'],x['not_after'][:10],x['issuer'].get('friendly_name') or x['issuer']['name'][:50],x['dns_names'])
except Exception as e: print('Q ct2 failed',type(e).__name__)
try:
    seen=set()
    for x in sorted(json.load(open('c.json')),key=lambda x:x['not_before'],reverse=True):
        k=(x['not_before'],x['issuer_name'][:50],x['name_value'].replace('\n',' '))
        if k in seen: continue
        seen.add(k); print('Q ct1',*k)
        if len(seen)>10: break
except Exception as e: print('Q ct1 failed',type(e).__name__)
P
chk
