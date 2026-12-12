#!/usr/bin/env node
/**
 * parity-side-by-side.mjs: screenshot every page of a live legacy site beside the
 * same page of its static copy, and diff what a reviewer needs to see before a
 * cutover: embeds (YouTube/Vimeo/iframes), forms and where they post, images,
 * broken images, links, text length, and any request the copy still makes to the
 * old host.
 *
 * Why it exists: a 121 READY proves the plumbing, not the site. Clarke reviews
 * parity side by side before any DNS cutover (host-shutdown skill, section 4).
 *
 * Usage (needs network access to the live site, so run it on an Actions runner):
 *   npm i --no-save playwright && npx playwright install --with-deps chromium
 *   node scripts/parity-side-by-side.mjs --domain nj4israel.org \
 *     --clone-dir <FFC-EX checkout>/public --out parity-out [--extra /events/,/about/] \
 *     [--live-base https://nj4israel.org] [--max-height 5000]
 *
 * Pages: every <path>/index.html under --clone-dir, plus --extra paths (pages the
 * live site has but the copy may be missing, e.g. from a 705 inventory).
 *
 * Output (--out): live/<slug>.jpg, clone/<slug>.jpg, report.json, index.html
 * (side-by-side, images referenced relatively). Exits 0 even when pages differ:
 * it is a review aid, not a gate.
 */
import { createServer } from 'node:http';
import { readFile, readdir, stat, mkdir, writeFile } from 'node:fs/promises';
import path from 'node:path';

function arg(name, def = undefined) {
  const i = process.argv.indexOf(`--${name}`);
  return i > -1 && process.argv[i + 1] !== undefined ? process.argv[i + 1] : def;
}

const domain = arg('domain');
const cloneDir = arg('clone-dir');
const out = arg('out', 'parity-out');
const liveBase = (arg('live-base') || (domain ? `https://${domain}` : '')).replace(/\/$/, '');
const extra = (arg('extra', '') || '')
  .split(',')
  .map((s) => s.trim())
  .filter(Boolean);
const maxHeight = Number(arg('max-height', '5000')) || 5000;

if (!domain || !cloneDir) {
  console.error(
    'Usage: --domain <apex> --clone-dir <dir> [--out dir] [--extra /a/,/b/] [--live-base url]',
  );
  process.exit(2);
}

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css',
  '.js': 'application/javascript',
  '.json': 'application/json',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.gif': 'image/gif',
  '.webp': 'image/webp',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
  '.woff': 'font/woff',
  '.woff2': 'font/woff2',
  '.ttf': 'font/ttf',
  '.txt': 'text/plain',
  '.xml': 'application/xml',
  '.pdf': 'application/pdf',
  '.mp4': 'video/mp4',
};

async function listPages(root) {
  const pages = [];
  async function walk(dir) {
    for (const e of await readdir(dir, { withFileTypes: true })) {
      const p = path.join(dir, e.name);
      if (e.isDirectory()) {
        if (/^(wp-content|wp-includes|_next|_ffc-assets|fonts\.g\w+\.com)$/.test(e.name)) continue;
        await walk(p);
      } else if (e.name === 'index.html') {
        const rel = path.relative(root, dir).split(path.sep).join('/');
        pages.push(rel ? `/${rel}/` : '/');
      }
    }
  }
  await walk(root);
  return pages.sort();
}

function startServer(root) {
  const server = createServer(async (req, res) => {
    try {
      const u = new URL(req.url, 'http://x');
      let p = path.join(root, decodeURIComponent(u.pathname));
      if (!p.startsWith(path.resolve(root))) throw new Error('escape');
      let s = await stat(p).catch(() => null);
      if (s && s.isDirectory()) {
        p = path.join(p, 'index.html');
        s = await stat(p).catch(() => null);
      }
      if (!s) {
        res.writeHead(404);
        return res.end('not found');
      }
      res.writeHead(200, {
        'content-type': MIME[path.extname(p).toLowerCase()] || 'application/octet-stream',
      });
      res.end(await readFile(p));
    } catch {
      res.writeHead(400);
      res.end('bad');
    }
  });
  return new Promise((resolve) => server.listen(0, '127.0.0.1', () => resolve(server)));
}

const slug = (p) => (p === '/' ? 'home' : p.replace(/^\/|\/$/g, '').replace(/[^a-zA-Z0-9]+/g, '_'));
const esc = (s) =>
  String(s ?? '').replace(
    /[&<>"]/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c],
  );

async function capture(context, url, file, oldHost) {
  const page = await context.newPage();
  const legacy = new Set();
  const external = new Set();
  const failed = new Set();
  page.on('request', (r) => {
    try {
      const h = new URL(r.url()).hostname;
      if (oldHost && (h === oldHost || h === `www.${oldHost}`)) legacy.add(r.url().slice(0, 160));
      else if (!/^(127\.0\.0\.1|localhost)$/.test(h)) external.add(h);
    } catch {}
  });
  page.on('requestfailed', (r) => failed.add(r.url().slice(0, 160)));
  let status = 0;
  let error = null;
  try {
    const resp = await page.goto(url, { waitUntil: 'networkidle', timeout: 45000 });
    status = resp ? resp.status() : 0;
  } catch (e) {
    error = String(e.message || e).split('\n')[0];
    try {
      await page.waitForLoadState('load', { timeout: 10000 });
    } catch {}
  }
  await page.waitForTimeout(1500);
  const facts = await page
    .evaluate(() => {
      const abs = (u) => {
        try {
          return new URL(u, location.href).href;
        } catch {
          return u;
        }
      };
      const iframes = [...document.querySelectorAll('iframe')].map((f) =>
        abs(f.getAttribute('src') || f.dataset.src || ''),
      );
      const videoLinks = [...document.querySelectorAll('a[href*="youtu"], a[href*="vimeo"]')].map(
        (a) => a.href,
      );
      const forms = [...document.querySelectorAll('form')].map((f) => ({
        action: f.getAttribute('action') || '',
        method: (f.getAttribute('method') || 'get').toLowerCase(),
        fields: f.querySelectorAll('input:not([type=hidden]),textarea,select').length,
      }));
      const imgs = [...document.images];
      return {
        title: document.title,
        h1: [...document.querySelectorAll('h1')].map((h) => h.innerText.trim()).slice(0, 3),
        textLength: (document.body?.innerText || '').replace(/\s+/g, ' ').trim().length,
        images: imgs.length,
        brokenImages: imgs
          .filter((i) => i.complete && i.naturalWidth === 0)
          .map((i) => i.currentSrc || i.src)
          .slice(0, 10),
        links: document.querySelectorAll('a[href]').length,
        iframes,
        videoLinks: [...new Set(videoLinks)].slice(0, 20),
        forms,
        hasCookieBanner: /cookie/i.test(document.body?.innerText || ''),
        mentionsFFC: /free\s*for\s*charity/i.test(document.body?.innerText || ''),
        projectOfFFC: /project\s+of\s+free\s*for\s*charity/i.test(document.body?.innerText || ''),
        supportedByFFC: /supported\s+by\s+free\s*for\s*charity/i.test(
          document.body?.innerText || '',
        ),
        // Text the reader cannot see: Divi .et_animated / Gutenverse animation wrappers that
        // stay at opacity 0 when their script never runs. Counts outermost hidden blocks only.
        invisibleText: (() => {
          let total = 0;
          const samples = [];
          for (const el of document.body ? document.body.querySelectorAll('*') : []) {
            const cs = getComputedStyle(el);
            if (cs.opacity !== '0' && cs.visibility !== 'hidden') continue;
            let p = el.parentElement;
            let nested = false;
            while (p && p !== document.body) {
              const ps = getComputedStyle(p);
              if (ps.opacity === '0' || ps.visibility === 'hidden') {
                nested = true;
                break;
              }
              p = p.parentElement;
            }
            if (nested) continue;
            const t = (el.textContent || '').replace(/\s+/g, ' ').trim();
            if (t.length < 20) continue;
            total += t.length;
            if (samples.length < 3) samples.push(t.slice(0, 80));
          }
          return { chars: total, samples };
        })(),
        height: document.documentElement.scrollHeight,
      };
    })
    .catch(() => null);
  try {
    const h = Math.min(facts?.height || 900, maxHeight);
    await page.screenshot({
      path: file,
      type: 'jpeg',
      quality: 55,
      clip: { x: 0, y: 0, width: 1280, height: Math.max(h, 600) },
      fullPage: true,
    });
  } catch (e) {
    error = error || String(e.message || e).split('\n')[0];
  }
  await page.close();
  return {
    url,
    status,
    error,
    ...(facts || {}),
    legacyRequests: [...legacy].slice(0, 10),
    externalHosts: [...external].sort(),
    failedRequests: [...failed].slice(0, 10),
  };
}

function diffNotes(live, clone) {
  const notes = [];
  if (!clone.status || clone.status >= 400)
    notes.push(`copy returns ${clone.status || 'no response'}`);
  if (!live.status || live.status >= 400)
    notes.push(`live returns ${live.status || 'no response'}`);
  const embeds = (r) =>
    (r.iframes || []).filter((s) => /youtu|vimeo|google\.com\/maps|facebook/i.test(s));
  const le = embeds(live);
  const ce = embeds(clone);
  if (le.length !== ce.length) notes.push(`embeds: live ${le.length}, copy ${ce.length}`);
  if ((live.forms || []).length !== (clone.forms || []).length)
    notes.push(`forms: live ${(live.forms || []).length}, copy ${(clone.forms || []).length}`);
  if (
    (clone.forms || []).some(
      (f) => f.method === 'post' && !/^(mailto:|https?:\/\/(?!127\.0\.0\.1))/i.test(f.action),
    )
  )
    notes.push('copy has a form that POSTs to its own site (will not work on GitHub Pages)');
  if ((live.images || 0) - (clone.images || 0) > 2)
    notes.push(`images: live ${live.images}, copy ${clone.images}`);
  if ((clone.brokenImages || []).length)
    notes.push(`${clone.brokenImages.length} broken image(s) in copy`);
  if (live.textLength && clone.textLength < live.textLength * 0.85)
    notes.push(`text: copy has ${clone.textLength} chars vs live ${live.textLength}`);
  if ((clone.legacyRequests || []).length)
    notes.push(`copy still calls the old site (${clone.legacyRequests.length})`);
  if ((clone.externalHosts || []).length)
    notes.push(`copy loads from: ${clone.externalHosts.join(', ')}`);
  if (!clone.mentionsFFC) notes.push('no "Free For Charity" footer text on copy');
  if (clone.projectOfFFC)
    notes.push('copy says "a project of Free For Charity" (must be "supported by")');
  const hid = (clone.invisibleText && clone.invisibleText.chars) || 0;
  const liveHid = (live.invisibleText && live.invisibleText.chars) || 0;
  if (hid > 200 && hid > liveHid * 1.5)
    notes.push(`copy hides ${hid} chars of text (opacity 0 / hidden) vs live ${liveHid}`);
  return notes;
}

const clonePages = await listPages(path.resolve(cloneDir));
const pages = [
  ...new Set([...clonePages, ...extra.map((p) => (p.endsWith('/') ? p : `${p}/`))]),
].sort((a, b) => a.split('/').length - b.split('/').length || a.localeCompare(b))
  .slice(0, Number(arg('max-pages', '9999')) || 9999);
await mkdir(path.join(out, 'live'), { recursive: true });
await mkdir(path.join(out, 'clone'), { recursive: true });

const server = await startServer(path.resolve(cloneDir));
const port = server.address().port;
const { chromium } = await import('playwright');
const browser = await chromium.launch();
const ctxOpts = { viewport: { width: 1280, height: 900 }, ignoreHTTPSErrors: true };
const liveCtx = await browser.newContext(ctxOpts);
const cloneCtx = await browser.newContext(ctxOpts);

const rows = [];
for (const p of pages) {
  const s = slug(p);
  console.log(`[parity] ${p}`);
  const live = await capture(liveCtx, `${liveBase}${p}`, path.join(out, 'live', `${s}.jpg`), null);
  const inClone = clonePages.includes(p);
  const clone = inClone
    ? await capture(
        cloneCtx,
        `http://127.0.0.1:${port}${p}`,
        path.join(out, 'clone', `${s}.jpg`),
        domain,
      )
    : { url: null, status: 0, error: 'page not in copy' };
  const notes = inClone ? diffNotes(live, clone) : ['MISSING from copy'];
  rows.push({ path: p, slug: s, inClone, notes, live, clone });
  console.log(`         ${notes.length ? notes.join('; ') : 'no differences flagged'}`);
}
await browser.close();
server.close();

const report = {
  domain,
  liveBase,
  generatedAt: new Date().toISOString(),
  pages: rows.length,
  missingFromCopy: rows.filter((r) => !r.inClone).map((r) => r.path),
  rows,
};
await writeFile(path.join(out, 'report.json'), JSON.stringify(report, null, 2) + '\n');

const html = `<!doctype html><meta charset="utf-8"><title>Parity: ${esc(domain)}</title>
<style>body{font:14px system-ui,sans-serif;margin:16px}h2{margin-top:32px}.row{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.row img{width:100%;border:1px solid #ccc}.n{color:#a40}.ok{color:#070}</style>
<h1>${esc(domain)}: live site vs GitHub copy</h1><p>${rows.length} pages, generated ${esc(report.generatedAt)}</p>
${rows
  .map(
    (r) => `<h2>${esc(r.path)}</h2>
<p class="${r.notes.length ? 'n' : 'ok'}">${r.notes.length ? r.notes.map(esc).join(' · ') : 'no differences flagged'}</p>
<div class="row"><div><b>Live</b><br><img loading="lazy" src="live/${r.slug}.jpg"></div>
<div><b>Copy</b><br>${r.inClone ? `<img loading="lazy" src="clone/${r.slug}.jpg">` : '<i>missing</i>'}</div></div>`,
  )
  .join('\n')}`;
await writeFile(path.join(out, 'index.html'), html);
console.log(
  `[parity] wrote ${out}/index.html and report.json (${rows.length} pages, ${report.missingFromCopy.length} missing from copy)`,
);
