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
const pages = (await listPages(root)).sort().filter((p) => !/^\/(privacy-policy|terms-of-service|cookie-policy)\/$/.test(p));

const WIDGETS = ['.et_pb_toggle', '.et_pb_accordion', '.et_pb_tabs', '.et_pb_slider', '.et_pb_gallery', '.et_pb_video', '.et_pb_audio_module', '.et_pb_countdown_timer', '.et_pb_number_counter', '.et_pb_circle_counter', '.et_pb_map', '.et_pb_social_media_follow', '.et_pb_button', '.et_pb_image a', '.et_pb_lightbox_image', '.et_pb_blog_grid', '.et_pb_post', '.et_pb_search', '.et_pb_signup', '.et_pb_contact_form', 'iframe', 'video', 'audio', 'form', '.et_pb_scroll_top', '.et_pb_menu__search-button', '.et_pb_testimonial', '.et_pb_team_member', '.et_pb_pricing_table', '.et_pb_cta', '.et_pb_tab'];

const browser = await chromium.launch();
async function shoot(url, mobile, isCopy) {
  const ctx = await browser.newContext(
    mobile ? { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, deviceScaleFactor: 1 } : { viewport: { width: 1280, height: 900 }, deviceScaleFactor: 1 },
  );
  if (isCopy) {
    await ctx.addCookies([{ name: 'cookie-consent', value: encodeURIComponent(JSON.stringify({ necessary: true, functional: false, analytics: false, marketing: false })), url: local }]);
  }
  const page = await ctx.newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
  page.on('console', (m) => { if (m.type() === 'error') errors.push(`console: ${m.text().slice(0, 200)}`); });
  let status = 0;
  try {
    status = (await page.goto(url, { waitUntil: 'networkidle', timeout: 60000 }))?.status() || 0;
  } catch { status = -1; }
  // trigger lazy loads / scroll animations
  await page.evaluate(async () => {
    for (let y = 0; y < document.body.scrollHeight; y += 400) { window.scrollTo(0, y); await new Promise((r) => setTimeout(r, 120)); }
    window.scrollTo(0, 0);
  }).catch(() => {});
  await page.waitForTimeout(1500);
  const info = await page.evaluate((W) => {
    const q = (s) => document.querySelector(s);
    const meta = (n) => q(`meta[name="${n}"]`)?.content || q(`meta[property="${n}"]`)?.content || null;
    const widgets = {};
    for (const s of W) widgets[s] = document.querySelectorAll(s).length;
    const anchors = [...document.querySelectorAll('a[href^="#"]')].map((a) => a.getAttribute('href')).filter((h) => h.length > 1 && !document.getElementById(h.slice(1)) && !document.getElementsByName(h.slice(1)).length);
    const fonts = [...document.fonts].filter((f) => f.status === 'loaded').map((f) => f.family.replace(/"/g, ''));
    const hidden = [...document.querySelectorAll('.et_pb_module, .et_pb_row')].filter((e) => { const cs = getComputedStyle(e); return cs.opacity === '0' || cs.visibility === 'hidden'; }).length;
    return {
      title: document.title, description: meta('description'), ogTitle: meta('og:title'), ogImage: meta('og:image'),
      canonical: q('link[rel=canonical]')?.getAttribute('href') || null, lang: document.documentElement.lang,
      favicon: q('link[rel~=icon]')?.href || null, h1: [...document.querySelectorAll('h1')].map((h) => h.textContent.trim()).slice(0, 3),
      widgets, brokenAnchors: [...new Set(anchors)], fonts: [...new Set(fonts)].sort(), hiddenModules: hidden,
      imgNoAlt: [...document.images].filter((i) => !i.hasAttribute('alt')).length,
      height: document.documentElement.scrollHeight,
    };
  }, WIDGETS).catch((e) => ({ err: String(e) }));
  const buf = await page.screenshot({ fullPage: true, type: 'png' }).catch(() => null);
  await ctx.close();
  return { status, errors, info, buf };
}

function diff(a, b, name) {
  if (!a || !b) return null;
  const A = PNG.sync.read(a), B = PNG.sync.read(b);
  const w = Math.min(A.width, B.width), h = Math.min(A.height, B.height);
  const crop = (P) => { const o = new PNG({ width: w, height: h }); PNG.bitblt(P, o, 0, 0, w, h, 0, 0); return o; };
  const a2 = crop(A), b2 = crop(B), d = new PNG({ width: w, height: h });
  const n = pixelmatch(a2.data, b2.data, d.data, w, h, { threshold: 0.15 });
  const pct = +(100 * n / (w * h)).toFixed(2);
  return { pct, liveH: A.height, copyH: B.height, d };
}

const rows = [];
for (const p of pages) {
  const slug = p === '/' ? 'home' : p.replace(/^\/|\/$/g, '').replace(/[^a-z0-9]+/gi, '_');
  const row = { path: p };
  for (const mobile of [false, true]) {
    const L = await shoot(`https://${domain}${p}`, mobile, false);
    const C = await shoot(`${local}${p}`, mobile, true);
    const r = diff(L.buf, C.buf);
    const key = mobile ? 'phone' : 'desktop';
    if (r && r.pct > 0.5) {
      await writeFile(path.join(out, 'diff', `${slug}_${key}.png`), PNG.sync.write(r.d));
      await writeFile(path.join(out, 'diff', `${slug}_${key}_live.png`), L.buf);
      await writeFile(path.join(out, 'diff', `${slug}_${key}_copy.png`), C.buf);
    }
    row[key] = { diffPct: r?.pct, liveH: r?.liveH, copyH: r?.copyH, liveStatus: L.status, copyStatus: C.status,
      copyOnlyErrors: C.errors.filter((e) => !L.errors.includes(e)), liveErrors: L.errors.length };
    if (!mobile) { row.live = L.info; row.copy = C.info; }
  }
  rows.push(row);
  console.log(p, 'desktop', row.desktop.diffPct, 'phone', row.phone.diffPct, 'errs', row.desktop.copyOnlyErrors.length + row.phone.copyOnlyErrors.length);
}

let gtm = null;
try {
  const t = await (await fetch('https://www.googletagmanager.com/gtm.js?id=GTM-K94LFHND')).text();
  gtm = { bytes: t.length, hasGa4: t.includes('G-6BYS1P7VE2'), measurementIds: [...new Set(t.match(/G-[A-Z0-9]{8,12}/g) || [])] };
} catch (e) { gtm = { err: String(e) }; }

// old WordPress URL shapes people may have bookmarked
const legacy = {};
for (const u of ['/?p=582', '/?page_id=97', '/feed/', '/about-us/', '/home/', '/donate', '/contact', '/ru']) {
  try {
    const r = await fetch(`https://${domain}${u}`, { redirect: 'manual', headers: { 'user-agent': 'Mozilla/5.0' } });
    legacy[u] = `${r.status} ${r.headers.get('location') || ''}`;
  } catch (e) { legacy[u] = String(e); }
}

await writeFile(path.join(out, 'deep.json'), JSON.stringify({ domain, rows, gtm, legacy }, null, 2));
console.log(JSON.stringify({ gtm, legacy }, null, 2));
await browser.close();
server.close();
