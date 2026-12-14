// TEMPORARY (removed before any merge): deep live-vs-copy audit.
// node deep-audit.mjs --domain D --clone-dir DIR --out DIR
import { chromium } from 'playwright';
import { createServer } from 'node:http';
import { readFile, readdir, stat, mkdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { PNG } from 'pngjs';
import pixelmatch from 'pixelmatch';

const arg = (n, d) => {
  const i = process.argv.indexOf(`--${n}`);
  return i > -1 ? process.argv[i + 1] : d;
};
const domain = arg('domain');
const root = path.resolve(arg('clone-dir'));
const out = arg('out', 'deep-out');
await mkdir(path.join(out, 'diff'), { recursive: true });

const MIME = { '.html': 'text/html; charset=utf-8', '.css': 'text/css', '.js': 'application/javascript', '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.gif': 'image/gif', '.webp': 'image/webp', '.svg': 'image/svg+xml', '.woff': 'font/woff', '.woff2': 'font/woff2', '.ttf': 'font/ttf', '.eot': 'application/vnd.ms-fontobject', '.pdf': 'application/pdf', '.xml': 'application/xml', '.txt': 'text/plain', '.ico': 'image/x-icon', '.json': 'application/json' };
async function resolveFile(pathname) {
  let p = path.join(root, decodeURIComponent(pathname));
  if (!p.startsWith(root)) return null;
  let s = await stat(p).catch(() => null);
  if (s && s.isDirectory()) {
    p = path.join(p, 'index.html');
    s = await stat(p).catch(() => null);
  }
  return s ? p : null;
}
const server = createServer(async (req, res) => {
  const u = new URL(req.url, 'http://x');
  const p = await resolveFile(u.pathname);
  if (!p) {
    res.writeHead(404, { 'content-type': 'text/html' });
    return res.end(await readFile(path.join(root, '404.html')).catch(() => 'nf'));
  }
  res.writeHead(200, { 'content-type': MIME[path.extname(p).toLowerCase()] || 'application/octet-stream' });
  res.end(await readFile(p));
});
await new Promise((r) => server.listen(0, '127.0.0.1', r));
const local = `http://127.0.0.1:${server.address().port}`;

async function listPages(dir, acc = []) {
  for (const e of await readdir(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) {
      if (/^(wp-content|wp-includes|_next|_ffc-assets|fonts\.g\w+\.com)$/.test(e.name)) continue;
      await listPages(p, acc);
    } else if (e.name === 'index.html') {
      const rel = path.relative(root, dir).split(path.sep).join('/');
      acc.push(rel ? `/${rel}/` : '/');
    }
  }
  return acc;
}

const pages = (await listPages(root)).sort().filter((p) => !/^\/(privacy-policy|terms-of-service|cookie-policy|search)\/$/.test(p));
const browser = await chromium.launch();
const norm = (h, base) => {
  try {
    const u = new URL(h, base);
    if (u.origin === local || u.hostname === domain || u.hostname === 'www.' + domain) {
      return (u.pathname.replace(/index\.html$/, '') || '/') + u.search + u.hash;
    }
    return u.href.replace(/\/$/, '');
  } catch { return h; }
};
const consent = (url) => [{ name: 'cookie-consent', value: encodeURIComponent(JSON.stringify({ necessary: true, analytics: false })), url }];
async function open(url, vp, isCopy, opts = {}) {
  const ctx = await browser.newContext({ viewport: vp, deviceScaleFactor: 1, ...(vp.width < 500 ? { isMobile: true, hasTouch: true } : {}) });
  if (isCopy && !opts.noConsent) await ctx.addCookies(consent(local));
  const page = await ctx.newPage();
  const errors = [], failed = [];
  page.on('pageerror', (e) => errors.push(e.message.slice(0, 160)));
  page.on('requestfailed', (r) => failed.push(r.url().slice(0, 160)));
  page.on('response', (r) => { if (r.status() >= 400) failed.push(r.status() + ' ' + r.url().slice(0, 160)); });
  await page.goto(url, { waitUntil: 'networkidle', timeout: 60000 }).catch(() => {});
  await page.evaluate(async () => { for (let y = 0; y < document.body.scrollHeight; y += 300) { window.scrollTo(0, y); await new Promise((r) => setTimeout(r, 100)); } window.scrollTo(0, 0); }).catch(() => {});
  await page.waitForTimeout(1200);
  return { ctx, page, errors, failed };
}
function diff(a, b) {
  const A = PNG.sync.read(a), B = PNG.sync.read(b);
  const w = Math.min(A.width, B.width), h = Math.min(A.height, B.height);
  const crop = (P) => { const o = new PNG({ width: w, height: h }); PNG.bitblt(P, o, 0, 0, w, h, 0, 0); return o; };
  const a2 = crop(A), b2 = crop(B), d = new PNG({ width: w, height: h });
  const n = pixelmatch(a2.data, b2.data, d.data, w, h, { threshold: 0.15 });
  return { pct: +(100 * n / (w * h)).toFixed(2), liveH: A.height, copyH: B.height, d };
}
const facts = (page, base) => page.evaluate((base) => {
  const N = (h) => h;
  const links = [...document.querySelectorAll('#main-content a[href], .et-l--header a[href], .et-l--footer a[href]')].map((a) => [a.textContent.trim().replace(/\s+/g, ' ').slice(0, 60), a.getAttribute('href'), a.target || '']);
  const forms = [...document.querySelectorAll('form')].map((f) => ({ action: f.getAttribute('action'), method: f.method, inputs: [...f.elements].map((e) => e.name || e.type).join(',') }));
  const imgsBroken = [...document.images].filter((i) => i.complete && i.naturalWidth === 0 && i.getAttribute('src')).map((i) => i.getAttribute('src'));
  const hidden = [...document.querySelectorAll('.et_pb_module, .et_pb_row')].filter((e) => { const cs = getComputedStyle(e); return cs.opacity === '0' || cs.visibility === 'hidden'; }).length;
  const bg = [...document.querySelectorAll('[class*=et_pb_section],[class*=et_pb_row],[class*=et_pb_column]')].map((e) => getComputedStyle(e).backgroundImage).filter((b) => b && b !== 'none').length;
  return { links, forms, imgsBroken, hidden, bg, menu: [...document.querySelectorAll('.et-l--header .et-menu a, #top-menu a')].map((a) => [a.textContent.trim(), a.getAttribute('href')]) };
}, base);
const rows = [];
for (const p of pages) {
  const slug = p === '/' ? 'home' : p.replace(/^\/|\/$/g, '').replace(/[^a-z0-9]+/gi, '_');
  const row = { path: p, visual: {} };
  for (const vp of [{ width: 768, height: 1024 }, { width: 1920, height: 1080 }]) {
    const L = await open(`https://${domain}${p}`, vp, false), C = await open(`${local}${p}`, vp, true);
    const [a, b] = [await L.page.screenshot({ fullPage: true }), await C.page.screenshot({ fullPage: true })];
    const r = diff(a, b);
    if (r.pct > 0.5) for (const [n, buf] of [['diff', PNG.sync.write(r.d)], ['live', a], ['copy', b]]) await writeFile(path.join(out, 'diff', `${slug}_${vp.width}_${n}.png`), buf);
    row.visual[vp.width] = { pct: r.pct, liveH: r.liveH, copyH: r.copyH, copyErrors: C.errors.filter((e) => !L.errors.includes(e)), copyFailed: C.failed.filter((f) => !/google|gtm|doubleclick/.test(f)) };
    if (vp.width === 1920) {
      const lf = await facts(L.page), cf = await facts(C.page);
      const ls = new Set(lf.links.map(([t, h, tg]) => `${t} -> ${norm(h, `https://${domain}${p}`)} ${tg}`));
      const cs = new Set(cf.links.map(([t, h, tg]) => `${t} -> ${norm(h, `${local}${p}`)} ${tg}`));
      row.linksOnlyLive = [...ls].filter((x) => !cs.has(x));
      row.linksOnlyCopy = [...cs].filter((x) => !ls.has(x));
      row.formsLive = lf.forms; row.formsCopy = cf.forms;
      row.imgsBroken = { live: lf.imgsBroken, copy: cf.imgsBroken };
      row.hidden = { live: lf.hidden, copy: cf.hidden }; row.bg = { live: lf.bg, copy: cf.bg };
      // hover each top-level menu item with a submenu and compare the dropdown
      row.dropdowns = [];
      const items = await L.page.locator('.et-l--header .et-menu > li.menu-item-has-children').count();
      for (let i = 0; i < items; i++) {
        const shots = [];
        for (const X of [L, C]) {
          const li = X.page.locator('.et-l--header .et-menu > li.menu-item-has-children').nth(i);
          await li.hover().catch(() => {}); await X.page.waitForTimeout(700);
          const sub = li.locator('ul.sub-menu').first();
          const vis = await sub.isVisible().catch(() => false);
          const txt = await sub.innerText().catch(() => '');
          const box = await li.boundingBox();
          shots.push({ vis, txt: txt.replace(/\s+/g, ' ').trim(), img: box ? await X.page.screenshot({ clip: { x: Math.max(0, box.x - 20), y: 0, width: 420, height: Math.min(700, box.y + 600) } }) : null });
          await X.page.mouse.move(5, 800);
        }
        const r2 = shots[0].img && shots[1].img ? diff(shots[0].img, shots[1].img) : null;
        if (r2 && r2.pct > 0.5) { await writeFile(path.join(out, 'diff', `${slug}_menu${i}_live.png`), shots[0].img); await writeFile(path.join(out, 'diff', `${slug}_menu${i}_copy.png`), shots[1].img); }
        row.dropdowns.push({ i, liveVis: shots[0].vis, copyVis: shots[1].vis, same: shots[0].txt === shots[1].txt, pct: r2?.pct });
      }
      // back to top
      const btt = [];
      for (const X of [L, C]) {
        await X.page.evaluate(() => window.scrollTo(0, document.body.scrollHeight)); await X.page.waitForTimeout(900);
        const b = X.page.locator('.et_pb_scroll_top').first();
        const vis = await b.isVisible().catch(() => false);
        if (vis) { await b.click().catch(() => {}); await X.page.waitForTimeout(1500); }
        btt.push({ vis, y: await X.page.evaluate(() => Math.round(scrollY)) });
      }
      row.backToTop = btt;
    }
    await L.ctx.close(); await C.ctx.close();
  }
  // phone menu: items + submenu toggles
  const pm = [];
  for (const [base, isCopy] of [[`https://${domain}`, false], [local, true]]) {
    const X = await open(base + p, { width: 390, height: 844 }, isCopy);
    await X.page.locator('.mobile_menu_bar').first().tap().catch(() => {}); await X.page.waitForTimeout(800);
    const items = await X.page.locator('.et_mobile_menu a:visible').allInnerTexts().catch(() => []);
    pm.push(items.map((t) => t.trim()).join(' | '));
    await X.ctx.close();
  }
  row.phoneMenuSame = pm[0] === pm[1]; if (!row.phoneMenuSame) row.phoneMenu = pm;
  rows.push(row);
  console.log(p, JSON.stringify(row.visual[768].pct), JSON.stringify(row.visual[1920].pct), 'links', row.linksOnlyLive.length, row.linksOnlyCopy.length, 'menu', row.phoneMenuSame);
}
// cookie + analytics flow on the copy, with real Google requests
const flow = {};
{
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await ctx.newPage();
  const reqs = [];
  page.on('request', (r) => { if (/googletagmanager|google-analytics|analytics\.google/.test(r.url())) reqs.push(r.url().slice(0, 120)); });
  await page.goto(local + '/', { waitUntil: 'networkidle' });
  flow.noticeShown = await page.locator('#ffc-cookie-notice').isVisible();
  flow.requestsBeforeAccept = reqs.length;
  await page.locator('[data-ffc-consent="accept"]').click(); await page.waitForTimeout(6000);
  flow.requestsAfterAccept = [...new Set(reqs.map((u) => u.split('?')[0]))];
  flow.collect = reqs.some((u) => /collect/.test(u));
  flow.gaCookies = (await ctx.cookies()).map((c) => c.name).filter((n) => /^_ga/.test(n));
  await page.goto(local + '/donate/', { waitUntil: 'networkidle' }); await page.waitForTimeout(3000);
  flow.noticeAfterReload = await page.locator('#ffc-cookie-notice').isVisible();
  flow.collectOnSecondPage = reqs.filter((u) => /collect/.test(u)).length;
  await page.locator('#ffc-cookie-settings').click(); await page.waitForTimeout(500);
  flow.settingsReopens = await page.locator('#ffc-cookie-notice').isVisible();
  await page.locator('[data-ffc-consent="decline"]').click(); await page.waitForTimeout(800);
  flow.gaCookiesAfterDecline = (await ctx.cookies()).map((c) => c.name).filter((n) => /^_ga/.test(n));
  await page.goto(local + '/search/?s=donate', { waitUntil: 'networkidle' });
  flow.searchResults = await page.locator('#ffc-results h2 a').allInnerTexts();
  await ctx.close();
}
// does the live site's own tracking match? (what live loads today)
{
  const ctx = await browser.newContext(); const page = await ctx.newPage(); const t = [];
  page.on('request', (r) => { const h = new URL(r.url()).hostname; if (!h.endsWith(domain)) t.push(h); });
  await page.goto(`https://${domain}/`, { waitUntil: 'networkidle' }); flow.liveThirdParty = [...new Set(t)];
  await ctx.close();
}
await writeFile(path.join(out, 'visual2.json'), JSON.stringify({ rows, flow }, null, 1));
console.log(JSON.stringify(flow));
await browser.close(); server.close();
