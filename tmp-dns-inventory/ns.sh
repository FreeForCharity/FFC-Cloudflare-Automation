cp tmp-dns-inventory/chk131.py scripts/chk131tmp.py
timeout 280 python3 tmp-dns-inventory/live.py sfcityarts.org letsleadwise.org qtbb.org safemap.org bboc4vets.org cactuswrenpreschool.com | sed 's/^/Q /'
