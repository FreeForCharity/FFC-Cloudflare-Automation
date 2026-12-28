end=$(( $(date +%s) + 5 )); while :; do
 i=$(for ip in 185.199.108.153 185.199.111.153; do echo | timeout 10 openssl s_client -connect $ip:443 -servername greenrecon.org 2>/dev/null | openssl x509 -noout -ext subjectAltName 2>/dev/null | grep -c greenrecon; done | tr '\n' ' ')
 echo "Q $(date -u +%H:%M:%S) cert $i"; [ "$i" = "1 1 " ] && break; [ $(date +%s) -gt $end ] && break; sleep 30; done
echo "Q dkim $(dig +short @8.8.8.8 selector1._domainkey.greenrecon.org CNAME) $(dig +short @8.8.8.8 selector2._domainkey.greenrecon.org CNAME | grep -c .) brevo $(dig +short @8.8.8.8 brevo1._domainkey.greenrecon.org CNAME | grep -c .)$(dig +short @8.8.8.8 brevo2._domainkey.greenrecon.org CNAME | grep -c .) send $(dig +short @8.8.8.8 send.greenrecon.org ANY | grep -c .)"
# 1798481906
# 1798483131
