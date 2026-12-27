N=ns1.freeforcharity.org; O=athena.ns.cloudflare.com
echo "Q dmarc new=$(dig +short @$N _dmarc.greenrecon.org TXT | wc -l) same=$([ "$(dig +short @$N _dmarc.greenrecon.org TXT)" = "$(dig +short @$O _dmarc.greenrecon.org TXT)" ] && echo yes || echo no)"
for n in "" www.; do for t in A AAAA CNAME; do v=$(dig +short @$N ${n}greenrecon.org $t); echo "Q ${n}@ $t n=$(printf '%s' "$v" | grep -c .) hostpapa=$(echo "$v" | grep -cxF 216.222.200.253) github=$(echo "$v" | grep -cE '^185\.199\.|github\.io') private=$(echo "$v" | grep -cE '^192\.0\.2\.')"; done; done
echo "Q cloud new=$(dig +short @$N cloud.greenrecon.org | grep -c .)"
