#!/usr/bin/env node
/**
 * site-visual-check.mjs: screenshot one FFC-EX site three ways (the LIVE site, a
 * build of its default branch, a build of a PR branch) at desktop and phone width,
 * diff them, and flag what a reviewer must look at before (or after) a merge.
 *
 * Why it exists: Clarke, 2026-12-13, before merging ~100 refill PRs: "what
 * post-visual test will we run ... to confirm we didn't mess up the visuals across
 * so many sites?" and the standing rule that reviews use the LIVE site, never
 * only a build ("We have tons of issues with build working but like pages
 * features not working"). Workflow 709 runs this on a GitHub runner, because a
 * cloud agent session cannot reach charity domains or github.io.
 *
 * Usage:
 *   npm i --no-save playwright pixelmatch@7 pngjs@7 && npx playwright install --with-deps chromium
 *   node scripts/site-visual-check.mjs --repo FFC-EX-example.org \
 *     --live-url https://example.org/ --main-dir main/out --pr-dir pr/out \
 *     --manifest assets/site-placeholders/manifest.json --out vc/FFC-EX-example.org \
 *     [--max-pages 6] [--baseline-dir <earlier run's vc/<repo>>]
 *
 * Any of --live-url / --main-dir / --pr-dir may be omitted; the rest still run.
 * --baseline-dir (phase "after"): an earlier run's output for this repo. The
 * live site is then also diffed against that run's PR screenshots, so a merged
 * change can be confirmed on the live URL.
 *
 * Output (--out): shots/<version>/<slug>-<vp>.jpg, diff/<pair>-<slug>-<vp>.png,
 * report.json, report.md. Exit 0 even when flags are raised: it is a review aid,
 * not a gate. Exit 2 on bad usage.
 */
import { createServer } from 'node:http';
import { createHash } from 'node:crypto';
import { readFile, readdir, stat, mkdir, writeFile } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import path from 'node:path';

function arg(name, def = undefined) {
  const i = process.argv.indexOf(`--${name}`);
  return i > -1 && process.argv[i + 1] !== undefined ? process.argv[i + 1] : def;
}

const repo = arg('repo');
const liveUrl = arg('live-url');
const mainDir = arg('main-dir');
const prDir = arg('pr-dir');
const manifestPath = arg('manifest');
const out = arg('out');
const baselineDir = arg('baseline-dir');
const maxPages = Number(arg('max-pages', '6')) || 6;
const maxHeight = Number(arg('max-height', '6000')) || 6000;

/** Thresholds, exported for the tests. */
export const LIMITS = { diffPct: 0.5, heightPct: 5, liveVsMainPct: 3 };

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css',
  '.js': 'application/javascript',
  '.mjs': 'application/javascript',
  '.json': 'application/json',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.gif': 'image/gif',
  '.webp': 'image/webp',
  '.avif': 'image/avif',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
  '.woff': 'font/woff',
  '.woff2': 'font/woff2',
  '.ttf': 'font/ttf',
  '.txt': 'text/plain',
  '.xml': 'application/xml',
  '.webmanifest': 'application/manifest+json',
  '.mp4': 'video/mp4',
};

const VIEWPORTS = [
  { name: 'desktop', width: 1280, height: 800 },
  { name: 'phone', width: 390, height: 844 },
];

const slug = (p) => (p === '/' ? 'home' : p.replace(/^\/|\/$/g, '').replace(/[^a-zA-Z0-9]+/g, '_'));

/** Free For Charity's original image hashes (sha256) from the placeholder manifest. */
async function loadFfcHashes(file) {
  const hashes = new Map();
  if (!file || !existsSync(file)) return hashes;
  const m = JSON.parse(await readFile(file, 'utf8'));
  for (const [rel, list] of Object.entries(m.files || {})) for (const h of list) hashes.set(h, rel);
  return hashes;
}

/** Pages of a static export: every <path>/index.html or <name>.html, home first. */
export async function listPages(root, limit = 6) {
  const pages = [];
  async function walk(dir) {
    for (const e of await readdir(dir, { withFileTypes: true })) {
      const p = path.join(dir, e.name);
      if (e.isDirectory()) {
        if (
          /^(_next|node_modules|wp-content|wp-includes|_ffc-assets|\..*|fonts\.g\w+\.com)$/.test(
            e.name,
          )
        )
          continue;
        await walk(p);
      } else if (e.name.endsWith('.html') && !/^(404|500|_not-found)\.html$/.test(e.name)) {
        const rel = path.relative(root, dir).split(path.sep).join('/');
        const base = e.name === 'index.html' ? '' : e.name.replace(/\.html$/, '');
        const route = '/' + [rel, base].filter(Boolean).join('/');
        pages.push(route === '/' ? '/' : `${route}/`.replace(/\/+$/, '/'));
      }
    }
  }
  await walk(root);
  const uniq = [...new Set(pages)];
  // Home first, then the shallowest pages (main navigation), then the rest.
  uniq.sort((a, b) =>
    a === '/'
      ? -1
      : b === '/'
        ? 1
        : a.split('/').length - b.split('/').length || a.localeCompare(b),
  );
  // Policy pages are template text; prefer the charity's own pages.
  const policy =
    /(privacy|cookie|terms|policy|disclosure|security-acknowledg|free-for-charity-donation)/;
  return [...uniq.filter((p) => !policy.test(p)), ...uniq.filter((p) => policy.test(p))].slice(
    0,
    limit,
  );
}

function startServer(root) {
  const resolved = path.resolve(root);
  const server = createServer(async (req, res) => {
    try {
      const u = new URL(req.url, 'http://x');
      let p = path.join(resolved, decodeURIComponent(u.pathname));
      if (!p.startsWith(resolved)) throw new Error('escape');
      let s = await stat(p).catch(() => null);
      if (s && s.isDirectory()) {
        p = path.join(p, 'index.html');
        s = await stat(p).catch(() => null);
      }
      if (!s && !path.extname(p)) {
        p = `${p.replace(/\/$/, '')}.html`;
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

async function capture(browser, url, vp, ffc, files) {
  const context = await browser.newContext({
    viewport: { width: vp.width, height: vp.height },
    deviceScaleFactor: 1,
    isMobile: vp.name === 'phone',
    hasTouch: vp.name === 'phone',
    userAgent:
      vp.name === 'phone'
        ? 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1 ffc-visual-check'
        : 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36 ffc-visual-check',
  });
  const page = await context.newPage();
  const ffcSeen = new Set();
  const failed = new Set();
  const consoleErrors = [];
  page.on(
    'console',
    (m) =>
      m.type() === 'error' &&
      consoleErrors.length < 10 &&
      consoleErrors.push(m.text().slice(0, 200)),
  );
  page.on('requestfailed', (r) => {
    const f = r.failure()?.errorText || '';
    // Chromium aborts the first media request and retries with Range (see 702 notes).
    if (!/ERR_ABORTED/.test(f)) failed.add(r.url().slice(0, 160));
  });
  page.on('response', async (r) => {
    try {
      if (
        r.request().resourceType() !== 'image' &&
        !/\.(ico|png|webp|jpe?g|svg)(\?|$)/i.test(r.url())
      )
        return;
      const body = await r.body();
      const rel = ffc.get(createHash('sha256').update(body).digest('hex'));
      if (rel) ffcSeen.add(rel);
    } catch {}
  });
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
  // Scroll through once so lazy images load, then back to the top.
  try {
    await page.evaluate(async () => {
      for (let y = 0; y < document.body.scrollHeight; y += 700) {
        window.scrollTo(0, y);
        await new Promise((r) => setTimeout(r, 120));
      }
      window.scrollTo(0, 0);
    });
    await page.waitForTimeout(1200);
  } catch {}
  const facts = await page
    .evaluate(() => {
      const imgs = [...document.images];
      const icons = [
        ...document.querySelectorAll('link[rel~="icon"], link[rel="apple-touch-icon"]'),
      ].map((l) => l.href);
      return {
        title: document.title,
        height: document.documentElement.scrollHeight,
        images: imgs.length,
        brokenImages: imgs
          .filter((i) => i.complete && i.naturalWidth === 0 && (i.currentSrc || i.src))
          .map((i) => i.currentSrc || i.src)
          .slice(0, 10),
        icons,
        overflowX: document.documentElement.scrollWidth > window.innerWidth + 2,
      };
    })
    .catch(() => ({
      title: '',
      height: 0,
      images: 0,
      brokenImages: [],
      icons: [],
      overflowX: false,
    }));
  // The browser does not fetch every declared icon; hash them explicitly.
  for (const href of facts.icons || []) {
    try {
      const r = await page.request.get(href, { timeout: 15000 });
      if (r.ok()) {
        const rel = ffc.get(
          createHash('sha256')
            .update(await r.body())
            .digest('hex'),
        );
        if (rel) ffcSeen.add(rel);
      }
    } catch {}
  }
  const clip = {
    x: 0,
    y: 0,
    width: vp.width,
    height: Math.min(Math.max(facts.height || vp.height, vp.height), maxHeight),
  };
  let png = null;
  try {
    png = await page.screenshot({ fullPage: true, clip });
    await page.screenshot({ path: files.jpg, fullPage: true, clip, type: 'jpeg', quality: 60 });
  } catch (e) {
    error = error || String(e.message || e).split('\n')[0];
  }
  await context.close();
  return {
    status,
    error,
    ...facts,
    icons: undefined,
    ffcImages: [...ffcSeen].sort(),
    failedRequests: [...failed].slice(0, 10),
    consoleErrors,
    png,
  };
}

/** Percent of pixels that differ; images are padded to the same size first. */
export async function diffPng(a, b, outFile) {
  const { PNG } = await import('pngjs');
  const pixelmatch = (await import('pixelmatch')).default;
  const A = PNG.sync.read(a);
  const B = PNG.sync.read(b);
  const w = Math.max(A.width, B.width);
  const h = Math.max(A.height, B.height);
  const pad = (img) => {
    if (img.width === w && img.height === h) return img.data;
    const o = new PNG({ width: w, height: h });
    o.data.fill(255);
    PNG.bitblt(img, o, 0, 0, img.width, img.height, 0, 0);
    return o.data;
  };
  const D = new PNG({ width: w, height: h });
  const n = pixelmatch(pad(A), pad(B), D.data, w, h, { threshold: 0.1, includeAA: false });
  if (outFile && n > 0) await writeFile(outFile, PNG.sync.write(D));
  return Math.round((n / (w * h)) * 10000) / 100;
}

/** Turn one site's measurements into the flags a reviewer reads first. */
export function flagsFor(result) {
  const flags = [];
  for (const pg of result.pages) {
    for (const vp of Object.keys(pg.viewports)) {
      const v = pg.viewports[vp];
      const where = `${pg.path} (${vp})`;
      const pr = v.pr;
      const main = v.main;
      const live = v.live;
      if (pr && main) {
        const newBroken = pr.brokenImages.filter(
          (u) => !main.brokenImages.some((m) => m.split('/').pop() === u.split('/').pop()),
        );
        if (newBroken.length)
          flags.push(
            `BROKEN IMAGE after the PR on ${where}: ${newBroken.map((u) => u.split('/').pop()).join(', ')}`,
          );
        if (
          main.height &&
          (Math.abs(pr.height - main.height) / main.height) * 100 > LIMITS.heightPct
        )
          flags.push(`PAGE LENGTH CHANGED on ${where}: ${main.height}px -> ${pr.height}px`);
        if (pr.overflowX && !main.overflowX) flags.push(`SIDEWAYS SCROLL after the PR on ${where}`);
        if (pr.error && !main.error) flags.push(`PR BUILD PAGE FAILED on ${where}: ${pr.error}`);
      }
      const shown = pr || main || live;
      if (shown && shown.ffcImages.length && vp === 'desktop')
        flags.push(
          `FFC IMAGE STILL SHOWN (${pr ? 'PR' : main ? 'main' : 'live'}) on ${pg.path}: ${shown.ffcImages.join(', ')}`,
        );
      if (
        live &&
        main &&
        v.diff.liveVsMain !== null &&
        v.diff.liveVsMain > LIMITS.liveVsMainPct &&
        vp === 'desktop'
      )
        flags.push(
          `LIVE SITE DIFFERS FROM MAIN on ${pg.path} (${v.diff.liveVsMain}% of pixels): the live URL may not be served from this repo`,
        );
      if (live && (live.status >= 400 || live.error) && vp === 'desktop')
        flags.push(
          `LIVE PAGE ERROR on ${pg.path}: ${live.status || ''} ${live.error || ''}`.trim(),
        );
      if (
        v.diff.liveVsBaselinePr !== null &&
        v.diff.liveVsBaselinePr !== undefined &&
        v.diff.liveVsBaselinePr > LIMITS.liveVsMainPct &&
        vp === 'desktop'
      )
        flags.push(
          `LIVE SITE DOES NOT MATCH THE REVIEWED PR on ${pg.path} (${v.diff.liveVsBaselinePr}% of pixels)`,
        );
    }
  }
  return [...new Set(flags)];
}

async function main() {
  if (!repo || !out || (!liveUrl && !mainDir && !prDir)) {
    console.error(
      'Usage: --repo <name> --out <dir> [--live-url url] [--main-dir dir] [--pr-dir dir] [--manifest file] [--baseline-dir dir]',
    );
    process.exit(2);
  }
  const { chromium } = await import('playwright');
  const ffc = await loadFfcHashes(manifestPath);
  for (const d of ['shots/live', 'shots/main', 'shots/pr', 'diff'])
    await mkdir(path.join(out, d), { recursive: true });

  const servers = {};
  const bases = {};
  if (mainDir && existsSync(mainDir)) {
    servers.main = await startServer(mainDir);
    bases.main = `http://127.0.0.1:${servers.main.address().port}`;
  }
  if (prDir && existsSync(prDir)) {
    servers.pr = await startServer(prDir);
    bases.pr = `http://127.0.0.1:${servers.pr.address().port}`;
  }
  if (liveUrl) bases.live = liveUrl.replace(/\/$/, '');

  const listFrom =
    prDir && existsSync(prDir) ? prDir : mainDir && existsSync(mainDir) ? mainDir : null;
  const paths = listFrom ? await listPages(listFrom, maxPages) : ['/'];

  const browser = await chromium.launch({ args: ['--no-sandbox'] });
  const result = {
    repo,
    liveUrl: liveUrl || null,
    generatedAt: new Date().toISOString(),
    pages: [],
  };
  for (const p of paths) {
    const pg = { path: p, viewports: {} };
    for (const vp of VIEWPORTS) {
      const v = { diff: { mainVsPr: null, liveVsMain: null, liveVsBaselinePr: null } };
      const pngs = {};
      for (const [ver, base] of Object.entries(bases)) {
        const jpg = path.join(out, 'shots', ver, `${slug(p)}-${vp.name}.jpg`);
        const r = await capture(browser, `${base}${p}`, vp, ffc, { jpg });
        pngs[ver] = r.png;
        delete r.png;
        v[ver] = r;
      }
      if (pngs.main && pngs.pr)
        v.diff.mainVsPr = await diffPng(
          pngs.main,
          pngs.pr,
          path.join(out, 'diff', `main-pr-${slug(p)}-${vp.name}.png`),
        );
      if (pngs.live && pngs.main)
        v.diff.liveVsMain = await diffPng(
          pngs.live,
          pngs.main,
          path.join(out, 'diff', `live-main-${slug(p)}-${vp.name}.png`),
        );
      if (pngs.live && baselineDir) {
        const prior = path.join(baselineDir, 'shots', 'pr', `${slug(p)}-${vp.name}.png`);
        if (existsSync(prior))
          v.diff.liveVsBaselinePr = await diffPng(
            await readFile(prior),
            pngs.live,
            path.join(out, 'diff', `baseline-live-${slug(p)}-${vp.name}.png`),
          );
      }
      // Keep a lossless copy of the PR shot so a later "after" run can compare against it.
      if (pngs.pr)
        await writeFile(path.join(out, 'shots', 'pr', `${slug(p)}-${vp.name}.png`), pngs.pr);
      pg.viewports[vp.name] = v;
    }
    result.pages.push(pg);
  }
  await browser.close();
  for (const s of Object.values(servers)) s.close();

  result.flags = flagsFor(result);
  await writeFile(path.join(out, 'report.json'), JSON.stringify(result, null, 2));
  await writeFile(path.join(out, 'report.md'), renderMarkdown(result));
  console.log(`${repo}: ${result.pages.length} page(s), ${result.flags.length} flag(s)`);
  for (const f of result.flags) console.log(`  - ${f}`);
}

export function renderMarkdown(r) {
  const L = [`## ${r.repo}`, ''];
  if (r.liveUrl) L.push(`Live URL: ${r.liveUrl}`, '');
  L.push(r.flags.length ? '**Look at:**' : '**No flags.**');
  for (const f of r.flags) L.push(`- ${f}`);
  L.push(
    '',
    '| Page | View | main vs PR | live vs main | FFC images in PR |',
    '|---|---|---|---|---|',
  );
  for (const pg of r.pages)
    for (const [vp, v] of Object.entries(pg.viewports))
      L.push(
        `| ${pg.path} | ${vp} | ${v.diff.mainVsPr ?? '-'}% | ${v.diff.liveVsMain ?? '-'}% | ${(v.pr?.ffcImages || []).join(', ') || '-'} |`,
      );
  L.push('', 'Home page, desktop: live | main | PR', '');
  const cell = (ver) => `<img src="shots/${ver}/home-desktop.jpg" width="300" alt="${ver}">`;
  L.push(['live', 'main', 'pr'].map(cell).join(' '), '');
  L.push('Home page, phone: live | main | PR', '');
  L.push(
    ['live', 'main', 'pr']
      .map((v) => `<img src="shots/${v}/home-phone.jpg" width="150" alt="${v}">`)
      .join(' '),
    '',
  );
  return L.join('\n') + '\n';
}

if (process.argv[1] && import.meta.url === `file://${path.resolve(process.argv[1])}`) {
  main().catch((e) => {
    console.error(e);
    process.exit(1);
  });
}
