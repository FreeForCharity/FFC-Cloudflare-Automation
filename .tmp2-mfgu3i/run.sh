L=.tmp-mfgu3i/look.py
case "$1" in
 a) python3 $L cucu-il.org;;
 b) python3 $L scwcinc.org;;
 c) python3 $L ctvip.org;;
 d) python3 $L transferca.org;;
 e) for d in avengedfastpitch.org cucu-il.org amplifiedaid.org southamptonfriends.org; do for ip in 192.64.86.202 192.64.86.203; do
      echo "ORIGIN $d $ip $(curl -skI -m 15 --resolve $d:443:$ip https://$d/ | grep -iE '^(HTTP|location|server)' | tr -d '\r' | tr '\n' ' ') cert=$(echo | timeout 8 openssl s_client -connect $ip:443 -servername $d 2>/dev/null | openssl x509 -noout -subject -enddate 2>/dev/null | tr '\n' ' ')"
    done; done
    for d in e2inc.org nu4children.org scwcinc.org movewithcompassion.org teamwrangell.com tribute-aviation.com muckfichiganfactory.org lighthouseycs.org; do echo "HOST $d $(curl -sI -m 15 https://$d/ | grep -iE '^(HTTP|location)' | tr -d '\r' | tr '\n' ' ') www: $(curl -sI -m 15 https://www.$d/ 2>&1 | grep -iE '^(HTTP|location)' | tr -d '\r' | tr '\n' ' ')"; done;;
 f) python3 $L thebirf.org;;
esac
