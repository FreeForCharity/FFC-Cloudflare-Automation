L=.tmp-mfgu3i/look.py
case "$1" in
 ctvip) python3 $L ctvip.org;;
 birf) python3 $L thebirf.org;;
 tca) python3 $L transferca.org; python3 .tmp2-mfgu3i/sg.py transferca.org nero.ns.cloudflare.com;;
 tls) for d in ctvip.org transferca.org thebirf.org homesforchange.org ksgf.org; do for h in $d www.$d; do
   echo "TLS $h $(echo | timeout 12 openssl s_client -connect 153.92.213.212:443 -servername $h 2>/dev/null | openssl x509 -noout -subject -issuer -enddate -ext subjectAltName 2>&1 | tr '\n' ' ')"; done; done;;
esac
