# Read-only list of what the live WordPress publishes, a few requests with pauses.
D=$1; O=$2; mkdir -p $O; UA='Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36'
g(){ curl -sS -L -m 40 -A "$UA" -o "$O/$2" -w "%{http_code} %{url_effective} $2\n" "https://$D$1"; sleep 4; }
g /wp-sitemap.xml sitemap.xml
g '/wp-json/wp/v2/types' types.json
g '/wp-json/wp/v2/pages?per_page=100&_fields=id,slug,link,modified,date,title,status' pages.json
g '/wp-json/wp/v2/posts?per_page=100&_fields=id,slug,link,modified,date,title' posts.json
g '/wp-json/wp/v2/media?per_page=100&_fields=id,source_url,modified,mime_type' media.json
g '/wp-json/wp/v2/project?per_page=100&_fields=id,link,modified' project.json
g /robots.txt robots.txt
g /no-such-page-zz/ notfound.html
g '/?s=' search.html
for n in $D www.$D staging.$D $3; do echo "== $n"; for t in NS A AAAA CNAME MX TXT CAA; do dig +short $t $n @1.1.1.1 | sed "s/^/$t /"; done; done > $O/dns.txt
dig +short TXT _dmarc.$D @1.1.1.1 | sed 's/^/DMARC /' >> $O/dns.txt
[ -n "$3" ] && curl -sS -m 20 -I -L http://$3 >> $O/dns.txt 2>&1
curl -sS -m 20 -I https://$D/ > $O/headers.txt 2>&1
true
