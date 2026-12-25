d=$1
echo "AF registry $(dig +norec NS $d @a0.org.afilias-nst.info +noall +authority | awk '{print $5}' | tr '\n' ' ')"
echo "AF rdap $(curl -s https://rdap.publicinterestregistry.org/rdap/domain/$d | python3 -c 'import json,sys; print([n["ldhName"] for n in json.load(sys.stdin)["nameservers"]])' 2>&1 | tail -1)"
for r in 1.1.1.1 8.8.8.8 9.9.9.9; do echo "AF $r NS $(dig +short NS $d @$r | sort | tr '\n' ' ') A $(dig +short A $d @$r | sort| tr '\n' ' ') MX $(dig +short MX $d @$r | sort| tr '\n' ' ')"; done
for u in http://$d/ https://$d/ http://www.$d/ https://www.$d/; do echo "AF $u $(curl -sS -m 25 -o /tmp/o -w '%{http_code} %{redirect_url} ip=%{remote_ip} verify=%{ssl_verify_result} bytes=%{size_download}' $u 2>&1) title=$(grep -oiE '<title>[^<]*' /tmp/o | head -1)"; done
