python3 -u tmp-dns-inventory/rdap.py tmp-dns-inventory/ten.txt 2>&1 | sed 's/^/RL /'
timeout 500 python3 -u tmp-dns-inventory/collect.py tmp-dns-inventory/ten.txt 2>&1 | sed 's/^/RL /'
for d in $(cat tmp-dns-inventory/ten.txt); do echo "RL web $d $(curl -s -o /dev/null -m 15 -w '%{http_code} %{redirect_url}' http://$d)"; done
