#!/usr/bin/env node
// TEMP (not for merge): review a WordPress site straight from its origin server when the
// public address is broken (greenrecon.org shows Cloudflare error 1000). Chromium maps the
// domain to the origin IP, so every page, asset and same-host link is served by the old host.
// Usage: node scripts/tmp-origin-review.mjs --domain greenrecon.org --ip 192.64.86.202 --out dir
import { mkdir, writeFile } from 'node:fs/promises';
import { chromium, devices } from 'playwright';

const arg = (n, d) => { const i = process.argv.indexOf(`--${n}`); return i > -1 ? process.argv[i + 1] : d; };
const domain = arg('domain');
const ip = arg('ip');
const out = arg('out', 'origin-review');
const hosts = [domain, `www.${domain}`];
const rules = hosts.map((h) => `MAP ${h} ${ip}`).join(', ');
const base = `https://${domain}`;
await mkdir(`${out}/desktop`, { recursive: true });
await mkdir(`${out}/phone`, { recursive: true });

const browser = await chromium.launch({ args: [`--host-resolver-rules=${rules}`, '--ignore-certificate-errors'] });
const ctxD = await browser.newContext({ viewport: { width: 1366, height: 900 }, ignoreHTTPSErrors: true });
const ctxP = await browser.newContext({ ...devices['iPhone 13'], ignoreHTTPSErrors: true });

// URL list: sitemap(s) + WP REST pages/posts + links found on crawled pages.
const req = ctxD.request;
async function text(u) { try { const r = await req.get(u, { timeout: 30000 }); return { status: r.status(), body: await r.text(), url: r.url() }; } catch (e) { return { status: 'ERR ' + e.message.split('\n')[0], body: '' }; } }
const urls = new Set(['/']);
const sitemapLog = [];
for (const sm of ['/wp-sitemap.xml', '/sitemap.xml', '/sitemap_index.xml', '/page-sitemap.xml', '/post-sitemap.xml']) {
  const r = await text(base + sm); sitemapLog.push(`${sm} ${r.status}`);
  const locs = [...r.body.matchAll(/<loc>([^<]+)<\/loc>/g)].map((m) => m[1]);
  for (const l of locs) {
    if (/sitemap.*\.xml/.test(l)) { const s = await text(l.replace(/^https?:\/\/[^/]+/, base)); sitemapLog.push(`  ${l} ${s.status}`); for (const m of s.body.matchAll(/<loc>([^<]+)<\/loc>/g)) urls.add(new URL(m[1]).pathname); }
    else urls.add(new URL(l).pathname);
  }
}
const rest = {};
for (const t of ['pages', 'posts']) {
  const r = await text(`${base}/wp-json/wp/v2/${t}?per_page=100&_fields=link,title,status,modified`);
  rest[t] = r.status;
  try { for (const p of JSON.parse(r.body)) { urls.add(new URL(p.link).pathname); } rest[t + '_list'] = JSON.parse(r.body).map((p) => `${new URL(p.link).pathname} | ${p.title?.rendered} | ${p.modified}`); } catch {}
}
const robots = await text(base + '/robots.txt');
const home = await text(base + '/');
const meta = { sitemapLog, rest, robots: `${robots.status}\n${robots.body.slice(0, 600)}`, homeStatus: home.status, generator: (home.body.match(/<meta name="generator" content="([^"]+)"/g) || []), themes: [...new Set([...home.body.matchAll(/wp-content\/themes\/([^/"']+)/g)].map((m) => m[1]))], plugins: [...new Set([...home.body.matchAll(/wp-content\/plugins\/([^/"']+)/g)].map((m) => m[1]))] };

const pages = [];
const seen = new Set();
const queue = [...urls];
const linkStatus = {};
while (queue.length && pages.length < 60) {
  const p = queue.shift(); if (seen.has(p)) continue; seen.add(p);
  if (/\.(jpg|jpeg|png|gif|pdf|webp|svg|zip|docx?|xml)$/i.test(p) || p.startsWith('/wp-')) continue;
  const rec = { path: p, console: [], failed: [], outside: new Set() };
  const page = await ctxD.newPage();
  page.on('console', (m) => { if (m.type() === 'error') rec.console.push(m.text().slice(0, 200)); });
  page.on('pageerror', (e) => rec.console.push('pageerror: ' + e.message.slice(0, 200)));
  page.on('requestfailed', (r) => rec.failed.push(`${r.failure()?.errorText} ${r.url().slice(0, 160)}`));
  page.on('response', (r) => { if (r.status() >= 400) rec.failed.push(`${r.status()} ${r.url().slice(0, 160)}`); });
  page.on('request', (r) => { try { const h = new URL(r.url()).hostname; if (!hosts.includes(h)) rec.outside.add(h); } catch {} });
  let resp;
  try { resp = await page.goto(base + p, { waitUntil: 'networkidle', timeout: 45000 }); } catch (e) { rec.error = e.message.split('\n')[0]; }
  rec.status = resp?.status(); rec.finalUrl = page.url();
  try {
    await page.evaluate(async () => { for (let y = 0; y < document.body.scrollHeight; y += 600) { window.scrollTo(0, y); await new Promise((r) => setTimeout(r, 150)); } window.scrollTo(0, 0); });
    const info = await page.evaluate(() => {
      const abs = (a) => a.href;
      return {
        title: document.title,
        h1: [...document.querySelectorAll('h1')].map((h) => h.innerText.trim()).slice(0, 3),
        words: document.body.innerText.split(/\s+/).length,
        text: document.body.innerText.slice(0, 1500),
        nav: [...document.querySelectorAll('nav a, .menu a, header a')].map((a) => `${a.innerText.trim()} -> ${a.getAttribute('href')}`).slice(0, 40),
        links: [...document.querySelectorAll('a[href]')].map(abs),
        forms: [...document.querySelectorAll('form')].map((f) => ({ action: f.getAttribute('action'), method: f.method, id: f.id, cls: f.className.slice(0, 80), fields: [...f.querySelectorAll('input,textarea,select')].map((i) => i.name || i.type).slice(0, 15) })),
        iframes: [...document.querySelectorAll('iframe')].map((i) => i.src).slice(0, 20),
        brokenImgs: [...document.images].filter((i) => i.complete && i.naturalWidth === 0 && i.src).map((i) => i.src).slice(0, 20),
        imgs: document.images.length,
        scripts: [...document.scripts].map((s) => s.src).filter(Boolean).map((s) => s.replace(/\?.*/, '')).slice(0, 60),
        inlineTrackers: [...document.scripts].map((s) => s.textContent).join(' ').match(/GTM-[A-Z0-9]+|G-[A-Z0-9]{6,}|UA-\d+-\d+|fbq\(|clarity|hotjar/g),
        canonical: document.querySelector('link[rel=canonical]')?.href,
        desc: document.querySelector('meta[name=description]')?.content,
        overflowX: document.documentElement.scrollWidth > window.innerWidth,
        donate: [...document.querySelectorAll('a')].filter((a) => /donat|give|paypal|zeffy|stripe/i.test(a.innerText + a.href)).map((a) => `${a.innerText.trim()} -> ${a.href}`).slice(0, 10),
        mailtel: [...document.querySelectorAll('a[href^=mailto], a[href^=tel]')].map((a) => a.getAttribute('href')).slice(0, 10),
        cfEmail: document.querySelectorAll('.__cf_email__, a[href*="cdn-cgi/l/email-protection"]').length,
      };
    });
    Object.assign(rec, info);
    for (const l of info.links) { try { const u = new URL(l); if (hosts.includes(u.hostname) && !seen.has(u.pathname) && !u.pathname.startsWith('/wp-')) queue.push(u.pathname); } catch {} }
    const slug = (p.replace(/\W+/g, '_').replace(/^_|_$/g, '') || 'home').slice(0, 80);
    await page.screenshot({ path: `${out}/desktop/${slug}.jpg`, fullPage: true, type: 'jpeg', quality: 60 });
    const ph = await ctxP.newPage();
    try {
      await ph.goto(base + p, { waitUntil: 'networkidle', timeout: 45000 });
      await ph.screenshot({ path: `${out}/phone/${slug}.jpg`, fullPage: true, type: 'jpeg', quality: 55 });
      if (p === '/') {
        rec.phoneOverflowX = await ph.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
        const toggle = ph.locator('button[aria-controls], .menu-toggle, .mobile_menu_bar, .hamburger, [class*=toggle]').first();
        if (await toggle.count()) { await toggle.click({ timeout: 5000 }).catch(() => {}); await ph.waitForTimeout(800); await ph.screenshot({ path: `${out}/phone/home-menu-open.jpg`, type: 'jpeg', quality: 60 }); rec.phoneMenu = 'clicked ' + (await toggle.evaluate((e) => e.outerHTML.slice(0, 120))); } else rec.phoneMenu = 'no toggle found';
      }
    } catch (e) { rec.phoneError = e.message.split('\n')[0]; }
    await ph.close();
  } catch (e) { rec.evalError = e.message.split('\n')[0]; }
  rec.outside = [...rec.outside];
  await page.close();
  pages.push(rec);
}
// Status of every distinct link (internal via origin, external as-is).
const allLinks = new Set(pages.flatMap((p) => p.links || []));
for (const l of allLinks) {
  if (!/^https?:/.test(l)) continue;
  const u = l.split('#')[0]; if (linkStatus[u] !== undefined) continue;
  try { const r = await req.get(u, { timeout: 20000, maxRedirects: 5 }); linkStatus[u] = r.status(); } catch (e) { linkStatus[u] = 'ERR ' + e.message.split('\n')[0].slice(0, 80); }
}
const missing = await text(base + '/this-page-does-not-exist-ffc-check/');
meta.notFound = missing.status;
for (const p of pages) delete p.links;
await writeFile(`${out}/report.json`, JSON.stringify({ domain, ip, meta, pages, linkStatus }, null, 1));
await browser.close();
console.log(`pages=${pages.length} links=${Object.keys(linkStatus).length}`);
