end=$(( $(date +%s) + ${W:-45} )); done_ns=
while :; do
 r=$(dig +noall +authority @a0.org.afilias-nst.info greenrecon.org NS | awk '{print $5}' | sort | tr '\n' ' ')
 a=$(dig +short @1.1.1.1 greenrecon.org A | sort | tr '\n' ' '); h=$(curl -s -o /dev/null -m 15 -w '%{http_code}' http://greenrecon.org/); s=$(curl -s -o /dev/null -m 15 -w '%{http_code}/%{ssl_verify_result}' https://greenrecon.org/)
 i=$(echo | timeout 10 openssl s_client -connect 185.199.108.153:443 -servername greenrecon.org 2>/dev/null | openssl x509 -noout -subject -issuer -ext subjectAltName 2>/dev/null | tr -d '\n' | cut -c1-200)
 echo "Q $(date -u +%H:%M:%S) registry [$r] a [$a] http $h https $s cert [$i]"
 case "$r" in *freeforcharity*) case "$i" in *greenrecon*) break;; esac;; esac
 [ $(date +%s) -gt $end ] && break; sleep 30
done
for p in "" about/ contact/ privacy/ resources/ recon-muster/ get-involved/; do echo "Q page /$p $(curl -s -m 15 -o /tmp/p -w '%{http_code}' --resolve greenrecon.org:80:185.199.108.153 http://greenrecon.org/$p) title $(grep -o '<title>[^<]*' /tmp/p | head -1 | cut -c8-70)"; done
for r in 1.1.1.1 8.8.8.8 9.9.9.9; do echo "Q via $r a $(dig +short @$r greenrecon.org A | tr '\n' ' ') mx $(dig +short @$r greenrecon.org MX) spf $(dig +short @$r greenrecon.org TXT | grep -c spf1) dkim $(dig +short @$r selector1._domainkey.greenrecon.org CNAME | grep -c onmicrosoft) dmarc $(dig +short @$r _dmarc.greenrecon.org TXT | grep -c DMARC1) auto $(dig +short @$r autodiscover.greenrecon.org CNAME) caa $(dig +short @$r greenrecon.org CAA | grep -c .) ns $(dig +short @$r greenrecon.org NS | sort | tr '\n' ' ')"; done
