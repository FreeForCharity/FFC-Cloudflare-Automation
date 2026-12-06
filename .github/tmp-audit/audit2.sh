#!/usr/bin/env bash
set -u
out=$1; : > "$out"
{
echo "#### final recheck $(date -u +%FT%TZ)"
for u in https://bucktownbullsbaseball.org/ http://bucktownbullsbaseball.org/ https://www.bucktownbullsbaseball.org/; do echo "$u $(curl -sS -m 15 -o /dev/null -w '%{http_code} %{redirect_url}' $u 2>&1)"; done
gh api repos/FreeForCharity/FFC-EX-bucktownbullsbaseball.org/pages --jq '"pages cname=\(.cname) https_enforced=\(.https_enforced) cert=\(.https_certificate.state // "none")"'
NS=$(dig +short @a.gtld-servers.net NS cortesdesignworks.com +noall +authority | awk '{print $NF}' | head -1)
echo "cortes delegated NS: $(dig @a.gtld-servers.net NS cortesdesignworks.com +noall +authority | awk '{print $NF}' | tr '\n' ' ')"
for t in MX TXT; do echo "cortes @$NS $t: $(dig +short @$NS $t cortesdesignworks.com | tr '\n' ' ')"; done
echo "cortes @$NS www: $(dig +short @$NS www.cortesdesignworks.com | tr '\n' ' ') mail: $(dig +short @$NS mail.cortesdesignworks.com | tr '\n' ' ')"
echo "cortes https: $(curl -sS -m 15 -o /dev/null -w '%{http_code}' https://cortesdesignworks.com/)"
} >> "$out" 2>&1
