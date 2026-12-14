const { chromium, devices } = require('playwright');
const fs = require('fs');
const OUT = process.argv[2]; const BASE=process.argv[3]||'https://amplifiedaid.org';
(async () => {
  const b = await chromium.launch();
  const ctx = await b.newContext({ viewport:{width:1280,height:900}, userAgent:'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36' });
  const seen = new Set(); const queue=['/']; const pages={};
  const extra=['/wp-json/wp/v2/pages?per_page=100','/wp-json/','/sitemap.xml','/wp-sitemap.xml','/feed/','/policies/','/articles/','/about/','/zero-hunger-zone/','/waow/','/this-page-does-not-exist/','/privacy-policy/','/donate/','/contact/'];
  extra.forEach(e=>queue.push(e));
  while(queue.length){
    const path=queue.shift(); if(seen.has(path)) continue; seen.add(path);
    const p = await ctx.newPage(); const rec={path,console:[],failed:[],bad:[]};
    p.on('console',m=>{if(m.type()==='error')rec.console.push(m.text().slice(0,200))});
    p.on('requestfailed',r=>rec.failed.push(r.url()+' '+(r.failure()||{}).errorText));
    p.on('response',r=>{if(r.status()>=400)rec.bad.push(r.status()+' '+r.url())});
    let resp; try{ resp = await p.goto(BASE+path,{waitUntil:'networkidle',timeout:45000}); }catch(e){rec.err=String(e).slice(0,200)}
    await p.waitForTimeout(1500);for(let i=0;i<20;i++){const t=await p.title().catch(()=>'');if(!/one moment|^loader$/i.test(t))break;await p.waitForTimeout(1500);}
    try{ await p.waitForLoadState('networkidle',{timeout:15000}) }catch(e){}
    rec.status = resp && resp.status(); rec.finalUrl=p.url(); rec.title=await p.title();
    const info = await p.evaluate(()=>({
      links:[...document.querySelectorAll('a[href]')].map(a=>({href:a.href,text:(a.innerText||a.getAttribute('aria-label')||'').trim().slice(0,60),target:a.target})),
      iframes:[...document.querySelectorAll('iframe')].map(f=>f.src),
      forms:[...document.querySelectorAll('form')].map(f=>({action:f.action,method:f.method,fields:[...f.elements].map(e=>e.name||e.type)})),
      imgs:[...document.images].map(i=>({src:i.currentSrc||i.src,ok:i.complete&&i.naturalWidth>0,alt:i.alt})),
      videos:[...document.querySelectorAll('video,audio,source')].map(v=>v.src||v.currentSrc),
      scripts:[...document.scripts].map(s=>s.src).filter(Boolean),
      h1:[...document.querySelectorAll('h1,h2')].map(h=>h.innerText.trim().slice(0,80)),
      textLen:document.body.innerText.length, height:document.body.scrollHeight
    })).catch(e=>({err:String(e)}));
    Object.assign(rec,info);
    const slug = path==='/'?'home':path.replace(/^\/|\/$/g,'').replace(/[\/?=&]/g,'_');
    // scroll to trigger reveal
    await p.evaluate(async()=>{for(let y=0;y<document.body.scrollHeight;y+=400){window.scrollTo(0,y);await new Promise(r=>setTimeout(r,120))}window.scrollTo(0,0)}).catch(()=>{});
    await p.waitForTimeout(800);
    await p.screenshot({path:`${OUT}/desk-${slug}.jpg`,fullPage:true,type:'jpeg',quality:70}).catch(()=>{});
    fs.writeFileSync(`${OUT}/html-${slug}.html`, await p.content().catch(()=>''));
    pages[path]=rec;
    await new Promise(r=>setTimeout(r,4000));
    for(const l of (rec.links||[])){ try{const u=new URL(l.href); if(u.hostname.replace(/^www\./,'')==='amplifiedaid.org' && !u.pathname.startsWith('/cdn-cgi')){const pp=u.pathname+(u.search||''); if(!seen.has(pp)&&!/\.(png|jpe?g|pdf|webp|svg|gif|mp3|mp4)$/i.test(pp)) queue.push(pp)}}catch(e){} }
    await p.close();
  }
  // phone
  const ph = await b.newContext({...devices['iPhone 13']});
  for(const path of Object.keys(pages)){
    const p=await ph.newPage(); const slug = path==='/'?'home':path.replace(/^\/|\/$/g,'').replace(/[\/?=&]/g,'_');
    try{await p.goto(BASE+path,{waitUntil:'networkidle',timeout:45000})}catch(e){}
    await p.waitForTimeout(1500);for(let i=0;i<20;i++){const t=await p.title().catch(()=>'');if(!/one moment|^loader$/i.test(t))break;await p.waitForTimeout(1500);}
    await p.evaluate(async()=>{for(let y=0;y<document.body.scrollHeight;y+=400){window.scrollTo(0,y);await new Promise(r=>setTimeout(r,120))}window.scrollTo(0,0)}).catch(()=>{});
    pages[path].phoneOverflow = await p.evaluate(()=>document.documentElement.scrollWidth>window.innerWidth+2).catch(()=>null);
    await p.screenshot({path:`${OUT}/phone-${slug}.jpg`,fullPage:true,type:'jpeg',quality:70}).catch(()=>{});
    const t=await p.$('.menu-toggle');
    if(t){ await t.click().catch(()=>{}); await p.waitForTimeout(600);
      pages[path].phoneMenu = await p.evaluate(()=>{const m=document.getElementById('mobile-menu');return m?{hidden:m.hidden,items:[...m.querySelectorAll('a')].filter(a=>a.offsetParent).map(a=>a.innerText.trim())}:null}).catch(()=>null);
      await p.screenshot({path:`${OUT}/phone-${slug}-menu.jpg`,type:'jpeg',quality:70}).catch(()=>{});
    } else pages[path].phoneMenu='no toggle';
    await p.close(); await new Promise(r=>setTimeout(r,3000));
  }
  fs.writeFileSync(`${OUT}/raw-crawl.json`,JSON.stringify(pages,null,1));
  await b.close();
})();
