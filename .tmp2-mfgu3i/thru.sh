# opens each site at the address our own zone gives
for d in "$@"; do for h in $d www.$d; do a=$(dig +short A $h @ns1.freeforcharity.org | tail -1); b=$(dig +short A $h @ns2.freeforcharity.org | tail -1)
for s in http https; do echo "THRU $s://$h/ ns1=$a ns2=$b $(curl -sS -m 25 -o /tmp/o -w '%{http_code} %{redirect_url} verify=%{ssl_verify_result} bytes=%{size_download}' --resolve $h:80:$a --resolve $h:443:$a $s://$h/ 2>&1)"; done; done
echo "HTTPREF $d $(curl -s -m 25 --resolve $d:443:192.64.86.202 https://$d/ | grep -oE "(src|href)=.http://[^\"' ]+" | sort | uniq -c | tr '\n' ';')"; echo "LIVEREF $d $(curl -s -m 25 https://$d/ | grep -oE "(src|href)=.http://[^\"' ]+" | sort | uniq -c | tr '\n' ';')"; done
