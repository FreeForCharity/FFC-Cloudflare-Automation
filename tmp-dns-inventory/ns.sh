cp tmp-dns-inventory/chk131.py scripts/chk131tmp.py; cp -n tmp-dns-inventory/cloudflare*.py scripts/
timeout 280 python3 tmp-dns-inventory/live.py | sed 's/^/Q /'
