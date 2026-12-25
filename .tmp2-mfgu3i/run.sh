L=.tmp-mfgu3i/look.py
case "$1" in
 a) python3 $L thebirf.org ihadrousa.com;;
 b) python3 $L kieranrunnelsdev.com fairchance.us postpartumcarefoundation.org postpartumcarefoundation.com brianmustofoundation.org;;
 c) python3 $L southamptonfriends.org exceptionalridersprogram.org amplifiedaid.org;;
 d) python3 $L avengedfastpitch.org cucu-il.org;;
 e) for d in staging.cucu-il.org www.cucu-il.org www.avengedfastpitch.org www.amplifiedaid.org bots.amplifiedaid.org; do
      echo "ORIGIN $d $(curl -skI -m 15 --resolve $d:443:192.64.86.202 https://$d/ | grep -iE '^(HTTP|location|server)' | tr -d '\r' | tr '\n' ' ') cert=$(echo | timeout 8 openssl s_client -connect 192.64.86.202:443 -servername $d 2>/dev/null | openssl x509 -noout -ext subjectAltName 2>/dev/null | tail -1) LIVE $(curl -sI -m 15 https://$d/ | grep -iE '^(HTTP|location)' | tr -d '\r' | tr '\n' ' ')"; done;;
 f) python3 $L youngfatherscare.org nolefturns.org;;
esac
