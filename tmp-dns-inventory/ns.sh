q(){ echo "Q $1 $2 @$3 $(dig +time=4 +tries=1 $1 $2 @$3 | grep -vE '^;;? *(MSG|Query|WHEN|OPT|EDNS|global|Got|<)' | grep -E 'status|IN|EDE' | tr '\n\t' '  ')"; }
for h in npfan.org www.npfan.org tasteandseelocal.org www.tasteandseelocal.org; do for s in ns1.freeforcharity.org ns2.freeforcharity.org 1.1.1.1 8.8.8.8 9.9.9.9 127.0.0.53; do q $h A $s; done
echo "Q curl $h $(curl -sS -o /dev/null -m 15 -w '%{http_code} %{remote_ip} %{errormsg}' https://$h/ 2>&1)"; done
q npfan.org A brenna.ns.cloudflare.com; q www.npfan.org A brenna.ns.cloudflare.com; q tasteandseelocal.org A ns1.dns-parking.com
