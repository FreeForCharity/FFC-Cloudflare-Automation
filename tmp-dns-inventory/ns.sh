curl -sL -m 20 http://escdcpac.org/ | python3 -c "
import sys,re,html
b=sys.stdin.read(); b=re.sub(r'<(script|style).*?</\1>','',b,flags=re.S|re.I); t=html.unescape(re.sub(r'<[^>]+>','\n',b))
for l in t.split('\n'):
    l=l.strip()
    if l: print('Q',l[:300])" | head -60
