// TEMP (not for merge): capture pages of a site at desktop + phone for side-by-side review.
// node capture.cjs <baseUrl> <outDir> <path1,path2,...>
const { chromium, devices } = require('playwright');
const fs = require('fs'); const path = require('path');
const [base, out, list] = process.argv.slice(2);
const paths = list.split(',');
fs.mkdirSync(out, { recursive: true });
const slug = (p) => (p.replace(/^\/|\/$/g, '').replace(/[^a-z0-9]+/gi, '_') || 'home');
(async () => {
  const b = await chromium.launch();
  const report = { base, pages: {}, links: {} };
  const allLinks = new Set();
  for (const [kind, ctxOpts] of [['d', { viewport: { width: 1280, height: 900 } }], ['m', { ...devices['iPhone 13'] }]]) {
    const ctx = await b.newContext({ ...ctxOpts, deviceScaleFactor: 1 });
    for (const p of paths) {
      const page = await ctx.newPage();
      const r = { console: [], failed: [], hosts: new Set() };
      page.on('console', (m) => { if (m.type() === 'error') r.console.push(m.text().slice(0, 200)); });
      page.on('pageerror', (e) => r.console.push('PAGEERROR ' + String(e).slice(0, 200)));
      page.on('requestfailed', (q) => r.failed.push(q.url().slice(0, 200) + ' ' + (q.failure() || {}).errorText));
      page.on('response', (s) => { if (s.status() >= 400) r.failed.push(s.status() + ' ' + s.url().slice(0, 200)); });
      page.on('request', (q) => { try { r.hosts.add(new URL(q.url()).host); } catch {} });
      let status = null;
      try { const resp = await page.goto(base + p, { waitUntil: 'load', timeout: 60000 }); status = resp && resp.status(); } catch (e) { r.err = e.message.slice(0, 200); }
      await page.waitForTimeout(4000);
      if ((await page.title()).includes('One moment')) { await page.waitForTimeout(12000); }
      // scroll to load lazy content
      await page.evaluate(async () => { for (let y = 0; y < document.body.scrollHeight; y += 600) { window.scrollTo(0, y); await new Promise((r) => setTimeout(r, 150)); } window.scrollTo(0, 0); });
      await page.waitForTimeout(1500);
      const facts = await page.evaluate(() => {
        const vis = (e) => { const s = getComputedStyle(e); const r = e.getBoundingClientRect(); return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 0 && r.height > 0; };
        return {
          title: document.title, h1: [...document.querySelectorAll('h1')].map((h) => h.innerText.trim()).slice(0, 3),
          text: document.body.innerText.length, textSample: document.body.innerText.replace(/\s+/g, ' ').slice(0, 300),
          links: [...document.querySelectorAll('a[href]')].map((a) => [a.getAttribute('href'), a.href, a.innerText.trim().slice(0, 50), vis(a)]),
          forms: [...document.querySelectorAll('form')].map((f) => ({ action: f.getAttribute('action'), method: f.method, fields: [...f.elements].map((e) => e.name || e.type).slice(0, 12), visible: vis(f) })),
          iframes: [...document.querySelectorAll('iframe')].map((i) => i.src),
          brokenImgs: [...document.images].filter((i) => i.complete && i.naturalWidth === 0 && i.src).map((i) => i.src).slice(0, 20),
          bgImgs: [...document.querySelectorAll('*')].map((e) => getComputedStyle(e).backgroundImage).filter((x) => x && x.startsWith('url')).slice(0, 30),
          fonts: [...new Set([...document.querySelectorAll('body, h1, h2, p, a')].slice(0, 50).map((e) => getComputedStyle(e).fontFamily))],
          fontsLoaded: [...document.fonts].filter((f) => f.status === 'loaded').map((f) => f.family + ' ' + f.weight),
          scrollW: document.documentElement.scrollWidth, innerW: window.innerWidth,
          cookie: (() => { const bn = [...document.querySelectorAll('[id*=cookie i],[class*=cookie i]')].filter(vis)[0]; if (!bn) return null; return { text: bn.innerText.slice(0, 200), buttons: [...bn.querySelectorAll('button,a')].filter(vis).map((x) => { const s = getComputedStyle(x); return [x.innerText.trim(), s.color, s.backgroundColor]; }) }; })(),
          footer: [...document.querySelectorAll('footer, #main-footer, .ffc-footer, [class*=ffc]')].map((f) => f.innerText.replace(/\s+/g, ' ').slice(0, 400)).slice(0, 4),
          scripts: [...document.scripts].map((s) => s.src).filter(Boolean),
        };
      }).catch((e) => ({ err: e.message }));
      (facts.links || []).forEach((l) => allLinks.add(l[1]));
      await page.screenshot({ path: path.join(out, `${kind}-${slug(p)}.jpg`), fullPage: true, type: 'jpeg', quality: 55 }).catch(() => {});
      if (kind === 'm') {
        const t = await page.$('.mobile_menu_bar, .menu-toggle, .hamburger, button[aria-label*=menu i]');
        if (t) { await t.tap().catch(() => t.click()); await page.waitForTimeout(1500);
          facts.phoneMenu = await page.evaluate(() => [...document.querySelectorAll('#mobile_menu a, .et_mobile_menu a, .mobile_nav a')].filter((a) => a.offsetParent).map((a) => a.innerText.trim()));
          await page.screenshot({ path: path.join(out, `m-${slug(p)}-menu.jpg`), type: 'jpeg', quality: 55 }); } else facts.phoneMenu = 'NO TOGGLE';
      }
      report.pages[kind + ' ' + p] = { status, ...facts, console: r.console, failed: r.failed, hosts: [...r.hosts] };
      await page.close();
    }
    await ctx.close();
  }
  // link status check
  const ctx = await b.newContext();
  for (const u of allLinks) {
    if (!/^https?:/.test(u)) { report.links[u] = 'non-http'; continue; }
    try { const res = await ctx.request.get(u, { timeout: 20000, maxRedirects: 5 }); report.links[u] = res.status() + ' ' + res.url(); } catch (e) { report.links[u] = 'ERR ' + e.message.slice(0, 80); }
  }
  fs.writeFileSync(path.join(out, 'report.json'), JSON.stringify(report, null, 1));
  await b.close();
})();
