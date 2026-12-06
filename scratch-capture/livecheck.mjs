import { chromium } from 'playwright';
import fs from 'fs';
const D = 'savewatersaveplanet.org';
const routes = ['/', '/about', '/contact', '/how-to-make-your-own', '/watering-your-tree', '/privacy-policy', '/terms-of-service', '/225-2', '/sample-page', '/not-a-real-page-xyz'];
const out = 'scratch-capture/live'; fs.mkdirSync(out, { recursive: true });
const report = { when: new Date().toISOString(), pages: [], redirects: [], links: [] };
// redirects / hosts
for (const u of [`http://${D}/`, `https://www.${D}/`, `http://www.${D}/`, `https://${D}/`]) {
  try { const r = await fetch(u, { redirect: 'follow' }); report.redirects.push({ from: u, to: r.url, status: r.status, server: r.headers.get('server') }); }
  catch (e) { report.redirects.push({ from: u, error: String(e) }); }
}
const b = await chromium.launch();
const ctx = await b.newContext({ viewport: { width: 1366, height: 900 } });
const links = new Set();
for (const r of routes) {
  const p = await ctx.newPage(); const bad = []; const errs = [];
  p.on('response', (res) => { if (res.status() >= 400) bad.push(`${res.status()} ${res.url()}`); });
  p.on('requestfailed', (q) => { const u = q.url(); if (!/youtube|google|doubleclick|ytimg/.test(u)) bad.push(`FAILED ${u} ${q.failure()?.errorText}`); });
  p.on('pageerror', (e) => errs.push(String(e)));
  const resp = await p.goto(`https://${D}${r}`, { waitUntil: 'networkidle', timeout: 60000 }).catch((e) => null);
  await p.evaluate(async () => { for (let y = 0; y < document.body.scrollHeight; y += 500) { window.scrollTo(0, y); await new Promise((s) => setTimeout(s, 100)); } });
  await p.waitForTimeout(1500);
  const info = await p.evaluate(() => ({
    title: document.title, h1: [...document.querySelectorAll('h1')].map((h) => h.textContent.trim()),
    brokenImgs: [...document.images].filter((i) => !i.complete || i.naturalWidth === 0).map((i) => i.src),
    imgs: document.images.length,
    iframes: [...document.querySelectorAll('iframe')].map((f) => f.src),
    footer: document.querySelector('footer')?.innerText.slice(-200),
    links: [...document.querySelectorAll('a[href]')].map((a) => a.href),
    finalUrl: location.href,
  }));
  info.links.forEach((l) => links.add(l));
  await p.screenshot({ path: `${out}/${r === '/' ? 'home' : r.slice(1)}.png`, fullPage: true });
  report.pages.push({ route: r, status: resp?.status(), ...info, links: undefined, badResponses: bad.filter((x) => !x.includes('not-a-real')), jsErrors: errs });
  await p.close();
}
await b.close();
for (const l of links) {
  if (!/^https?:/.test(l)) { report.links.push({ url: l, note: 'non-http' }); continue; }
  try { let r = await fetch(l, { method: 'GET', redirect: 'follow', headers: { 'user-agent': 'Mozilla/5.0 (X11; Linux x86_64) Chrome/130 Safari/537.36' } }); report.links.push({ url: l, status: r.status, final: r.url }); }
  catch (e) { report.links.push({ url: l, error: String(e) }); }
}
fs.writeFileSync(`${out}/report.json`, JSON.stringify(report, null, 2));
console.log(JSON.stringify(report, null, 2));
