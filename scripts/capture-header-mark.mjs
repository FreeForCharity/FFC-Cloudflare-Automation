#!/usr/bin/env node
/**
 * capture-header-mark.mjs: render a site's home page and save the mark at the
 * start of its header logo (the image, SVG or styled shape inside the link to
 * the home page) as a PNG, so the site's tab and app icons can be made from
 * the charity's OWN mark instead of Free For Charity's or a generic one.
 *
 * Clarke, 2026-12-13, on theafghanistanaffairs.org: "the Logo ICO is wrong and
 * using mine vs the one the site has in its header". That site's mark is a CSS
 * diamond, not an image file, which is why this renders the page rather than
 * looking for a logo file.
 *
 * Usage:
 *   node scripts/capture-header-mark.mjs --site <static export dir or URL> --out mark.png \
 *     [--manifest assets/site-placeholders/manifest.json]
 *
 * With --manifest, a header image that is still Free For Charity's logo (or a
 * neutral placeholder) is not the charity's mark: exit 3, like no mark.
 *
 * Exit 0 with mark.png written; exit 3 when the header has no mark separate
 * from its text (the caller then falls back to a monogram); exit 2 on usage.
 * Prints a JSON line: {"found":true,"kind":"img|svg|shape","width":..,"height":..}.
 */
import { createServer } from 'node:http';
import { createHash } from 'node:crypto';
import { existsSync } from 'node:fs';
import { readFile, stat, writeFile } from 'node:fs/promises';
import path from 'node:path';

function arg(name, def = undefined) {
  const i = process.argv.indexOf(`--${name}`);
  return i > -1 && process.argv[i + 1] !== undefined ? process.argv[i + 1] : def;
}

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css',
  '.js': 'application/javascript',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
  '.woff': 'font/woff',
  '.woff2': 'font/woff2',
  '.otf': 'font/otf',
  '.ttf': 'font/ttf',
};

function serve(root) {
  const resolved = path.resolve(root);
  const server = createServer(async (req, res) => {
    try {
      let p = path.join(resolved, decodeURIComponent(new URL(req.url, 'http://x').pathname));
      if (!p.startsWith(resolved)) throw new Error('escape');
      let s = await stat(p).catch(() => null);
      if (s && s.isDirectory()) {
        p = path.join(p, 'index.html');
        s = await stat(p).catch(() => null);
      }
      if (!s) {
        res.writeHead(404);
        return res.end();
      }
      res.writeHead(200, {
        'content-type': MIME[path.extname(p).toLowerCase()] || 'application/octet-stream',
      });
      res.end(await readFile(p));
    } catch {
      res.writeHead(400);
      res.end();
    }
  });
  return new Promise((r) => server.listen(0, '127.0.0.1', () => r(server)));
}

async function main() {
  const site = arg('site');
  const out = arg('out');
  if (!site || !out) {
    console.error('Usage: --site <dir or URL> --out <file.png>');
    process.exit(2);
  }
  let server = null;
  let url = site;
  if (!/^https?:\/\//.test(site)) {
    server = await serve(site);
    url = `http://127.0.0.1:${server.address().port}/`;
  }
  const { chromium } = await import('playwright');
  const browser = await chromium.launch({ args: ['--no-sandbox'] });
  const page = await browser.newPage({
    viewport: { width: 1280, height: 800 },
    deviceScaleFactor: 4,
  });
  try {
    await page.goto(url, { waitUntil: 'networkidle', timeout: 45000 });
  } catch {
    await page.waitForLoadState('load').catch(() => {});
  }
  // Find the mark: inside the header's link to the home page, the first image or
  // SVG; else the first element that has a visible box but no text of its own.
  const found = await page.evaluate(() => {
    const header =
      document.querySelector('header, [role=banner], #header, .site-header') || document.body;
    const links = [...header.querySelectorAll('a[href]')].filter((a) => {
      try {
        const u = new URL(a.href, location.href);
        return (
          u.origin === location.origin &&
          /^\/?(index\.html)?$/.test(u.pathname.replace(/^\/[^/]*\/$/, '/'))
        );
      } catch {
        return false;
      }
    });
    const link = links[0];
    if (!link) return null;
    const visible = (el) => {
      const r = el.getBoundingClientRect();
      return r.width >= 8 && r.height >= 8;
    };
    const tag = (el, kind) => {
      el.setAttribute('data-ffc-mark', '1');
      const r = el.getBoundingClientRect();
      return { kind, width: Math.round(r.width), height: Math.round(r.height) };
    };
    const img = [...link.querySelectorAll('img, svg, picture')].find(visible);
    if (img) return tag(img, img.tagName.toLowerCase() === 'svg' ? 'svg' : 'img');
    const shape = [...link.querySelectorAll('*')].find(
      (el) => visible(el) && !el.textContent.trim() && el.children.length === 0,
    );
    if (shape) return tag(shape, 'shape');
    return null;
  });
  if (!found) {
    console.log(JSON.stringify({ found: false }));
    await browser.close();
    server?.close();
    process.exit(3);
  }
  // The charity's name, for a site whose config does not hold one: the logo's
  // alt text, else the site name the page declares, else its title before " | ".
  const info = await page.evaluate(() => {
    const mark = document.querySelector('[data-ffc-mark="1"]');
    const clean = (t) => (t || '').replace(/\s+/g, ' ').trim();
    const alt = clean(
      mark.getAttribute('alt') ||
        mark.getAttribute('aria-label') ||
        mark.closest('a')?.getAttribute('aria-label'),
    );
    const og = clean(document.querySelector('meta[property="og:site_name"]')?.content);
    const title = clean(document.title.split(/\s+[|\u2013\u2014-]\s+/)[0]);
    const bad = /^(logo|home|site logo|header logo|image|untitled)$/i;
    const name =
      [og, alt.replace(/\s+logo$/i, ''), title].find(
        (t) => t && t.length >= 3 && t.length <= 80 && !bad.test(t),
      ) || '';
    const description = clean(document.querySelector('meta[name="description"]')?.content).slice(
      0,
      300,
    );
    return { name, description };
  });
  // Show ONLY the mark: hide every other element and clear the backgrounds of
  // the mark's ancestors, so the screenshot below is the mark on transparency.
  // (Padding a clip around a wide logo used to take in the header and hero
  // behind it: hclwellness, shawspousesclub, 2026-12-14.)
  await page.evaluate(() => {
    const mark = document.querySelector('[data-ffc-mark="1"]');
    for (const el of document.body.querySelectorAll('*')) {
      if (el === mark || mark.contains(el)) continue;
      if (el.contains(mark)) {
        el.style.setProperty('background', 'transparent', 'important');
        el.style.setProperty('box-shadow', 'none', 'important');
        el.style.setProperty('border-color', 'transparent', 'important');
        el.style.setProperty('color', 'transparent', 'important');
      } else el.style.setProperty('visibility', 'hidden', 'important');
    }
    for (const el of [document.documentElement, document.body]) {
      el.style.setProperty('background', 'transparent', 'important');
      el.style.setProperty('color', 'transparent', 'important');
    }
    const style = document.createElement('style');
    style.textContent = '*::before,*::after{visibility:hidden!important}';
    document.head.append(style);
  });
  const el = page.locator('[data-ffc-mark="1"]').first();
  if (found.kind === 'img' && arg('manifest') && existsSync(arg('manifest'))) {
    const manifestFile = arg('manifest');
    const known = new Set();
    const m = JSON.parse(await readFile(manifestFile, 'utf8'));
    for (const list of Object.values(m.files || {})) for (const h of list) known.add(h);
    for (const rel of Object.keys(m.files || {})) {
      const p = path.join(path.dirname(manifestFile), rel);
      if (existsSync(p))
        known.add(
          createHash('sha256')
            .update(await readFile(p))
            .digest('hex'),
        );
    }
    const src = await el.evaluate((e) =>
      e.tagName === 'IMG' ? e.currentSrc || e.src : e.querySelector('img')?.currentSrc || '',
    );
    if (src) {
      try {
        const r = await page.request.get(src);
        if (
          r.ok() &&
          known.has(
            createHash('sha256')
              .update(await r.body())
              .digest('hex'),
          )
        ) {
          console.log(
            JSON.stringify({
              found: false,
              reason: "the header logo is still FFC's or a placeholder",
            }),
          );
          await browser.close();
          server?.close();
          process.exit(3);
        }
      } catch {}
    }
  }
  // Pad so rotated shapes (a diamond) are not clipped at their corners; an
  // image or SVG needs only a hairline.
  const box = await el.boundingBox();
  const pad = found.kind === 'shape' ? Math.max(box.width, box.height) * 0.25 : 2;
  await page.screenshot({
    path: out,
    omitBackground: true,
    clip: {
      x: box.x - pad,
      y: box.y - pad,
      width: box.width + 2 * pad,
      height: box.height + 2 * pad,
    },
  });
  await writeFile(`${out}.json`, JSON.stringify({ ...found, ...info }));
  console.log(JSON.stringify({ found: true, ...found, ...info }));
  await browser.close();
  server?.close();
}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});
