curl -sL -A "Mozilla/5.0 Chrome/130" -m 20 https://www.cityarts.net/ | grep -oE 'https://www.cityarts.net/[a-z0-9/_-]*' | sort -u | grep -v wp- | grep -v "net/$" | head -24 > /tmp/pg
xargs -P 6 -n1 curl -sL -A "Mozilla/5.0 Chrome/130" -m 20 < /tmp/pg | grep -oE '(https?:)?//cdn.sfcityarts.org/[^"'"'"' ),<>]+' | sed 's#^//#https://#' | sort -u > /tmp/fl
t(){ curl -sL -m 15 -o /dev/null -w "%{http_code}\n" "$1"; }; export -f t
echo "Q PAGES $(wc -l < /tmp/pg) FILES $(wc -l < /tmp/fl) $(xargs -P 8 -d '\n' -n1 bash -c 't "$0"' < /tmp/fl | sort | uniq -c | tr '\n' ' ')"
curl -sL -A "Mozilla/5.0 Chrome/130" -m 20 https://www.cityarts.net/ | wc -c | sed 's/^/Q LEN /'
