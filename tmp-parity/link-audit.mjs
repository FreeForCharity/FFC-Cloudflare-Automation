// TEMPORARY (removed before any merge): deep link/feature audit of a static copy vs the live site.
// Usage: node link-audit.mjs --domain D --clone-dir DIR --out DIR
import { chromium } from 'playwright';
import { createServer } from 'node:http';
import { readFile, readdir, stat, mkdir, writeFile } from 'node:fs/promises';
import path from 'node:path';

const arg = (n, d) => {
  const i = process.argv.indexOf(`--${n}`);
  return i > -1 ? process.argv[i + 1] : d;
};
const domain = arg('domain');
const root = path.resolve(arg('clone-dir'));
const out = arg('out', 'audit-out');
await mkdir(path.join(out, 'mobile'), { recursive: true });

const MIME = { '.html': 'text/html; charset=utf-8', '.css': 'text/css', '.js': 'application/javascript', '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.gif': 'image/gif', '.webp': 'image/webp', '.svg': 'image/svg+xml', '.woff': 'font/woff', '.woff2': 'font/woff2', '.ttf': 'font/ttf', '.pdf': 'application/pdf', '.xml': 'application/xml', '.txt': 'text/plain', '.ico': 'image/x-icon', '.json': 'application/json', '.mp4': 'video/mp4' };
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
    const nf = path.join(root, '404.html');
    res.writeHead(404, { 'content-type': 'text/html' });
    return res.end(await readFile(nf).catch(() => 'not found'));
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
const pages = (await listPages(root)).sort();

const browser = await chromium.launch();
const norm = (href, base) => {
  try {
    const u = new URL(href, base);
    if (u.hostname === domain || u.hostname === `www.${domain}` || u.hostname === '127.0.0.1') return `internal:${u.pathname.replace(/index\.html$/, '').replace(/\/$/, '') || '/'}`;
    if (!/^https?:$/.test(u.protocol)) return `${u.protocol}${u.pathname}`;
    return `${u.protocol}//${u.hostname}${u.pathname}`.replace(/\/$/, '');
  } catch {
    return `bad:${href}`;
  }
};
async function collect(url) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await ctx.newPage();
  const failed = [];
  page.on('response', (r) => { if (r.status() >= 400) failed.push(`${r.status()} ${r.url()}`); });
  page.on('requestfailed', (r) => failed.push(`FAILED ${r.url()} ${r.failure()?.errorText || ''}`));
  let status = 0;
  try {
    const resp = await page.goto(url, { waitUntil: 'networkidle', timeout: 45000 });
    status = resp?.status() || 0;
  } catch (e) {
    status = -1;
  }
  const data = await page.evaluate(() => ({
    links: [...document.querySelectorAll('a[href]')].map((a) => a.getAttribute('href')),
    navItems: [...document.querySelectorAll('#top-menu a, nav a, .et-menu a')].map((a) => a.textContent.trim()).filter(Boolean),
    iframes: [...document.querySelectorAll('iframe')].map((f) => f.src),
    pdfs: [...document.querySelectorAll('a[href$=".pdf"]')].map((a) => a.href),
    images: [...document.images].map((i) => ({ src: i.currentSrc || i.src, ok: i.complete && i.naturalWidth > 0 })),
  })).catch(() => ({ links: [], navItems: [], iframes: [], pdfs: [], images: [] }));
  await ctx.close();
  return { status, failed, ...data };
}

const rows = [];
const allExternal = new Set();
const allInternalCopy = new Set();
for (const p of pages) {
  const live = await collect(`https://${domain}${p}`);
  const copy = await collect(`${local}${p}`);
  const L = new Set(live.links.map((h) => norm(h, `https://${domain}${p}`)));
  const C = new Set(copy.links.map((h) => norm(h, `${local}${p}`)));
  for (const c of C) {
    if (c.startsWith('internal:')) allInternalCopy.add(c.slice(9));
    else if (/^https?:/.test(c)) allExternal.add(c);
  }
  const onlyLive = [...L].filter((x) => !C.has(x));
  const onlyCopy = [...C].filter((x) => !L.has(x));
  // mobile screenshot of the copy
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 1, isMobile: true, hasTouch: true });
  const mp = await ctx.newPage();
  await mp.goto(`${local}${p}`, { waitUntil: 'networkidle' }).catch(() => {});
  const slug = p === '/' ? 'home' : p.replace(/^\/|\/$/g, '').replace(/[^a-z0-9]+/gi, '_');
  await mp.screenshot({ path: path.join(out, 'mobile', `${slug}.jpg`), type: 'jpeg', quality: 55, fullPage: true, clip: undefined }).catch(() => {});
  const overflow = await mp.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 2).catch(() => null);
  await ctx.close();
  rows.push({
    path: p,
    liveStatus: live.status,
    copyStatus: copy.status,
    liveNav: live.navItems.length,
    copyNav: copy.navItems.length,
    iframes: { live: live.iframes, copy: copy.iframes },
    pdfs: { live: live.pdfs.length, copy: copy.pdfs.length },
    brokenImagesCopy: copy.images.filter((i) => !i.ok).map((i) => i.src),
    failedRequestsCopy: copy.failed.filter((f) => !/googletagmanager|google-analytics/.test(f)),
    linksOnlyOnLive: onlyLive,
    linksOnlyOnCopy: onlyCopy,
    mobileOverflow: overflow,
  });
  console.log(p, live.status, copy.status, 'onlyLive', onlyLive.length, 'onlyCopy', onlyCopy.length);
}

// internal link targets in the copy must exist
const missingInternal = [];
for (const t of allInternalCopy) {
  if (!t || t.startsWith('/cdn-cgi/')) continue;
  if (!(await resolveFile(t))) missingInternal.push(t);
}
// external links must answer
const external = [];
for (const u of [...allExternal].sort()) {
  let st = 0;
  try {
    const r = await fetch(u, { method: 'GET', redirect: 'follow', headers: { 'user-agent': 'Mozilla/5.0 (FFC link check)' } });
    st = r.status;
  } catch (e) {
    st = `ERR ${e.cause?.code || e.message}`;
  }
  external.push({ url: u, status: st });
}
await writeFile(path.join(out, 'audit.json'), JSON.stringify({ domain, pages: pages.length, rows, missingInternal, external }, null, 2));
console.log('missing internal', missingInternal);
console.log('external', external.filter((e) => e.status !== 200));
await browser.close();
server.close();
