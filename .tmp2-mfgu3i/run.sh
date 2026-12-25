L=.tmp-mfgu3i/look.py
case "$1" in
 a) python3 $L cucu-il.org;;
 b) python3 $L avengedfastpitch.org;;
 c) for s in ns1 ns2; do for n in cucu-il.org www.cucu-il.org autodiscover.cucu-il.org lyncdiscover.cucu-il.org _dmarc.cucu-il.org enterpriseenrollment.cucu-il.org avengedfastpitch.org www.avengedfastpitch.org _dmarc.avengedfastpitch.org; do for t in A AAAA CNAME MX TXT; do r=$(dig +short $t $n @$s.freeforcharity.org | sort | tr '\n' ' '); [ -n "$r" ] && echo "QK $s $n $t $r"; done; done; done; echo "QK done"; bash .tmp2-mfgu3i/thru.sh cucu-il.org;;
esac
