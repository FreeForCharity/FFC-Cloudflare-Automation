for s in athena.ns.cloudflare.com ns1.freeforcharity.org; do dig +short @$s _dmarc.greenrecon.org TXT | sed -E 's/[A-Za-z0-9._+-]+@/<addr>@/g' | sed "s/^/Q $s /"; done
