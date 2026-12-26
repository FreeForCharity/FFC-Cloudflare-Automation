for h in tasteandseelocal.org www.tasteandseelocal.org npfan.org www.npfan.org 3dmc2.com stepeople.org nj4israel.org bowiesblessings.org wonderseedstudios.org; do
 echo "Q $h $(curl -sS -o /dev/null -m 12 -w '%{http_code} %{remote_ip} dns=%{time_namelookup} con=%{time_connect} tls=%{time_appconnect} %{errormsg}' https://$h/ 2>&1 | tail -1) sys=$(getent ahostsv4 $h | awk '{print $1}' | sort -u | tr '\n' ' ')"; done
echo "Q loc $(curl -s -m 5 https://ipinfo.io/region)"
