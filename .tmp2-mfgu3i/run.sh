case "$1" in
 a) python3 .tmp-mfgu3i/look.py avengedfastpitch.org;;
 b) for s in ns1.freeforcharity.org ns2.freeforcharity.org dorthy.ns.cloudflare.com; do for n in avengedfastpitch.org www.avengedfastpitch.org _dmarc.avengedfastpitch.org google._domainkey.avengedfastpitch.org autodiscover.avengedfastpitch.org; do for t in A AAAA CNAME MX TXT; do r=$(dig +short $t $n @$s | sort | tr '\n' ' '); [ -n "$r" ] && echo "QK $s $n $t $r"; done; done; done; bash .tmp2-mfgu3i/thru.sh avengedfastpitch.org;;
esac
