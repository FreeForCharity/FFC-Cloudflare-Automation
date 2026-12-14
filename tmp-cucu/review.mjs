import { createRequire } from 'node:module'; const require=createRequire(import.meta.url);
const { chromium, devices } = require('playwright'); import fs from 'node:fs';
const U='https://cucu-il.org', OUT='tmp-cucu/out'; fs.mkdirSync(OUT+'/shots',{recursive:true});
const UA='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36';
const b=await chromium.launch();
const ctxD=await b.newContext({viewport:{width:1366,height:900},userAgent:UA});
const ctxM=await b.newContext({...devices['iPhone 13']});
async function pass(ctx){const p=await ctx.newPage(); await p.goto(U+'/'); for(let i=0;i<20&&/One moment|Please wait/.test(await p.title());i++) await p.waitForTimeout(1000); await p.close();}
await pass(ctxD); await pass(ctxM);
const norm=u=>{try{const x=new URL(u,U); x.hash=''; return x.href;}catch{return null}};
const inv=JSON.parse(fs.readFileSync('tmp-cucu/inv.json'));
const seeds=new Set([U+'/']);
for (const sm of inv['/sitemap.xml'][1]) { const t=await (await ctxD.request.get(sm)).text(); [...t.matchAll(/<loc>([^<]+)/g)].forEach(m=>seeds.add(norm(m[1]))); }
const sitemapUrls=[...seeds];
for (const k of ['pages','posts','categories','users']) inv[k].forEach(o=>seeds.add(norm(o.link)));
const queue=[...seeds], seen=new Set(queue), results=[], allLinks=new Map();
const isPage=u=>u.startsWith(U)&&!/\.(jpe?g|png|gif|webp|pdf|docx?|xlsx?|zip|mp4|svg)$/i.test(new URL(u).pathname)&&!/wp-(admin|login|json|content)|\/feed\/?$|\?/.test(u);
async function visit(ctx,url,tag){ for(let a=0;a<4;a++){ const r=await visit1(ctx,url,tag); if(!/One moment|Please wait/.test(r.title)) return r; console.log('challenge stuck, retry',a,url,tag); await new Promise(z=>setTimeout(z,60000)); } return visit1(ctx,url,tag); }
async function visit1(ctx,url,tag){
  const p=await ctx.newPage(); const errs=[],fails=[],hosts=new Set();
  p.on('console',m=>{if(m.type()==='error')errs.push(m.text().slice(0,200))}); p.on('pageerror',e=>errs.push('PAGEERROR '+e.message.slice(0,200)));
  p.on('requestfailed',r=>fails.push('FAILED '+r.url().slice(0,150)+' '+r.failure()?.errorText));
  p.on('response',r=>{try{hosts.add(new URL(r.url()).host)}catch{} if(r.status()>=400) fails.push(r.status()+' '+r.url().slice(0,150));});
  let status=0; try{const r=await p.goto(url,{waitUntil:'networkidle',timeout:45000}); status=r?.status();}catch(e){errs.push('GOTO '+e.message.slice(0,100));}
  let waited=0; for(;waited<40&&/One moment|Please wait/.test(await p.title().catch(()=>'One moment'));waited++) await p.waitForTimeout(1000); if(waited){await p.waitForLoadState('networkidle').catch(()=>{}); errs.length=0; fails.length=0;}
  const challengeWait=waited; await p.waitForTimeout(1500); await p.waitForLoadState('load').catch(()=>{});
  await p.evaluate(async()=>{for(let y=0;y<document.body.scrollHeight;y+=600){window.scrollTo(0,y);await new Promise(r=>setTimeout(r,120));}window.scrollTo(0,0);}).catch(e=>errs.push('SCROLL '+e.message.slice(0,60)));
  await p.waitForTimeout(800);
  const info=await p.evaluate(()=>({
    title:document.title, finalUrl:location.href, h1:[...document.querySelectorAll('h1')].map(h=>h.innerText.trim()).slice(0,3),
    textLen:document.body.innerText.length, text:document.body.innerText.slice(0,1500),
    links:[...document.querySelectorAll('a[href]')].map(a=>({href:a.href,text:(a.innerText||a.getAttribute('aria-label')||a.querySelector('img')?.alt||'').trim().slice(0,60),inFooter:!!a.closest('footer,#main-footer,.et-l--footer'),inNav:!!a.closest('nav,#top-menu,.et-menu,header')})),
    forms:[...document.querySelectorAll('form')].map(f=>({id:f.id,cls:f.className.slice(0,80),action:f.getAttribute('action'),method:f.method,fields:[...f.querySelectorAll('input,textarea,select')].filter(i=>i.type!=='hidden').map(i=>i.name||i.type),visible:f.offsetParent!==null})),
    iframes:[...document.querySelectorAll('iframe')].map(i=>i.src),
    scripts:[...document.querySelectorAll('script[src]')].map(s=>s.src),
    inline:[...document.querySelectorAll('script:not([src])')].map(s=>s.textContent).join('\n').match(/(gtag\([^)]*\)|GTM-[A-Z0-9]+|G-[A-Z0-9]{6,}|UA-\d+-\d+|fbq|beehive)/g),
    brokenImgs:[...document.images].filter(i=>i.complete&&i.naturalWidth===0&&i.src).map(i=>i.src),
    imgs:document.images.length, bgImgs:[...document.querySelectorAll('[style*=background]')].length,
    overflow:document.documentElement.scrollWidth>window.innerWidth+2?document.documentElement.scrollWidth:0,
    widgets:{slider:document.querySelectorAll('.et_pb_slider,.swiper,.slick-slider').length,gallery:document.querySelectorAll('.et_pb_gallery,.gallery,.wp-block-gallery').length,toggle:document.querySelectorAll('.et_pb_toggle,.et_pb_accordion').length,tabs:document.querySelectorAll('.et_pb_tabs').length,video:document.querySelectorAll('video,.et_pb_video').length,search:document.querySelectorAll('input[type=search],.et_pb_search,#et_search_icon,.et-search-form').length,comments:document.querySelectorAll('#comments,#respond,.comment-respond').length,calendar:document.querySelectorAll('[class*=calendar],iframe[src*=calendar]').length,forminator:document.querySelectorAll('.forminator-ui,.forminator-custom-form').length, cookie:[...document.querySelectorAll('[id*=cookie],[class*=cookie],[id*=gdpr],[class*=consent]')].map(e=>e.id||e.className).slice(0,5)},
    menuBar:!!document.querySelector('.mobile_menu_bar,.et_mobile_nav_menu,button[aria-label*=enu],.menu-toggle,.et_pb_menu__icon'),
  }));
  const slug=(new URL(url).pathname.replace(/\//g,'_')||'_')+'-'+tag;
  await p.screenshot({path:`${OUT}/shots/${slug}.png`,fullPage:true}).catch(()=>{});
  let menu=null;
  if(tag==='m'){ const sel=['.mobile_menu_bar','.et_pb_menu__icon','.menu-toggle','button[aria-label*=enu]']; for(const s of sel){const h=await p.$(s); if(h&&await h.isVisible()){await h.click().catch(()=>{}); await p.waitForTimeout(900); menu=await p.evaluate(()=>[...document.querySelectorAll('.et_mobile_menu a, .mobile_nav.opened a, nav a')].filter(a=>a.offsetParent!==null).map(a=>a.innerText.trim()+' -> '+a.href)); await p.screenshot({path:`${OUT}/shots/${slug}-menu.png`}); break;}} }
  await p.close();
  await new Promise(r=>setTimeout(r,3000));
  return {url,tag,status,challengeWait,...info,menu,errs:[...new Set(errs)],fails:[...new Set(fails)],hosts:[...hosts]};
}
while(queue.length){const url=queue.shift();
  for(const [ctx,tag] of [[ctxD,'d'],[ctxM,'m']]){ const r=await visit(ctx,url,tag); results.push(r); console.log(tag,r.status,url,r.title,'links',r.links.length,'errs',r.errs.length,'fails',r.fails.length);
    for(const l of r.links){const n=norm(l.href); if(!n) continue; if(!allLinks.has(n)) allLinks.set(n,{text:l.text,from:new Set()}); allLinks.get(n).from.add(new URL(url).pathname); if(isPage(n)&&!seen.has(n)&&n.startsWith(U)){seen.add(n);queue.push(n);} } }
}
// check every link
const linkRes=[];
for(const [u,v] of allLinks){ let s='',fin='';
  if(/^(mailto|tel|javascript):/.test(u)){s='scheme';}
  else { try{const r=await ctxD.request.get(u,{timeout:25000,maxRedirects:10,headers:{'User-Agent':UA}}); s=r.status(); fin=r.url(); const t=s===200&&r.headers()['content-type']?.includes('html')?(await r.text()).match(/<title[^>]*>([^<]*)/i)?.[1]:''; fin+= t?' | '+t.trim().slice(0,70):'';}catch(e){s='ERR '+e.message.slice(0,60);} }
  linkRes.push({url:u,status:s,final:fin,text:v.text,from:[...v.from]}); }
fs.writeFileSync(OUT+'/report.json',JSON.stringify({sitemapUrls,results,linkRes},null,1));
await b.close();
