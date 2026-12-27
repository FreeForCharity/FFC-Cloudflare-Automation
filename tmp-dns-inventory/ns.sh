one(){ d=$1; t=${d##*.}; p=$(dig +short NS $t. | head -1); n=$(dig +norec NS $d @$p +noall +authority +answer | awk '$4=="NS"{print $5}' | sort -u | tr '\n' ' ')
echo "Q REG $d $n"; echo "Q MX $d now=[$(dig +short MX $d @1.1.1.1 | sort | tr '\n' ' ')] ffc=[$(dig +short MX $d @ns1.freeforcharity.org | sort | tr '\n' ' ')] goog=[$(dig +short MX $d @8.8.8.8 | sort | tr '\n' ' ')]"; }
export -f one; xargs -P 8 -n1 bash -c 'one $0' < tmp-dns-inventory/sw15.txt
cmpq(){ d=$1 o=$2 h=$3 t=$4; [ $h = @ ] && f=$d || f=$h.$d; g(){ dig +time=3 +tries=2 $f $t @$1 +noall +answer +comments | awk '/status:/{sub(",","",$6);s=$6} /^[^;]/&&NF{ $1="";$2="";print} END{print "z" s}' | sort; }
a=$(g $o); b=$(g ns1.freeforcharity.org); p=$(dig +short $f $t @1.1.1.1 | sort | md5sum); q=$(dig +short $f $t @ns1.freeforcharity.org| sort | md5sum)
[ "$a" = "$b" ] && r=same || r=DIFF; [ "$(echo "$a" | wc -l)" = 1 ] && [ "$(echo "$b" | wc -l)" = 1 ] && r=none$( [ "${a#z}" = "${b#z}" ] || echo "($a/$b)" ); echo "Q CMP $r $f $t $( [ "$r" = DIFF ] && echo "old=$(echo "$a" | wc -l) new=$(echo "$b"|wc -l) oldst=$(echo "$a"|tail -1)")"; }
export -f cmpq
( for h in @ www app blog crm donation services mentors lta letstalk lyncdiscover google._domainkey _dmarc _vercel _sipfederationtls._tcp _acme-challenge.crm _acme-challenge.donation _acme-challenge.letstalk mail autodiscover; do for t in A AAAA MX TXT CNAME SRV CAA; do echo "letsleadwise.org sonny.ns.cloudflare.com $h $t"; done; done
for h in @ www mail webmail ftp cpanel google._domainkey _dmarc default._domainkey autodiscover; do for t in A AAAA MX TXT CNAME CAA; do echo "cactuswrenpreschool.com ns14.wixdns.net $h $t"; echo "thephysicalinvestor.com dns1.name-services.com $h $t"; echo "sfcityarts.org eve.ns.cloudflare.com $h $t"; done; done ) | xargs -P 24 -L1 bash -c 'cmpq $0 $1 $2 $3' > /tmp/c.txt
grep -E 'DIFF|\(' /tmp/c.txt; awk '{split($4,a,"."); print $3}' /tmp/c.txt | sort | uniq -c | sed 's/^/Q TOT /'
for h in app blog crm donation services mentors lta letstalk; do echo "Q SUB $h $(curl -sL -m 15 -o /dev/null -w '%{http_code} %{url_effective}' https://$h.letsleadwise.org/)"; done
for u in facinggiantsnc.com www.facinggiantsnc.com sfcityarts.org www.sfcityarts.org; do for s in http https; do echo "Q FWD $s://$u $(curl -s -m 15 -o /dev/null -w '%{http_code} %{redirect_url}' $s://$u/test)"; done; done
python3 -u tmp-dns-inventory/web.py tmp-dns-inventory/sw15.txt
# 1798335498
