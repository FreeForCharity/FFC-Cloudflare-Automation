one(){ d=$1; t=${d##*.}; p=$( [ $t = org ] && echo a0.org.afilias-nst.info || echo a.gtld-servers.net ); n=$(dig +norec NS $d @$p +noall +authority | awk '{print $5}' | sort | tr '\n' ' ')
echo "Q REG $d $n"; echo "Q MX $d now=[$(dig +short MX $d @1.1.1.1 | sort | tr '\n' ' ')] ffc=[$(dig +short MX $d @ns1.freeforcharity.org | sort | tr '\n' ' ')] goog=[$(dig +short MX $d @8.8.8.8 | sort | tr '\n' ' ')]"; }
export -f one; xargs -P 8 -n1 bash -c 'one $0' < tmp-dns-inventory/sw15.txt
python3 -u tmp-dns-inventory/web.py tmp-dns-inventory/sw15.txt
# 1798325042
