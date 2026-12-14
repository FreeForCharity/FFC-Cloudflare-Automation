const fs=require('fs');const d=JSON.parse(fs.readFileSync(process.argv[2]));
const urls=new Map();
for(const [pg,v] of Object.entries(d)){for(const l of (v.links||[])){if(/^https?:/.test(l.href)&&!/amplifiedaid\.org/.test(l.href)){if(!urls.has(l.href))urls.set(l.href,[]);urls.get(l.href).push(pg)}}
 for(const f of (v.iframes||[])) if(/^https?:/.test(f)){if(!urls.has(f))urls.set(f,[]);urls.get(f).push(pg+' (iframe)')}}
(async()=>{const out=[];for(const [u,pgs] of urls){let st,fin;try{const r=await fetch(u,{redirect:'follow',headers:{'user-agent':'Mozilla/5.0 (X11; Linux x86_64) Chrome/131.0 Safari/537.36'},signal:AbortSignal.timeout(20000)});st=r.status;fin=r.url}catch(e){st='ERR '+e.message}out.push({url:u,status:st,final:fin,pages:[...new Set(pgs)]})}
fs.writeFileSync(process.argv[3],JSON.stringify(out,null,1))})();
