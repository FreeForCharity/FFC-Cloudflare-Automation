// Temporary: reads each page on the live site and its copy, one at a time, and saves what a visitor sees.
import { chromium } from 'playwright';
import fs from 'node:fs';
const cfg = JSON.parse(fs.readFileSync(process.argv[2]));
const out = process.argv[3]; fs.mkdirSync(out, { recursive: true });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const b = await chromium.launch();
const probe = () => {
  const vis = (e) => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e); return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const y = (e) => Math.round(e.getBoundingClientRect().top + scrollY);
  const f = (e) => { const s = getComputedStyle(e); return [s.fontFamily.split(',')[0].replace(/"/g, ''), s.fontSize, s.fontWeight, s.color].join('|'); };
  const own = (e) => [...e.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim());
  const text = [...document.querySelectorAll('body *')].filter((e) => !/^(SCRIPT|STYLE|NOSCRIPT)$/.test(e.tagName) && own(e) && vis(e)).map((e) => ({ t: e.innerText.trim().replace(/\s+/g, ' ').slice(0, 300), tag: e.tagName, y: y(e), x: Math.round(e.getBoundingClientRect().left), w: Math.round(e.getBoundingClientRect().width), f: f(e), foot: !!e.closest('.ffc-footer, #ffc-footer, [class*=ffc-], [role=dialog]') }));
  return { url: location.href, title: document.title, h: document.documentElement.scrollHeight, sw: document.documentElement.scrollWidth, iw: innerWidth, text,
    imgs: [...document.images].map((i) => ({ src: i.currentSrc || i.src, ok: i.complete && i.naturalWidth > 0, w: Math.round(i.getBoundingClientRect().width), h: Math.round(i.getBoundingClientRect().height), y: y(i), alt: i.alt })),
    bgs: [...document.querySelectorAll('body *')].map((e) => getComputedStyle(e).backgroundImage).filter((s) => /url\(/.test(s) && !/url\("data/.test(s)),
    links: [...document.querySelectorAll('a[href]')].map((a) => ({ h: a.getAttribute('href'), abs: a.href, t: (a.innerText || a.getAttribute('aria-label') || '').trim().replace(/\s+/g, ' ').slice(0, 80), v: vis(a) })),
    frames: [...document.querySelectorAll('iframe,video,audio,embed,object')].map((e) => ({ tag: e.tagName, src: e.src || e.data || e.getAttribute('data-src') || [...e.querySelectorAll('source')].map((s) => s.src).join(), w: Math.round(e.getBoundingClientRect().width), h: Math.round(e.getBoundingClientRect().height), y: y(e) })),
    forms: [...document.forms].map((f) => ({ a: f.action, m: f.method, v: vis(f), fields: [...f.elements].map((e) => `${e.tagName}:${e.type}:${e.name}:${e.placeholder || ''}:${e.required}`) })),
    scripts: [...document.scripts].map((s) => s.src || 'inline:' + s.textContent.trim().slice(0, 160)),
    foot: [...document.querySelectorAll('#ffc-standard-footer a')].map((a) => [a.innerText, a.getClientRects().length, a.href]),
    meta: [...document.querySelectorAll('meta[name],meta[property],link[rel=canonical]')].map((m) => (m.name || m.getAttribute('property') || 'canonical') + '=' + (m.content || m.href)) };
};
for (const side of (process.env.SIDES || 'copy,live').split(',')) {
  for (const path of side === 'copy' ? [...cfg.pages, ...(cfg.copyOnly || [])] : cfg.pages) {
    const base = side === 'live' ? cfg.live : cfg.copy;
    const slug = path.replace(/^\/|\/$/g, '').replace(/[^a-z0-9]+/gi, '-') || 'home';
    for (const w of [1440, 390]) {
      const c = await b.newContext({ viewport: { width: w, height: 900 }, isMobile: w === 390, hasTouch: w === 390, userAgent: w === 390 ? 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36' : 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36' });
      if (side === 'copy') await c.addCookies([{ name: 'cookie-consent', value: '%7B%7D', url: cfg.copy }]);
      const p = await c.newPage(); const bad = [], errs = [], hosts = {};
      p.on('response', (r) => { if (r.status() >= 400) bad.push(r.status() + ' ' + r.url()); });
      p.on('request', (r) => { const h = new URL(r.url()).hostname; hosts[h] = (hosts[h] || 0) + 1; });
      p.on('pageerror', (e) => errs.push(String(e).slice(0, 200)));
      const o = { side, path, w };
      try {
        const u = base + (side === 'copy' ? path.replace(/^\//, '') + (path.endsWith('/') ? 'index.html' : '') : path);
        const r = await p.goto(u, { waitUntil: 'domcontentloaded', timeout: 60000 });
        o.status = r.status(); o.lastmod = r.headers()['last-modified'];
        await p.waitForLoadState('load', { timeout: 30000 }).catch(() => (o.slow = true));
        for (let i = 0; i < 40; i++) { const end = await p.evaluate(() => { scrollBy(0, 700); return innerHeight + scrollY >= document.documentElement.scrollHeight - 5; }); await sleep(150); if (end) break; }
        await sleep(1500); await p.evaluate(() => scrollTo(0, 0)); await sleep(700);
        for (const ww of w === 1440 ? [1440, 820] : [390]) {
          if (ww !== w) { await p.setViewportSize({ width: ww, height: 900 }); await sleep(1200); }
          o['d' + ww] = await p.evaluate(probe);
          await p.screenshot({ path: `${out}/${slug}-${ww}-${side}.jpg`, type: 'jpeg', quality: 55, fullPage: true });
        }
        if (w === 390) {
          const t = await p.$('.mobile_menu_bar, .et_mobile_nav_menu .mobile_nav, .et_mobile_nav_menu');
          if (t) { await t.click({ timeout: 5000 }).catch((e) => (o.menuErr = String(e).slice(0, 120))); await sleep(1300);
            o.menu = await p.evaluate(() => [...document.querySelectorAll('.et_mobile_menu a')].filter((a) => a.getBoundingClientRect().height > 0).map((a) => a.innerText.trim() + ' -> ' + a.href));
            if (path === '/') await p.screenshot({ path: `${out}/${slug}-menu-${side}.jpg`, type: 'jpeg', quality: 60 }); }
        }
      } catch (e) { o.err = String(e).slice(0, 300); }
      o.bad = [...new Set(bad)]; o.errs = [...new Set(errs)]; o.hosts = hosts;
      fs.writeFileSync(`${out}/${slug}-${w}-${side}.json`, JSON.stringify(o));
      console.log(side, path, w, o.status, o.err || '', o.d1440?.title || o.d390?.title || '');
      await c.close();
      if (side === 'live') {
        await sleep(6000);
        const t = JSON.stringify(o.d1440 || o.d390 || {}); if (o.status >= 500 || o.status === 429 || o.status === 403 || /One moment, please|Access Denied|locked out/i.test(t.slice(0, 5000))) { console.log('STOP: live refused'); process.exit(0); }
      }
    }
  }
}
await b.close();
