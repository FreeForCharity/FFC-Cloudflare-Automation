#!/usr/bin/env node
/**
 * sync-runtime-assets.mjs — mirror the assets a clone only asks for at runtime.
 *
 * httrack mirrors what it can see in the markup. Elementor / Essential Addons /
 * ElementsKit load their widget handlers as content-hashed webpack chunks whose
 * URLs are assembled in JavaScript, so they appear in no attribute and httrack
 * never fetches them. The clone looks complete and the widgets are dead — that
 * is exactly how slopestohope.org shipped with its counter stuck at 0.
 *
 * This closes the gap empirically rather than by parsing: serve the clone, drive
 * every page in a real browser, note which same-origin requests 404, fetch those
 * from the live origin, and repeat. Repetition is required — a freshly fetched
 * chunk routinely requests further chunks, so one pass is never enough. The loop
 * stops when a round discovers nothing new.
 *
 * Run it after clone-site-static.mjs and before integrate-clone-into-nextjs.mjs.
 * Read-only against the live site (GETs only); only the clone dir is written.
 *
 * Playwright is imported dynamically so this repo stays dependency-free; CI
 * installs it just before invoking this script (see workflow 702).
 *
 * Usage:
 *   node scripts/sync-runtime-assets.mjs --domain example.org --dir /tmp/clone/example.org
 *   node scripts/sync-runtime-assets.mjs --domain example.org --dir <dir> --max-rounds 8
 *
 * Exit codes:
 *   0  the mirror is stable (no assets missing, or all missing ones fetched)
 *   1  some assets could not be fetched from the live origin
 *   2  invalid usage / could not start
 */

import { createServer } from 'node:http';
import { readFile, writeFile, mkdir, readdir, rm, stat } from 'node:fs/promises';
import { join, dirname, extname, relative, resolve, isAbsolute, sep } from 'node:path';
import { existsSync } from 'node:fs';
import {
  isNonFatalMiss,
  ownOriginAssetPaths,
  decodeCfEmails,
  revealDiviAnimations,
  stripHostAnalytics,
  googleFontRefs,
  relativeAssetPaths,
  googleFontSourceUrls,
  localizeGstatic,
  relativeGstaticFontPaths,
  externalFontStylesheets,
  fontStylesheetLocalPath,
  localizeFontCss,
  rewriteFontStylesheetLinks,
  repairHttrackUrlConstructor,
} from './runtime-assets-lib.mjs';

function arg(name, def = undefined) {
  const i = process.argv.indexOf(`--${name}`);
  return i > -1 && process.argv[i + 1] ? process.argv[i + 1] : def;
}

const domain = arg('domain');
const dir = arg('dir');
const maxRounds = parseInt(arg('max-rounds', '6'), 10);

if (!domain || !dir) {
  console.error('Usage: --domain <apexDomain> --dir <cloneSiteRoot> [--max-rounds N]');
  process.exit(2);
}
if (!existsSync(dir)) {
  console.error(`[runtime-sync] clone dir not found: ${dir}`);
  process.exit(2);
}

const ORIGIN = `https://${domain}`;

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css',
  '.js': 'text/javascript',
  '.mjs': 'text/javascript',
  '.json': 'application/json',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.gif': 'image/gif',
  '.svg': 'image/svg+xml',
  '.webp': 'image/webp',
  '.avif': 'image/avif',
  '.ico': 'image/x-icon',
  '.woff': 'font/woff',
  '.woff2': 'font/woff2',
  '.ttf': 'font/ttf',
  '.eot': 'application/vnd.ms-fontobject',
  '.mp4': 'video/mp4',
  '.webm': 'video/webm',
};

// A FILE at p. httrack turns an unparsed srcset into fabricated paths, and one
// can be a directory named exactly like the real image (`x-169x300.jpg.webp/`,
// holding the 404 stub). The clone drops the stub but not the directory, so a
// plain existence check skipped the fetch and the server 404ed the "present"
// image (canadatokeywestcoastalrun.org, 6 smush-webp images, 2026-12-06).
async function exists(p) {
  try {
    return (await stat(p)).isFile();
  } catch {
    return false;
  }
}

/** Write an asset, first removing a fabricated directory standing at its path. */
async function writeAsset(dest, data) {
  const st = await stat(dest).catch(() => null);
  if (st?.isDirectory()) await rm(dest, { recursive: true, force: true });
  await mkdir(dirname(dest), { recursive: true });
  await writeFile(dest, data);
}

/**
 * Resolve a path inside `root`, or null if it escapes.
 *
 * Used for both serving and writing. A `startsWith(root)` prefix test is not
 * containment: join() normalises `..`, so `/../site2/x` under root `/tmp/site`
 * yields `/tmp/site2/x`, which still shares the prefix.
 *
 * This matters more on the write side. Asset paths come from URLs observed at
 * runtime, i.e. from the cloned site's own JavaScript - content we do not
 * control. A page requesting `/%2e%2e/%2e%2e/x` decodes to `../../x` and would
 * otherwise write a remotely-fetched file outside the clone directory.
 */
function resolveWithin(root, requestPath) {
  const abs = resolve(root, requestPath.replace(/^\/+/, ''));
  const rel = relative(resolve(root), abs);
  if (rel.startsWith('..') || isAbsolute(rel)) return null;
  return abs;
}

function startServer(root) {
  const server = createServer(async (req, res) => {
    try {
      let p = decodeURIComponent(req.url.split('?')[0]);
      if (p.endsWith('/')) p += 'index.html';
      const file = resolveWithin(root, p);
      if (!file) {
        res.writeHead(403).end();
        return;
      }
      const body = await readFile(file);
      res.writeHead(200, {
        'Content-Type': MIME[extname(file).toLowerCase()] || 'application/octet-stream',
      });
      res.end(body);
    } catch {
      res.writeHead(404, { 'Content-Type': 'text/plain' }).end('Not Found');
    }
  });
  return new Promise((resolve) => server.listen(0, () => resolve(server)));
}

/** Every .html/.css/.js/.json file under root (the clone's text). */
async function listTextFiles(root) {
  const out = [];
  async function walk(d) {
    for (const e of await readdir(d, { withFileTypes: true })) {
      const p = join(d, e.name);
      if (e.isDirectory()) await walk(p);
      else if (/\.(html?|css|m?js|json)$/i.test(e.name)) out.push(p);
    }
  }
  await walk(root);
  return out;
}

async function discoverPages(root) {
  const found = [];
  async function walk(d) {
    for (const e of await readdir(d, { withFileTypes: true })) {
      const p = join(d, e.name);
      if (e.isDirectory()) {
        if (e.name === '_next' || e.name === 'node_modules') continue;
        await walk(p);
      } else if (e.name === 'index.html') {
        const rel = relative(root, d).split(sep).filter(Boolean).join('/');
        found.push(rel ? `/${rel}/` : '/');
      }
    }
  }
  await walk(root);
  return found.sort((a, b) => a.split('/').length - b.split('/').length || a.localeCompare(b));
}

// Google Fonts serves woff2 only to a browser user agent.
const BROWSER_UA =
  'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36';

// Smush and similar plugins only serve a .webp copy to a client that says it
// takes image/webp. Send that Accept for .webp paths only: on any other path a
// content-negotiating server could hand back WebP/AVIF bytes for a .jpg, and
// the mirror would keep them under the wrong extension for good.
function headersFor(url) {
  const webp = /\.webp(?:$|[?#])/i.test(String(url));
  return webp
    ? { 'User-Agent': BROWSER_UA, Accept: 'image/webp,image/*;q=0.8,*/*;q=0.5' }
    : { 'User-Agent': BROWSER_UA };
}

// The verify gate's own probe identity; some hosts serve it where they loop a browser.
const HONEST_UA = 'ffc-clone (+https://github.com/FreeForCharity)';

/**
 * One fetch with the given headers. Returns { body, isText } only for a 200
 * that is the asset itself: never an HTML page, and for a .webp path only real
 * WebP bytes (a negotiating server may answer with the JPEG original, which
 * must not be kept under .webp). Else null.
 */
async function plainFetch(url, headers) {
  const res = await fetch(url, { headers, signal: AbortSignal.timeout(20000) });
  const type = res.headers.get('content-type') || '';
  if (!res.ok || /^text\/html\b/i.test(type)) {
    await res.body?.cancel().catch(() => {});
    return null;
  }
  const buf = Buffer.from(await res.arrayBuffer());
  if (/\.webp(?:$|[?#])/i.test(String(url))) {
    const isWebp =
      buf.length >= 12 &&
      buf.toString('latin1', 0, 4) === 'RIFF' &&
      buf.toString('latin1', 8, 12) === 'WEBP';
    return isWebp ? { body: buf, isText: false } : null;
  }
  const isText = /javascript|css|json|xml|svg/.test(type);
  return { body: isText ? buf.toString('utf8') : buf, isText };
}

async function fetchWithRetry(url, attempts = 4) {
  let lastErr;
  for (let i = 0; i < attempts; i++) {
    try {
      // A browser UA: WordPress security plugins 403 a bot UA on plugin files
      // the live page loads fine (instituteofforgiveness.org, 2026-12-06).
      const res = await fetch(url, {
        headers: headersFor(url),
        signal: AbortSignal.timeout(60000),
      });
      if (!res.ok) {
        await res.body?.cancel().catch(() => {});
        const err = new Error(`HTTP ${res.status}`);
        // A 404 or 410 will not change on a retry; skip the backoff.
        if (res.status === 404 || res.status === 410) {
          lastErr = err;
          break;
        }
        throw err;
      }
      const type = res.headers.get('content-type') || '';
      const isText = /javascript|css|json|xml|svg/.test(type);
      return {
        body: isText ? await res.text() : Buffer.from(await res.arrayBuffer()),
        isText,
      };
    } catch (err) {
      lastErr = err;
      if (i < attempts - 1) await new Promise((r) => setTimeout(r, 1500 * 2 ** i));
    }
  }
  // undici says only "fetch failed". Walk the redirects by hand once so the
  // report names what the origin really does: a 404 behind a redirect, or a
  // redirect loop (canadatokeywestcoastalrun.org smush-webp images, 2026-12-06),
  // is a reference already broken on the live site, not a capture failure.
  // A loop for our request is not always a loop for everyone. The webp Accept
  // can send a Smush rewrite into one, and a host's bot challenge can loop a
  // browser UA that never runs its script, while the same file is served to a
  // plain request and to an honest bot UA (the verify gate's source probe got
  // HTTP 200; canadatokeywestcoastalrun.org, 2026-12-06). Try those once each.
  if (/fetch failed/i.test(String(lastErr?.message))) {
    const alternates = [
      ...(headersFor(url).Accept ? [{ 'User-Agent': BROWSER_UA }] : []),
      { 'User-Agent': HONEST_UA },
    ];
    for (const headers of alternates) {
      const got = await plainFetch(url, headers).catch(() => null);
      if (got) return got;
    }
  }
  if (/fetch failed/i.test(String(lastErr?.message))) {
    const why = await diagnoseOrigin(url).catch(() => null);
    if (why) throw new Error(why);
  }
  throw lastErr;
}

/**
 * Follow up to 20 redirects by hand (undici's own limit), carrying cookies the
 * way a browser would, so a cookie-gated redirect is not mistaken for a loop.
 * Returns 'HTTP <code>' or 'redirect loop on the origin', else null.
 */
async function diagnoseOrigin(url) {
  const visited = new Set();
  const cookies = new Map();
  let cur = url;
  for (let hop = 0; hop < 20; hop++) {
    const jar = [...cookies].map(([k, v]) => `${k}=${v}`).join('; ');
    const key = `${cur}\n${jar}`;
    if (visited.has(key)) return 'redirect loop on the origin';
    visited.add(key);
    const res = await fetch(cur, {
      redirect: 'manual',
      headers: jar ? { ...headersFor(cur), Cookie: jar } : headersFor(cur),
      signal: AbortSignal.timeout(20000),
    });
    await res.body?.cancel().catch(() => {});
    for (const c of res.headers.getSetCookie?.() ?? []) {
      const [pair] = c.split(';');
      const i = pair.indexOf('=');
      if (i > 0) cookies.set(pair.slice(0, i).trim(), pair.slice(i + 1).trim());
    }
    const loc = res.headers.get('location');
    if (res.status >= 300 && res.status < 400 && loc) {
      cur = new URL(loc, cur).href;
      continue;
    }
    return res.ok ? null : `HTTP ${res.status}`;
  }
  return 'redirect loop on the origin';
}

/**
 * Strip the legacy scheme+host from absolute URLs in a fetched text asset,
 * leaving the path. Handles the JSON-escaped form (`https:\/\/host\/x`) too,
 * where the leading `\/` belongs to the path and must survive.
 */
function localizeLegacy(text) {
  return text.replace(
    new RegExp(
      `(?:https?:)?(?:\\\\?/|\\\\u002[fF]|&#x0*2[fF];|&#0*47;){2}(?:www\\.)?${domain.replace(/\./g, '\\.')}(?![a-z0-9.-])`,
      'gi',
    ),
    '',
  );
}

async function collectMisses(origin, browser, pages) {
  const misses = new Set();
  for (const path of pages) {
    const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
    const tab = await ctx.newPage();

    const note = (url) => {
      if (!url.startsWith(origin)) return;
      const u = new URL(url);
      misses.add(u.pathname + u.search);
    };
    tab.on('requestfailed', (r) => note(r.url()));
    tab.on('response', (r) => {
      if (r.status() === 404) note(r.url());
    });

    try {
      await tab.goto(origin + path, { waitUntil: 'load', timeout: 45000 });
      await tab.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
      await tab.waitForTimeout(2000);
      await tab.evaluate(() => window.scrollTo(0, 0));
      await tab.waitForTimeout(500);
    } catch {
      /* a page that fails to load simply yields no misses */
    }
    await ctx.close();
  }
  return misses;
}

async function main() {
  let chromium;
  try {
    ({ chromium } = await import('playwright'));
  } catch {
    console.error(
      '[runtime-sync] playwright is not installed.\n' +
        '        This repo is intentionally dependency-free; install it just for this run:\n' +
        '          npm i --no-save playwright && npx playwright install --with-deps chromium',
    );
    process.exit(2);
  }

  const server = await startServer(dir);
  const origin = `http://127.0.0.1:${server.address().port}`;
  const pages = await discoverPages(dir);
  console.error(`[runtime-sync] ${pages.length} page(s) in ${dir}`);

  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM_PATH || undefined,
  });

  const fetched = [];
  const unavailable = [];
  const staticUnavailable = [];
  const seen = new Set();

  // Static pass: absolute own-origin references the browser never requests
  // (fonts inside unparsed CSS). Fetch each missing file, then make every such
  // reference root-relative so the copy cannot call back to the old host.
  const textFiles = await listTextFiles(dir);
  const staticPaths = new Set();
  for (const f of textFiles) {
    const text = await readFile(f, 'utf8');
    for (const p of ownOriginAssetPaths(text, domain)) staticPaths.add(p);
    if (/\.html?$/i.test(f)) {
      const rel = relative(dir, dirname(f)).split(sep).filter(Boolean).join('/');
      for (const p of relativeAssetPaths(text, rel ? `/${rel}/` : '/')) staticPaths.add(p);
    }
  }
  for (const pathOnly of staticPaths) {
    let dest;
    try {
      dest = resolveWithin(dir, decodeURIComponent(pathOnly));
    } catch {
      dest = null; // malformed %-escape: not fetchable, left to the gate
    }
    if (!dest) {
      staticUnavailable.push(`${pathOnly} (refused: unresolvable or escapes clone directory)`);
      continue;
    }
    if (await exists(dest)) {
      seen.add(pathOnly);
      continue;
    }
    try {
      const { body, isText } = await fetchWithRetry(ORIGIN + pathOnly);
      const payload = isText ? localizeLegacy(body) : body;
      await writeAsset(dest, Buffer.isBuffer(payload) ? payload : Buffer.from(payload, 'utf8'));
      fetched.push(pathOnly);
      // Only a success is "seen": a failed static fetch must not hide the same
      // path from the browser pass, where a confirmed miss stays fatal.
      seen.add(pathOnly);
      console.error(`   + ${pathOnly} (static reference)`);
    } catch (err) {
      // Not fatal here: the browser never asked for it, so a miss may be a dead
      // reference on an old page (instituteofforgiveness.org: plugin CSS a browser
      // gets 404 for, the runner 403). verify-no-legacy is the real check: if a page
      // does load it, the gate reports it as missing.
      staticUnavailable.push(`${pathOnly} (${err.message})`);
      console.error(`   ! ${pathOnly} (${err.message}; static reference, left to the gate)`);
    }
  }
  // Google Fonts stylesheets httrack renamed but could not fetch (Google 403s
  // its user agent): fetch the real stylesheet and its font files, self-hosted.
  const fontRefs = new Map();
  for (const f of textFiles) {
    for (const r of googleFontRefs(await readFile(f, 'utf8'))) {
      if (!fontRefs.has(r.file)) fontRefs.set(r.file, r.query);
    }
  }
  for (const [file, query] of fontRefs) {
    const dest = resolveWithin(dir, file);
    if (!dest || (await exists(dest))) continue;
    let src = '';
    try {
      // The API guessed from the renamed file first; on a 400 the other one,
      // since each rejects the other's query syntax.
      let res = null;
      for (const u of googleFontSourceUrls(file, query)) {
        src = u;
        res = await fetch(u, { headers: { 'User-Agent': BROWSER_UA } });
        if (res.status !== 400) break;
      }
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const { css, urls, paths } = localizeGstatic(await res.text());
      for (const u of urls) {
        const fontDest = resolveWithin(dir, paths[u].slice(1));
        if (!fontDest || (await exists(fontDest))) continue;
        const { body } = await fetchWithRetry(u);
        await writeAsset(fontDest, Buffer.isBuffer(body) ? body : Buffer.from(body));
      }
      await writeAsset(dest, css);
      fetched.push(`/${file}`);
      console.error(`   + /${file} (Google Fonts, ${urls.length} font file(s) self-hosted)`);
    } catch (err) {
      unavailable.push(`/${file} (${err.message})`);
      console.error(`   ! /${file} from ${src} (${err.message})`);
    }
  }

  // Font files the pages name directly. Divi inlines its Google Fonts as
  // @font-face rules with absolute fonts.gstatic.com URLs, and httrack's
  // relative rewrite of some of them points at files it never saved; Forminator
  // links a fonts.bunny.net stylesheet. Each kept the copy loading fonts from a
  // third party on every page (veterans.onlineimpacts.org, 2026-12-13). Fetch
  // them; only a file that arrived has its reference rewritten.
  const fontFiles = new Map(); // absolute url -> root-relative local path
  const fontFileOk = new Set();
  const fontCss = {}; // absolute stylesheet url -> root-relative local path
  for (const f of textFiles) {
    if (!/\.(?:html?|css)$/i.test(f)) continue;
    const text = await readFile(f, 'utf8');
    const { urls, paths } = localizeGstatic(text);
    for (const u of urls) fontFiles.set(u, paths[u]);
    for (const p of relativeGstaticFontPaths(text)) {
      fontFiles.set(`https://fonts.gstatic.com${p}`, `/fonts.gstatic.com${p}`);
    }
    if (!/\.html?$/i.test(f)) continue;
    for (const url of externalFontStylesheets(text)) {
      if (fontCss[url] !== undefined) continue;
      fontCss[url] = null;
      try {
        const res = await fetch(url, {
          headers: { 'User-Agent': BROWSER_UA },
          signal: AbortSignal.timeout(30000),
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const cssText = await res.text();
        const loc = localizeFontCss(cssText);
        const got = new Set();
        for (const u of loc.urls) {
          const dest = resolveWithin(dir, loc.paths[u].slice(1));
          if (!dest) continue;
          if (!(await exists(dest))) {
            const { body } = await fetchWithRetry(u);
            await writeAsset(dest, Buffer.isBuffer(body) ? body : Buffer.from(body));
          }
          got.add(u);
        }
        const local = fontStylesheetLocalPath(url);
        const cssDest = resolveWithin(dir, local.slice(1));
        if (!cssDest) throw new Error('refused: escapes clone directory');
        await writeAsset(cssDest, localizeFontCss(cssText, (u) => got.has(u)).css);
        fontCss[url] = local;
        fetched.push(local);
        console.error(`   + ${local} (from ${url}, ${got.size} font file(s) self-hosted)`);
      } catch (err) {
        // Not fatal: the page keeps the live link, and the gate names it.
        staticUnavailable.push(`${url} (font stylesheet: ${err.message})`);
        console.error(`   ! font stylesheet ${url} (${err.message})`);
      }
    }
  }
  for (const [url, local] of fontFiles) {
    const dest = resolveWithin(dir, local.slice(1));
    if (!dest) continue;
    if (await exists(dest)) {
      fontFileOk.add(url);
      continue;
    }
    try {
      const { body } = await fetchWithRetry(url);
      await writeAsset(dest, Buffer.isBuffer(body) ? body : Buffer.from(body));
      fontFileOk.add(url);
      fetched.push(local);
    } catch (err) {
      staticUnavailable.push(`${url} (font file: ${err.message})`);
      console.error(`   ! ${url} (${err.message})`);
    }
  }
  if (fontFiles.size) {
    console.error(
      `[runtime-sync] font files named by pages: ${fontFileOk.size} of ${fontFiles.size} self-hosted`,
    );
  }
  const fontLinks = Object.fromEntries(Object.entries(fontCss).filter(([, v]) => v));

  let emailPages = 0;
  for (const f of textFiles) {
    const before = await readFile(f, 'utf8');
    let after = staticPaths.size ? localizeLegacy(before) : before;
    if (/\.(?:html?|css)$/i.test(f)) after = localizeGstatic(after, (u) => fontFileOk.has(u)).css;
    if (/\.(?:m?js|html?)$/i.test(f)) after = repairHttrackUrlConstructor(after);
    // Cloudflare Email Obfuscation only works at the old edge; decode it here.
    if (/\.html?$/i.test(f)) {
      after = revealDiviAnimations(stripHostAnalytics(after));
      after = rewriteFontStylesheetLinks(after, fontLinks);
      const decoded = decodeCfEmails(after);
      if (decoded !== after) emailPages++;
      after = decoded;
    }
    if (after !== before) await writeFile(f, after);
  }
  if (staticPaths.size) {
    console.error(
      `[runtime-sync] static pass: ${staticPaths.size} own-origin reference(s) localized`,
    );
  }
  if (emailPages) {
    console.error(`[runtime-sync] decoded Cloudflare-obfuscated emails in ${emailPages} page(s)`);
  }

  for (let round = 1; round <= maxRounds; round++) {
    const misses = await collectMisses(origin, browser, pages);
    const fresh = [...misses].filter((m) => !seen.has(m));
    if (!fresh.length) {
      console.error(`[runtime-sync] round ${round}: nothing new — mirror is stable.`);
      break;
    }
    console.error(`[runtime-sync] round ${round}: ${fresh.length} missing asset(s)`);

    for (const miss of fresh) {
      seen.add(miss);
      const pathOnly = miss.split('?')[0];
      let decoded;
      try {
        decoded = decodeURIComponent(pathOnly);
      } catch {
        unavailable.push(`${pathOnly} (refused: malformed percent-escape)`);
        console.error(`   ! ${pathOnly} (refused: malformed percent-escape)`);
        continue;
      }
      const dest = resolveWithin(dir, decoded);
      if (!dest) {
        // The clone's own JavaScript asked for a path outside the clone dir.
        // Never fetch-and-write that; record it and move on.
        unavailable.push(`${pathOnly} (refused: escapes clone directory)`);
        console.error(`   ! ${pathOnly} (refused: escapes clone directory)`);
        continue;
      }
      if (await exists(dest)) continue;
      try {
        const { body, isText } = await fetchWithRetry(ORIGIN + miss);
        const payload = isText ? localizeLegacy(body) : body;
        await writeAsset(dest, Buffer.isBuffer(payload) ? payload : Buffer.from(payload, 'utf8'));
        fetched.push(pathOnly);
        console.error(`   + ${pathOnly}`);
      } catch (err) {
        unavailable.push(`${pathOnly} (${err.message})`);
        console.error(`   ! ${pathOnly} (${err.message})`);
      }
    }
  }

  await browser.close();
  server.close();

  const report = { domain, fetched: fetched.length, unavailable, staticUnavailable };
  await writeFile(join(dir, '..', 'runtime-assets-report.json'), JSON.stringify(report, null, 2));
  console.error('[runtime-sync] ' + JSON.stringify(report, null, 2));

  // A 404 on the live origin means the reference is already broken upstream —
  // worth reporting, but there is nothing to mirror and it is not this script's
  // failure. Anything else is.
  // /cdn-cgi/ edge endpoints and httrack's external-host directories are not
  // fetchable from the origin either; see runtime-assets-lib.mjs.
  if (unavailable.some((u) => !isNonFatalMiss(u, domain))) process.exitCode = 1;
}

main().catch((err) => {
  console.error(err);
  process.exit(2);
});
