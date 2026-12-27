for q in sfcityarts.org; do for i in 1 2 3; do curl -s -m 25 "https://crt.sh/?q=%25.$q&output=json" -o /tmp/c.json -w "Q crt %{http_code} %{size_download}\n"; python3 - <<'P' && break
import json
d=json.load(open('/tmp/c.json')); r=sorted((x['not_before'][:10],x['issuer_name'][:60],x['name_value'].replace('\n',' ')) for x in d)
print('Q CTN',sorted({n for x in d for n in x['name_value'].split()})); [print('Q CT',*x) for x in r[:8]]; print('Q CT ..',len(r),r[-1])
P
sleep 5; done; done
curl -s -m 25 'https://api.certspotter.com/v1/issuances?domain=sfcityarts.org&include_subdomains=true&expand=dns_names&expand=issuer' | cut -c1-900 | sed 's/^/Q CS /'
curl -s -m 25 'https://urlscan.io/api/v1/search/?q=domain:sfcityarts.org&size=50' | python3 -c 'import json,sys;d=json.load(sys.stdin);r=sorted((x["task"]["time"][:10],x["page"].get("domain"),x["page"].get("ip"),x["page"].get("asnname"),x["page"].get("server"),x["task"]["url"][:80]) for x in d["results"]);print("Q US",d.get("total"));[print("Q US",*x) for x in r[:12]+r[-3:]]'
