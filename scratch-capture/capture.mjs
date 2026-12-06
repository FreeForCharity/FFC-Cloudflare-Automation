// rev 2
// TEMP: capture the old WordPress site still on HostPapa (216.222.200.253) by
// mapping the domain to that IP inside Chromium, plus the new Pages site, for a parity review.
import { chromium } from 'playwright';
import { mkdirSync, writeFileSync } from 'node:fs';
const OLD_IP = '216.222.200.253';
const HOST = 'savewatersaveplanet.org';
async function crawl(label, args) {
  const out = `out/${label}`;
  mkdirSync(`${out}/assets`, { recursive: true });
  const browser = await chromium.launch({ args });
  const ctx = await browser.newContext({ ignoreHTTPSErrors: true, viewport: { width: 1366, height: 900 } });
  const seen = new Set(); const queue = [`https://${HOST}/`]; const report = [];
  const assets = new Map();
  while (queue.length && seen.size < 40) {
    const url = queue.shift(); const key = url.replace(/#.*$/, '').replace(/\/$/, '');
    if (seen.has(key)) continue; seen.add(key);
    const page = await ctx.newPage();
    page.on('response', async (r) => {
      const u = r.url(); const t = r.request().resourceType();
      if (['image', 'media', 'font', 'stylesheet'].includes(t) && !assets.has(u)) {
        try { const b = await r.body(); assets.set(u, { t, status: r.status(), size: b.length });
          if (u.includes(HOST) && t !== 'font') { const name = u.split('?')[0].split('/').slice(3).join('__'); writeFileSync(`${out}/assets/${name}`.slice(0, 240), b); }
        } catch { assets.set(u, { t, status: r.status(), size: -1 }); }
      }
    });
    let status = 0;
    try { const resp = await page.goto(url, { waitUntil: 'networkidle', timeout: 60000 }); status = resp?.status() ?? 0; } catch (e) { status = -1; }
    await page.evaluate(async () => { for (let y = 0; y < document.body.scrollHeight; y += 600) { window.scrollTo(0, y); await new Promise(r => setTimeout(r, 150)); } });
    await page.waitForTimeout(1500);
    const slug = (new URL(url).pathname.replace(/\//g, '_') || '_') ;
    await page.screenshot({ path: `${out}/shot${slug}.png`, fullPage: true }).catch(() => {});
    const info = await page.evaluate(() => ({
      title: document.title,
      text: document.body.innerText,
      links: [...document.querySelectorAll('a[href]')].map(a => ({ text: a.innerText.trim().slice(0, 80), href: a.href })),
      imgs: [...document.querySelectorAll('img')].map(i => ({ src: i.currentSrc || i.src, alt: i.alt })),
      bgimgs: [...document.querySelectorAll('*')].map(e => getComputedStyle(e).backgroundImage).filter(b => b && b !== 'none'),
      iframes: [...document.querySelectorAll('iframe')].map(f => f.src),
      videos: [...document.querySelectorAll('video, video source')].map(v => v.currentSrc || v.src),
      forms: [...document.querySelectorAll('form')].map(f => ({ action: f.action, fields: [...f.querySelectorAll('input,textarea,select')].map(i => i.name || i.type) })),
      generator: document.querySelector('meta[name=generator]')?.content || '',
    }));
    writeFileSync(`${out}/page${slug}.html`, await page.content());
    report.push({ url, status, ...info });
    for (const l of info.links) { try { const u = new URL(l.href); if (u.hostname.replace(/^www\./, '') === HOST && !/\.(jpg|jpeg|png|gif|webp|pdf|xml)$/i.test(u.pathname) && !u.pathname.startsWith('/wp-') && !u.search) queue.push(`https://${HOST}${u.pathname}`); } catch {} }
    await page.close();
  }
  for (const extra of ['/sitemap.xml', '/wp-sitemap.xml', '/wp-json/wp/v2/pages?per_page=100', '/wp-json/wp/v2/posts?per_page=100', '/wp-json/wp/v2/media?per_page=100']) {
    try { const r = await ctx.request.get(`https://${HOST}${extra}`); writeFileSync(`${out}/extra${extra.replace(/[^a-z0-9]+/gi, '_')}.txt`, `${r.status()}\n${(await r.text()).slice(0, 400000)}`); } catch (e) { writeFileSync(`${out}/extra${extra.replace(/[^a-z0-9]+/gi, '_')}.txt`, `ERR ${e}`); }
  }
  writeFileSync(`${out}/report.json`, JSON.stringify({ pages: report, assets: [...assets].map(([u, v]) => ({ u, ...v })) }, null, 1));
  await browser.close();
}
await crawl('old-wordpress', [`--host-resolver-rules=MAP ${HOST} ${OLD_IP}, MAP www.${HOST} ${OLD_IP}`]);
await crawl('new-pages', []);
