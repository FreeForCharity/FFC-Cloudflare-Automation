#!/usr/bin/env bash
chk(){ local o=""; for h in greenrecon.org www.greenrecon.org; do for ip in 185.199.108.153 185.199.111.153; do s=$(echo | timeout 10 openssl s_client -connect $ip:443 -servername $h 2>/dev/null | openssl x509 -noout -subject 2>/dev/null); case "$s" in *greenrecon.org*) o="$o 1";; *) o="$o 0";; esac; done; done; echo "Q $(date -u +%H:%M:%S) apex,www cert:$o https $(curl -s -o /dev/null -m 10 -w '%{http_code}' https://greenrecon.org/) http $(curl -s -o /dev/null -m 10 -w '%{http_code}' http://greenrecon.org/)"; }
chk; sleep 45; chk; sleep 40; chk
# w9
# w10
# w11
# w12
# w13
# w14
echo "Q edge $(echo | timeout 10 openssl s_client -connect www.cloudflare.com:443 -servername greenrecon.org 2>/dev/null | openssl x509 -noout -subject -issuer -startdate -ext subjectAltName 2>/dev/null | tr '\n' ' ')"
echo "Q pages-443 $(curl -sk -o /dev/null -m 10 -w '%{http_code}' https://greenrecon.org/) $(curl -sk -m 10 https://greenrecon.org/ | grep -oi '<title>[^<]*' | head -1) www $(curl -sk -o /dev/null -m 10 -w '%{http_code} %{redirect_url}' https://www.greenrecon.org/)"
# w16
# w17
# dec29
