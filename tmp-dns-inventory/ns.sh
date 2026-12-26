python3 -u tmp-dns-inventory/sw/real.py 2>&1
for i in 1 2 3; do dig +short @1.1.1.1 tasteandseelocal.org.cdn.hstgr.net A; dig +short @ns1.dns-parking.com tasteandseelocal.org A; sleep 2; done 2>&1 | sed 's/^/RL taste /'
