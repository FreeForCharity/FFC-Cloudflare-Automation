import { chromium } from 'playwright';
import fs from 'node:fs';
const J = JSON.parse(fs.readFileSync('jobs.json', 'utf8'));
fs.mkdirSync('raw', { recursive: true }); fs.mkdirSync('out', { recursive: true });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const b = await chromium.launch();
const probe = () => {
  const v = (e) => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e); return r.width > 1 && r.height > 1 && s.visibility !== 'hidden' && s.display !== 'none' && +s.opacity > 0; };
  const f = (q) => [...document.querySelectorAll(q)].filter(v).slice(0, 4).map((e) => { const s = getComputedStyle(e); return [e.tagName, s.fontFamily.slice(0, 40), s.fontSize, s.fontWeight, s.color, e.innerText.slice(0, 30)].join('|'); });
  const strip = document.querySelector('#ffc-standard-footer'); const st = strip ? strip.innerText : ''; 
  let text = document.body.innerText; if (st) text = text.replace(st, '');
  return { title: document.title, w: document.documentElement.scrollWidth, h: document.documentElement.scrollHeight, text,
    links: [...document.querySelectorAll('a[href]')].filter(v).filter((a) => !strip || !strip.contains(a)).map((a) => (a.innerText.trim().slice(0, 40) || a.title || a.getAttribute('aria-label') || '') + ' -> ' + a.href),
    imgs: [...document.images].map((i) => [(i.currentSrc || i.src).slice(0, 160), i.naturalWidth, Math.round(i.getBoundingClientRect().width), v(i)]),
    bgs: [...document.querySelectorAll('*')].map((e) => getComputedStyle(e).backgroundImage).filter((x) => x.includes('url(') && !x.includes('data:')).slice(0, 20),
    frames: [...document.querySelectorAll('iframe,video,audio')].map((e) => e.tagName + ' ' + (e.src || '').slice(0, 120)),
    forms: [...document.forms].map((e) => (v(e) ? 'shown ' : 'hidden ') + e.className + ' ' + e.elements.length),
    fonts: f('h1,h2,h3').concat(f('p'), f('nav a'), f('footer p')), strip: st };
};
const all = [];
for (const s of J) {
  const ctx = {};
  for (const side of ['live', 'copy']) ctx[side] = await b.newContext({ viewport: { width: 1440, height: 900 } });
  for (const p0 of s.pages) {
    const [lp, cp] = Array.isArray(p0) ? p0 : [p0, p0];
    const name = s.key + '_' + (lp.replace(/^\/|\/$/g, '').replace(/[^a-z0-9]+/gi, '-') || 'home');
    const o = { name, lp, cp };
    for (const side of ['live', 'copy']) {
      if (s.only && s.only !== side) continue;
      const p = await ctx[side].newPage(); const bad = [];
      p.on('response', (r) => { if (r.status() >= 400) bad.push(r.status() + ' ' + r.url().slice(0, 140)); });
      p.on('pageerror', (e) => bad.push('JS ' + String(e).slice(0, 140)));
      try {
        const r = await p.goto(s[side] + (side === 'live' ? lp : cp), { waitUntil: 'load', timeout: 60000 });
        o[side] = { status: r.status(), url: p.url() };
        await p.getByRole('button', { name: /^decline$/i }).first().click({ timeout: 800 }).catch(() => {});
        for (const w of s.widths || [1440, 390]) {
          await p.setViewportSize({ width: w, height: 900 }); await sleep(500);
          const H = await p.evaluate(() => document.documentElement.scrollHeight);
          for (let y = 0; y < H; y += 600) { await p.evaluate((y) => scrollTo(0, y), y); await sleep(130); }
          await sleep(1200); await p.evaluate(() => scrollTo(0, 0)); await sleep(500);
          const d = await p.evaluate(probe); o[side][w] = d;
          await p.screenshot({ path: `raw/${name}__${w}_${side}.jpg`, type: 'jpeg', quality: 70, fullPage: true });
        }
      } catch (e) { o[side] = { ...(o[side] || {}), err: String(e).slice(0, 200) }; }
      if (o[side]) o[side].bad = bad.slice(0, 12); await p.close();
      if (side === 'live') await sleep(4000);
    }
    all.push(o); console.log(name, o.live?.status, o.copy?.status, o.live?.err || '', o.copy?.err || '');
    if (o.live && (o.live.err || o.live.status >= 500 || o.live.status === 429)) { s.fail = (s.fail || 0) + 1; if (s.fail >= 3) { console.log('STOP: live failing'); break; } await sleep(20000); }
  }
}
fs.writeFileSync(`out/data-${J[0].key}.json`, JSON.stringify(all)); await b.close();
