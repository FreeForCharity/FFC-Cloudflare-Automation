echo "Q registry $(dig +noall +authority @a0.org.afilias-nst.info greenrecon.org NS | awk '{print $5}' | sort | tr '\n' ' ')"
for s in ns1 ns2; do for n in "" cloud. www. autodiscover. _dmarc. selector1._domainkey. selector2._domainkey. send. r.send. brevo1._domainkey. brevo2._domainkey.; do for t in A CNAME MX TXT; do
 a=$(dig +short @$s.freeforcharity.org ${n}greenrecon.org $t | sort); b=$(dig +short @athena.ns.cloudflare.com ${n}greenrecon.org $t | sort)
 [ -z "$a$b" ] && continue; [ "$a" = "$b" ] && r=same || r=DIFF; echo "Q $s ${n:-@} $t $r ffc=$(echo "$a" | grep -c .) old=$(echo "$b" | grep -c .)"; done; done; done
echo "Q ds $(dig +short greenrecon.org DS | grep -c .)"
echo "Q site $(curl -s -o /dev/null -m 20 -w '%{http_code}' https://greenrecon.org/) www $(curl -s -o /dev/null -m 20 -w '%{http_code}' https://www.greenrecon.org/) pages $(curl -s -o /dev/null -m 20 -w '%{http_code}' https://freeforcharity.github.io/FFC-EX-greenrecon.org/)"
