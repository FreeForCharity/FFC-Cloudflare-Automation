end=$(( $(date +%s) + 5 )); while :; do
 i=$(for ip in 185.199.108.153 185.199.111.153; do echo | timeout 10 openssl s_client -connect $ip:443 -servername greenrecon.org 2>/dev/null | openssl x509 -noout -ext subjectAltName 2>/dev/null | grep -c greenrecon; done | tr '\n' ' ')
 echo "Q $(date -u +%H:%M:%S) cert $i"; [ "$i" = "1 1 " ] && break; [ $(date +%s) -gt $end ] && break; sleep 30; done
echo "Q dkim $(dig +short @8.8.8.8 selector1._domainkey.greenrecon.org CNAME) $(dig +short @8.8.8.8 selector2._domainkey.greenrecon.org CNAME | grep -c .) brevo $(dig +short @8.8.8.8 brevo1._domainkey.greenrecon.org CNAME | grep -c .)$(dig +short @8.8.8.8 brevo2._domainkey.greenrecon.org CNAME | grep -c .) send $(dig +short @8.8.8.8 send.greenrecon.org ANY | grep -c .)"
# 1798481906
# 1798483131
# 1798494081
echo "Q https $(curl -s -o /dev/null -m 20 -w '%{http_code}/%{ssl_verify_result}' https://greenrecon.org/) www $(curl -s -o /dev/null -m 20 -w '%{http_code}/%{ssl_verify_result} %{redirect_url}' https://www.greenrecon.org/) http $(curl -s -o /dev/null -m 20 -w '%{http_code} %{redirect_url}' http://greenrecon.org/)"
for p in about contact privacy resources recon-muster get-involved; do echo "Q /$p/ $(curl -s -o /dev/null -m 15 -w '%{http_code}' https://greenrecon.org/$p/)"; done
echo "Q ns $(dig +noall +authority @a0.org.afilias-nst.info greenrecon.org NS | awk '{print $5}' | sort | tr '\n' ' ') mx $(dig +short @8.8.8.8 greenrecon.org MX) spf $(dig +short @8.8.8.8 greenrecon.org TXT | grep -c spf1) dmarc $(dig +short @8.8.8.8 _dmarc.greenrecon.org TXT | grep -c DMARC1)"

for h in greenrecon.org www.greenrecon.org; do
 for t in A AAAA CNAME CAA DS DNSKEY; do echo "Q dig $h $t 8.8.8.8: $(dig +short @8.8.8.8 $h $t | tr '\n' ' ') | 1.1.1.1: $(dig +short @1.1.1.1 $h $t | tr '\n' ' ')"; done
done
for t in A AAAA CAA; do echo "Q auth $t $(dig +noall +answer +comments @ns1.freeforcharity.org greenrecon.org $t | grep -vE '^$' | tr '\n' ' ' | cut -c1-300)"; done
echo "Q ghchal $(dig +short @8.8.8.8 _github-pages-challenge-FreeForCharity.greenrecon.org TXT | wc -l) acme $(dig +short @8.8.8.8 _acme-challenge.greenrecon.org TXT | wc -l) $(dig +short @8.8.8.8 _acme-challenge.greenrecon.org CNAME)"
echo "Q org-caa $(dig +short @8.8.8.8 org CAA)"
echo "Q hdr $(curl -sI -m 15 http://greenrecon.org/ | tr -d '\r' | grep -iE '^(HTTP|server|location|x-github|cf-ray)' | tr '\n' ' ') www $(curl -sI -m 15 http://www.greenrecon.org/ | tr -d '\r' | grep -iE '^(HTTP|server|location)' | tr '\n' ' ')"
echo "Q acmepath $(curl -s -o /dev/null -m 15 -w '%{http_code} %{redirect_url}' http://greenrecon.org/.well-known/acme-challenge/test)"

for n in athena nick dane zainab; do a=$(dig +short +time=4 +tries=1 @$n.ns.cloudflare.com greenrecon.org A 2>/dev/null | sort | tr '\n' ' '); st=$(dig +time=4 +tries=1 @$n.ns.cloudflare.com greenrecon.org A | grep -oE 'status: [A-Z]+'); case "$a" in *185.199.108.153*) w=pages;; "") w=no-answer;; *) w=other;; esac; echo "Q old $n $st -> $w"; done
echo "Q nsttl parent $(dig +noall +authority @a0.org.afilias-nst.info greenrecon.org NS | awk '{print $2}' | sort -u | tr '\n' ' ') old-child $(for n in athena dane; do dig +noall +answer @$n.ns.cloudflare.com greenrecon.org NS | awk '{print $2}' | sort -u | tr '\n' ' '; done)"
for r in 8.8.8.8 1.1.1.1 9.9.9.9 208.67.222.222; do echo "Q resolver $r NS $(dig +short @$r greenrecon.org NS | sort | tr '\n' ' ') A $(dig +short @$r greenrecon.org A | grep -c '^185.199.')"; done

for h in greenrecon.org www.greenrecon.org; do for ip in 185.199.108.153 185.199.110.153; do echo "Q3 cert $h @$ip $(echo | timeout 10 openssl s_client -connect $ip:443 -servername $h 2>/dev/null | openssl x509 -noout -subject -startdate 2>/dev/null | tr '\n' ' ')"; done; done
for u in https://greenrecon.org/ https://www.greenrecon.org/ http://greenrecon.org/ http://www.greenrecon.org/; do echo "Q3 $u $(curl -s -o /dev/null -m 15 -w '%{http_code} verify=%{ssl_verify_result} -> %{redirect_url}' $u)"; done
for n in athena nick ; do echo "Q3 old $n NS: $(dig +short +time=4 @$n.ns.cloudflare.com greenrecon.org NS | sort | tr '\n' ' ') apex-is-pages: $(dig +short +time=4 @$n.ns.cloudflare.com greenrecon.org A | grep -c '^185.199.1') apex-count: $(dig +short +time=4 @$n.ns.cloudflare.com greenrecon.org A | wc -l) ttl $(dig +noall +answer @$n.ns.cloudflare.com greenrecon.org A | awk '{print $2}' | sort -u | tr '\n' ' ') MX: $(dig +short @$n.ns.cloudflare.com greenrecon.org MX)"; done
echo "Q3 registry $(dig +noall +authority @a0.org.afilias-nst.info greenrecon.org NS | awk '{print $2,$5}' | tr '\n' ' ')"
