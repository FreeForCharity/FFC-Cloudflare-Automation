echo "Q ip $(curl -s -m 5 https://api.ipify.org | sed 's/\.[0-9]*$/.x/') res $(resolvectl dns 2>/dev/null | tr '\n' ' ')"
for i in 1 2 3; do for h in tasteandseelocal.org www.tasteandseelocal.org; do
 echo "Q $i $h sys=$(getent ahosts $h | awk '{print $1}' | sort -u | tr '\n' ' ') $(curl -4 -sS -o /dev/null -m 12 -w '%{http_code} %{remote_ip} t=%{time_connect} %{errormsg}' https://$h/ 2>&1 | tail -1)"; done; sleep 2; done
for s in 1.1.1.1 8.8.8.8 9.9.9.9 208.67.222.222 168.63.129.16 4.2.2.2; do for h in tasteandseelocal.org www.tasteandseelocal.org; do for t in A AAAA; do
 echo "Q $s $h $t $(dig +time=3 +tries=1 $t $h @$s | grep -E 'status|IN.*(A|CNAME).*[0-9a-z]$|EDE' | grep -v '^;tas\|^;www' | sed 's/.*status: \([A-Z]*\).*/\1/' | awk '{print $1,$4,$5}' | tr '\n' ' ')"; done; done; done
for ip in $(dig +short A tasteandseelocal.org @1.1.1.1; dig +short A tasteandseelocal.org @8.8.8.8; dig +short A tasteandseelocal.org @ns1.dns-parking.com); do echo "Q pin $ip $(curl -sS -o /dev/null -m 12 --resolve tasteandseelocal.org:443:$ip -w '%{http_code} %{errormsg}' https://tasteandseelocal.org/ 2>&1 | tail -1)"; done
echo "Q trace $(dig +trace +nodnssec A tasteandseelocal.org | tail -4 | tr '\n\t' '  ')"
