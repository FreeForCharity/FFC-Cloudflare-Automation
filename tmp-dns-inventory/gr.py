import importlib.util,hashlib
from concurrent.futures import ThreadPoolExecutor as P
sp=importlib.util.spec_from_file_location("s","scripts/chk131tmp.py"); m=importlib.util.module_from_spec(sp); sp.loader.exec_module(m)
D="greenrecon.org"; OLD="athena.ns.cloudflare.com"; NEW="ns1.freeforcharity.org"
W="""uptime uptimekuma uptime-kuma kuma status monitor monitoring alerts alert notify notifications ntfy gotify smtp relay home homeserver home-server homelab lab server server1 srv nas proxmox pve plex jellyfin emby portainer grafana prometheus nextcloud cloud vpn wg wireguard tailscale git gitea github n8n npm proxy nginx traefik caddy dashboard dash homepage homarr heimdall casaos truenas unraid synology dsm coolify dokploy ha hass homeassistant home-assistant pihole pi pi-hole adguard dns vault vaultwarden bitwarden immich photos auth authentik authelia sso login ssh rdp remote guacamole code vscode docker linux ubuntu debian david davidgreen green dgreen admin api dev test ai ollama openwebui webui chat bot llm claude gpt files file share drive backup media music video tv sonarr radarr overseerr requests cockpit webmin zabbix netdata wazuh security firewall opnsense pfsense router business work office local box minecraft game games app apps web site old new staging www2 wp wordpress blog shop store donate events forms survey link links go r img image images tracking track click email em mail1 news newsletter send sender brevo bounce bounces mta mta-sts openpgpkey calendar meet recon muster veterans legion post64 portal intranet wiki docs notes paperless mealie calibre audiobookshelf navidrome syncthing filebrowser duplicati dozzle glances speedtest watchtower tunnel cf cloudflared ftp mqtt node red nodered frigate cam camera cameras door""".split()
T=[("",t) for t in("MX","TXT","CAA","HTTPS")]+[("_dmarc","TXT"),("_mta-sts","TXT"),("_smtp._tls","TXT"),("autodiscover","CNAME"),("lyncdiscover","CNAME"),("sip","CNAME"),("enterpriseregistration","CNAME"),("enterpriseenrollment","CNAME"),("msoid","CNAME"),("_sip._tls","SRV"),("_sipfederationtls._tcp","SRV"),("_autodiscover._tcp","SRV"),("_domainconnect","CNAME"),("_acme-challenge","TXT"),("_github-pages-challenge-freeforcharity","TXT")]
T+=[(s+"._domainkey",t) for s in m.SELECTORS+["brevo","mail","sib","sendinblue","selector1-greenrecon-org","cf2024-1","resend"] for t in("TXT","CNAME")]
def q(n,t):
    f=(n+"." if n else "")+D
    a,b=m.dig(f,t,OLD),m.dig(f,t,NEW)
    return n or "@",t,a,b
extra=sorted({x[:-len(D)-1] for x in (m.in_certificates(D) or set())|m.on_the_site(D)[0]})
print("cert/site names:",extra)
print("random name:",q("zq7probe","A")[2].status)
with P(12) as p:
    R=list(p.map(lambda k:q(*k),T+[(n,t) for n in sorted(set(W)|set(extra)|{"www"}) for t in("A","CNAME","TXT","MX")]))
for n,t,a,b in R:
    if a.values or b.values or a.status not in("NOERROR","NXDOMAIN"):
        tag="same" if a.values==b.values else f"DIFF only-old={len(a.values-b.values)} only-new={len(b.values-a.values)}"
        kind=sorted({v.split()[0][:12].split(":")[0].split("=")[0] for v in a.values-b.values}) if t=="TXT" else ("proxy" if m.is_proxy(t,a.values) else "")
        print(f"{n} {t}: old={a.status}/{len(a.values)} new={b.status}/{len(b.values)} {tag} {kind}")
