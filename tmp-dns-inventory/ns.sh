for d in freetoolsfornonprofits.org operationfullcircle.org qtbb.org tpainepta.org facinggiantsnc.com 3dmc2.com npfan.org; do
 for s in ns1.freeforcharity.org ns2.freeforcharity.org dane.ns.cloudflare.com; do echo "Q $d @$s $(dig +norec +time=4 +noall +comments +answer NS $d @$s | grep -E 'status|IN' | sed 's/;; ->>HEADER<<- opcode: QUERY, //' | tr '\n\t' '  ')"; done
 t=${d##*.}; p=$( [ $t = org ] && echo a0.org.afilias-nst.info || echo a.gtld-servers.net ); echo "Q REG $d $(dig +norec NS $d @$p +noall +authority | awk '{print $5}' | sort | tr '\n' ' ')"
done
