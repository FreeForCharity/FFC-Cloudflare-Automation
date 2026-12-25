O="$1"; mkdir -p "$O"; cd "$O"; UA='Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36'
n=0; while read -r u; do n=$((n+1)); curl -sL -A "$UA" -m 30 -o "logo$n" -w "%{http_code} %{content_type} %{size_download} logo$n $u\n" "$u" >> logos.txt; file "logo$n" >> logos.txt; done <<'L'
https://encrypted-tbn0.gstatic.com/images?q=tbn:ANd9GcT0cPyyn8p3qQeiYfmFkDyQUeqP9iL1DJVTgg&s
https://encrypted-tbn0.gstatic.com/images?q=tbn:ANd9GcTCl50DccfjZVCLGqWne-cNlkWNdaTvcZxHXA&s
https://marvel-b1-cdn.bc0a.com/f00000000294155/www.chamberlinltd.com/hubfs/Logos/chamberlin--oval-logo.png
https://media.licdn.com/dms/image/v2/C4E0BAQHmTspG2pnIaQ/company-logo_200_200/company-logo_200_200/0/1631364265678?e=2147483647&v=beta&t=8888UJVMK5J1yn-gFR5mwBYlXRUM2G734fIYG92bpIk
L
while read -r u; do curl -sL -A "$UA" -m 30 -o /dev/null -w "%{http_code} $u -> %{url_effective}\n" "$u" >> links.txt; done <<'L'
http://www.tommyestes.com/
https://askjan.org/info-by-role.cfm
https://bbtrails.org/
https://beckettelectrical.com/
https://buildwellhealth.com/
https://coreconstruction.com/locations/texas/
https://crctx.org/
https://gracetherapyaustin.com/
https://hillcountry.org/veteran-services/
https://integralcare.org/en/adult-service/
https://jmarsolutions.net/product/rapid-rehydration-drops/
https://joeris.com/
https://laforceinc.com/
https://namicentraltx.org/
https://organizationalwellness.com/
https://pecancreekeap.com/
https://www.agc.org/connect/chapters
https://www.agcaustin.org/
https://www.chamberlinltd.com/
https://www.class7prod.com/
https://www.healingwithhorsesranch.org/
https://www.milwaukeetool.com/
https://www.safeproject.us/
https://www.simplesparrow.farm/
https://www.tecovas.com/
https://gravatar.com/
L
