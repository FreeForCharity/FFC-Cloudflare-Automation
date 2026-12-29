#!/usr/bin/env bash
chk(){ local o=""; for h in greenrecon.org www.greenrecon.org; do for ip in 185.199.108.153 185.199.111.153; do s=$(echo | timeout 10 openssl s_client -connect $ip:443 -servername $h 2>/dev/null | openssl x509 -noout -subject 2>/dev/null); case "$s" in *greenrecon.org*) o="$o 1";; *) o="$o 0";; esac; done; done; echo "Q $(date -u +%H:%M:%S) apex,www cert:$o https $(curl -s -o /dev/null -m 10 -w '%{http_code}' https://greenrecon.org/) http $(curl -s -o /dev/null -m 10 -w '%{http_code}' http://greenrecon.org/)"; }
chk; sleep 30; chk; sleep 15; chk
# w3
# w4
# w5
# w6
sleep 45; chk; sleep 45; chk
