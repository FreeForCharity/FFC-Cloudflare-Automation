one(){ d=$1; t=${d##*.}; p=$(dig +short NS $t. | head -1); n=$(dig +norec NS $d @$p +noall +authority +answer | awk '$4=="NS"{print $5}' | sort -u | tr '\n' ' ')
echo "Q REG $d $n"; for t in A AAAA MX TXT; do for h in "" www. mail. _dmarc.; do for s in 1.1.1.1 ns1.freeforcharity.org; do v=$(dig +short $t $h$d @$s | sort | tr '\n' ' '); [ -n "$v" ] && echo "Q VAL $h$d $t @$s $v"; done; done; done; echo "Q SOA $d $(dig +short SOA $d @ns1.freeforcharity.org) | $(dig SOA $d @1.1.1.1 | grep -o 'status: [A-Z]*')"; }
export -f one; xargs -n1 bash -c 'one $0' < tmp-dns-inventory/sw15.txt
python3 -u tmp-dns-inventory/web.py tmp-dns-inventory/sw15.txt
# 2
