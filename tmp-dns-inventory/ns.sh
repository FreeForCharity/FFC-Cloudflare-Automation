curl -s -m 40 -o /tmp/w.txt https://raw.githubusercontent.com/danielmiessler/SecLists/master/Discovery/DNS/subdomains-top1million-5000.txt || true; wc -l /tmp/w.txt | sed 's/^/Q W /'
cat > /tmp/h.py <<'P'
import subprocess,sys,random
W=[x.strip() for x in open('/tmp/w.txt') if x.strip()][:1500]+"cdn media images img static assets files uploads content donate events shop store s3 video stream feeds lyncdiscover".split()
for line in open('tmp-dns-inventory/oldns.txt'):
    d,ns=line.split()
    if d in('sfcityarts.org',) or True:
        def ask(server,names):
            f='/tmp/q'; open(f,'w').write("".join(f"{n}.{d} A\n" for n in names))
            o=subprocess.run(['dig','@'+server,'+noall','+answer','+time=3','+tries=2','-f',f],capture_output=True,text=True).stdout
            s={}
            for l in o.splitlines():
                p=l.split(None,4)
                if len(p)==5 and p[0].rstrip('.').lower().endswith(d): s.setdefault(p[0].rstrip('.').lower(),set()).add((p[3],p[4]))
            return s
        wild=ask(ns,['zq7probe1','zq7probe2'])
        soa=subprocess.run(['dig','@'+ns,d,'SOA','+noall','+comments','+time=3','+tries=2'],capture_output=True,text=True).stdout
        st=soa.split('status: ')[1].split(',')[0] if 'status: ' in soa else 'NOANSWER'
        w=sorted(set(W)); old=ask(ns,w) if st=='NOERROR' and not wild else {}
        new=ask('ns1.freeforcharity.org',[k[:-len(d)-1] for k in old]) if old else {}
        miss=sorted(k for k in old if k not in new)
        print("Q SUBS",d,ns,st,'wild' if wild else '',len(old),'names; missing at FFC:',miss,flush=True)
P
python3 -u /tmp/h.py
