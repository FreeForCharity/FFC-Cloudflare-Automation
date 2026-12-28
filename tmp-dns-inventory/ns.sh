end=$(( $(date +%s) + ${W:-1500} )); done_ns=
while :; do
 r=$(dig +noall +authority @a0.org.afilias-nst.info greenrecon.org NS | awk '{print $5}' | sort | tr '\n' ' ')
 a=$(dig +short @1.1.1.1 greenrecon.org A | sort | tr '\n' ' '); h=$(curl -s -o /dev/null -m 15 -w '%{http_code}' http://greenrecon.org/); s=$(curl -s -o /dev/null -m 15 -w '%{http_code}/%{ssl_verify_result}' https://greenrecon.org/)
 i=$(echo | timeout 10 openssl s_client -connect 185.199.108.153:443 -servername greenrecon.org 2>/dev/null | openssl x509 -noout -subject -issuer -ext subjectAltName 2>/dev/null | tr -d '\n' | cut -c1-200)
 echo "Q $(date -u +%H:%M:%S) registry [$r] a [$a] http $h https $s cert [$i]"
 case "$r" in *freeforcharity*) case "$i" in *greenrecon*) break;; esac;; esac
 [ $(date +%s) -gt $end ] && break; sleep 30
done
