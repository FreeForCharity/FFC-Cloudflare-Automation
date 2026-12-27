for s in ns1.freeforcharity.org 1.1.1.1 8.8.8.8 9.9.9.9; do echo "Q DNS $s $(dig +short cdn.sfcityarts.org @$s | tr '\n' ' ')"; done
curl -sL -m 20 -A "Mozilla/5.0 Chrome/130" https://www.cityarts.net/ > /tmp/p
t(){ echo "Q FILE $(curl -sL -m 15 -o /dev/null -w '%{http_code} %{size_download} via%{num_redirects}' "$1") ${1##*/}"; }; export -f t
grep -oE 'https?://cdn.sfcityarts.org/[^"'"'"' ),<>]+' /tmp/p | sort -u | xargs -P 8 -d '\n' -n1 bash -c 't "$0"'
echo "Q CORS $(curl -sIL -m 15 -H 'Origin: https://www.cityarts.net' 'https://cdn.sfcityarts.org/wordpress/wp-content/themes/cityarts2023/style.css' | tr -d '\r' | grep -iE '^(HTTP|access-control|content-type|location)' | tr '\n' ';')"
