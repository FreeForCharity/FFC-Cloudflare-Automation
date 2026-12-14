#!/usr/bin/env node
/**
 * Rerun 3: final check after the second pass.
 * TEMP (not for merge): feature-by-feature review of a live legacy site against its
 * BUILT static copy (out/), on desktop and on a phone. Goes past the side-by-side:
 * menus, mobile menu toggles, sliders, accordions/toggles, tabs, galleries, forms and
 * where they post, fonts actually rendered, console errors, failed requests, third-party
 * hosts, broken images after scrolling, internal links, mailto/tel/donate links, meta
 * tags, cookie banner + accept, policy pages, 404, horizontal overflow, pixel diff.
 *
 * Usage: node scripts/tmp-feature-review.mjs --domain x.org --copy-dir copy/out --out dir
 *        [--old-ip 192.64.86.202]
 */
import { createServer } from 'node:http';
import { readFile, readdir, stat, mkdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { chromium, devices } from 'playwright';
import { PNG } from 'pngjs';
import pixelmatch from 'pixelmatch';

const arg = (n, d) => {
  const i = process.argv.indexOf(`--${n}`);
  return i > -1 ? process.argv[i + 1] : d;
};
const domain = arg('domain');
const copyDir = path.resolve(arg('copy-dir'));
const out = arg('out', 'review-out');
const oldIp = arg('old-ip', '');
const copyUrl = (arg('copy-url', '') || '').replace(/\/$/, '');
const live = `https://${domain}`;

const MIME = {
  '.html': 'text/html; charset=utf-8', '.css': 'text/css', '.js': 'application/javascript',
  '.mjs': 'application/javascript', '.json': 'application/json', '.png': 'image/png',
  '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.gif': 'image/gif', '.webp': 'image/webp',
  '.avif': 'image/avif', '.svg': 'image/svg+xml', '.ico': 'image/x-icon', '.woff': 'font/woff',
  '.woff2': 'font/woff2', '.ttf': 'font/ttf', '.otf': 'font/otf', '.eot': 'application/vnd.ms-fontobject',
  '.txt': 'text/plain', '.xml': 'application/xml', '.pdf': 'application/pdf', '.mp4': 'video/mp4',
  '.webm': 'video/webm', '.mp3': 'audio/mpeg',
};

async function listPages(root) {
  const pages = [];
  async function walk(dir) {
    for (const e of await readdir(dir, { withFileTypes: true })) {
      const p = path.join(dir, e.name);
      if (e.isDirectory()) {
        if (/^(wp-content|wp-includes|wp-json|_next|_ffc-assets|feed|fonts\.g\w+\.com|[a-z0-9-]+\.(com|net|org|io))$/i.test(e.name)) continue;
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

// Serve out/ the way GitHub Pages does: dir -> index.html, x -> x.html, else 404.html with 404.
function startServer(root) {
  const server = createServer(async (req, res) => {
    try {
      const u = new URL(req.url, 'http://x');
      let rel = decodeURIComponent(u.pathname);
      let p = path.join(root, rel);
      if (!p.startsWith(root)) throw new Error('escape');
      let s = await stat(p).catch(() => null);
      if (s && s.isDirectory()) {
        if (!rel.endsWith('/')) { res.writeHead(301, { location: rel + '/' + u.search }); return res.end(); }
        p = path.join(p, 'index.html');
        s = await stat(p).catch(() => null);
      }
      if (!s) { const h = p + '.html'; s = await stat(h).catch(() => null); if (s) p = h; }
      if (!s) {
        const nf = await readFile(path.join(root, '404.html')).catch(() => Buffer.from('not found'));
        res.writeHead(404, { 'content-type': 'text/html; charset=utf-8' });
        return res.end(nf);
      }
      res.writeHead(200, { 'content-type': MIME[path.extname(p).toLowerCase()] || 'application/octet-stream' });
      res.end(await readFile(p));
    } catch {
      res.writeHead(400); res.end('bad');
    }
  });
  return new Promise((r) => server.listen(0, '127.0.0.1', () => r(server)));
}

const slug = (p) => (p === '/' ? 'home' : p.replace(/^\/|\/$/g, '').replace(/[^a-zA-Z0-9]+/g, '_')).slice(0, 80);

// Everything measured inside the page. Runs identically on live and copy.
async function facts(page) {
  return page.evaluate(async () => {
    const vis = (el) => {
      if (!el) return false;
      const r = el.getBoundingClientRect();
      const cs = getComputedStyle(el);
      return r.width > 2 && r.height > 2 && cs.visibility !== 'hidden' && cs.display !== 'none' && Number(cs.opacity) > 0.05;
    };
    const norm = (h) => { try { const u = new URL(h, location.href); return (u.host === location.host ? '' : u.host) + u.pathname.replace(/\/+$/, '/') ; } catch { return h; } };
    const all = (s) => [...document.querySelectorAll(s)];
    const fam = (el) => (el ? getComputedStyle(el).fontFamily.split(',')[0].replace(/["']/g, '').trim() : null);
    const fontInfo = {};
    for (const [k, s] of [['body', 'body'], ['h1', 'h1'], ['h2', 'h2'], ['nav', 'nav a, header a, .menu a'], ['p', 'p']]) {
      const el = document.querySelector(s);
      const f = fam(el);
      let rendered = null;
      try { rendered = f ? document.fonts.check(`16px "${f}"`) : null; } catch {}
      fontInfo[k] = { family: f, loadedFace: [...document.fonts].some((ff) => ff.family.replace(/["']/g, '') === f && ff.status === 'loaded'), check: rendered };
    }
    const header = document.querySelector('header, #main-header, .site-header, #masthead, .et-l--header, .elementor-location-header, nav') || document.body;
    const navLinks = [...new Set([...header.querySelectorAll('a[href]')].filter(vis).map((a) => (a.innerText || a.getAttribute('aria-label') || '').trim().replace(/\s+/g, ' ')).filter(Boolean))].slice(0, 40);
    const forms = all('form').map((f) => ({
      action: f.getAttribute('action') || '',
      method: (f.getAttribute('method') || 'get').toLowerCase(),
      cls: (f.className || '') + ' ' + (f.id || '') + ' ' + (f.parentElement?.className || ''),
      fields: [...f.querySelectorAll('input:not([type=hidden]):not([type=submit]),textarea,select')].map((i) => i.name || i.type).slice(0, 12),
      submit: (f.querySelector('[type=submit],button')?.innerText || f.querySelector('[type=submit]')?.value || '').trim().slice(0, 40),
      visible: vis(f),
    }));
    const W = {
      slider: '.et_pb_slider,.swiper,.swiper-container,.slick-slider,.owl-carousel,.elementor-slides,.n2-section-smartslider,.rev_slider,.metaslider,.flexslider,.carousel,.splide,.wp-block-jetpack-slideshow,.elementor-image-carousel',
      toggle: '.et_pb_toggle,.et_pb_accordion,.elementor-accordion,.elementor-toggle,details,.accordion,.wp-block-details,.e-n-accordion',
      tabs: '.et_pb_tabs,.elementor-tabs,.e-n-tabs,.tabs,[role=tablist]',
      gallery: '.et_pb_gallery,.gallery,.wp-block-gallery,.elementor-gallery,.envira-gallery,.ngg-galleryoverview,.foogallery,.tiled-gallery',
      lightbox: 'a[data-lightbox],a.mfp-image,a[data-elementor-open-lightbox],.et_pb_lightbox_image,a[rel^=lightbox],a.fancybox,a[data-fancybox],a.glightbox',
      map: 'iframe[src*="google.com/maps"],iframe[src*="maps.google"],.et_pb_map,.elementor-widget-google_maps,.wpgmza_map,.leaflet-container',
      video: 'iframe[src*="youtu"],iframe[data-src*="youtu"],iframe[src*="vimeo"],video,.et_pb_video,.elementor-widget-video',
      counter: '.et_pb_number_counter,.et_pb_circle_counter,.elementor-counter,.counter',
      popup: '.pum,.elementor-popup-modal,.et_pb_section.popup,.modal',
      search: 'form[role=search],input[type=search],.et_pb_search,.search-form',
      calendar: '.tribe-events,.fc,.mec-wrap,.etn-event-item,.etn-schedule-wrap,.simcal-calendar',
      social: 'a[href*="facebook.com"],a[href*="instagram.com"],a[href*="twitter.com"],a[href*="x.com/"],a[href*="linkedin.com"],a[href*="youtube.com"],a[href*="tiktok.com"]',
      animated: '.et_animated,.elementor-invisible,.wow,[data-aos],.animated',
      mobileToggle: '.mobile_menu_bar,.mobile_nav,.et_mobile_nav_menu,.menu-toggle,.elementor-menu-toggle,.wp-block-navigation__responsive-container-open,.hamburger,.navbar-toggler,button[aria-controls*=menu],button[aria-label*=enu],.mobile-menu-toggle,.toggle-menu,.ast-mobile-menu-trigger-minimal,.menu-toggle-open',
    };
    const widgets = {};
    for (const [k, s] of Object.entries(W)) {
      const els = all(s);
      widgets[k] = { count: els.length, visible: els.filter(vis).length };
    }
    const imgs = all('img');
    const bgBroken = [];
    const links = all('a[href]').map((a) => a.getAttribute('href'));
    const abs = (h) => { try { return new URL(h, location.href); } catch { return null; } };
    const internal = [], external = [], mailto = [], tel = [], donate = [];
    for (const h of links) {
      if (!h || h.startsWith('#') || h.startsWith('javascript')) continue;
      if (h.startsWith('mailto:')) { mailto.push(h.slice(7).split('?')[0].toLowerCase()); continue; }
      if (h.startsWith('tel:')) { tel.push(h.slice(4).replace(/\D/g, '')); continue; }
      const u = abs(h); if (!u) continue;
      const host = u.hostname.replace(/^www\./, '');
      if (/paypal|zeffy|givebutter|donorbox|givelively|stripe|square|venmo|cash\.app|networkforgood|classy|gofundme|bloomerang|kindful|flipcause|qgiv|paypal\.me/i.test(host + u.pathname)) donate.push(host + u.pathname.replace(/\/+$/, ''));
      if (u.host === location.host) internal.push(u.pathname + (u.search || ''));
      else if (/^https?:$/.test(u.protocol)) external.push(host + u.pathname.replace(/\/+$/, ''));
    }
    const text = (document.body?.innerText || '').replace(/\s+/g, ' ').trim();
    const meta = (n) => document.querySelector(`meta[name="${n}"],meta[property="${n}"]`)?.getAttribute('content') || '';
    return {
      title: document.title,
      description: meta('description'),
      ogImage: meta('og:image'),
      canonical: document.querySelector('link[rel=canonical]')?.href || '',
      favicon: document.querySelector('link[rel~=icon]')?.href || '',
      lang: document.documentElement.lang,
      h1: all('h1').map((h) => h.innerText.trim()).slice(0, 3),
      textLength: text.length,
      textSample: text.slice(0, 400),
      words: [...new Set(text.toLowerCase().match(/[a-z]{4,}/g) || [])],
      fontInfo,
      navLinks,
      forms,
      widgets,
      images: imgs.length,
      brokenImages: imgs.filter((i) => i.complete && i.naturalWidth === 0 && (i.currentSrc || i.src)).map((i) => (i.currentSrc || i.src).slice(0, 160)).slice(0, 15),
      notLoadedImages: imgs.filter((i) => !i.complete).length,
      internal: [...new Set(internal)],
      external: [...new Set(external)],
      mailto: [...new Set(mailto)], tel: [...new Set(tel)], donate: [...new Set(donate)],
      iframes: all('iframe').map((f) => (f.src || f.dataset.src || '').slice(0, 140)),
      overflowX: document.documentElement.scrollWidth - window.innerWidth,
      height: document.documentElement.scrollHeight,
      supportedBy: /supported\s+by\s+free\s*for\s*charity/i.test(text),
      projectOf: /project\s+of\s+free\s*for\s*charity/i.test(text),
      cookieBanner: !!all('[id*=cookie i],[class*=cookie i],[id*=consent i],[class*=consent i]').find(vis),
      policyLinks: [...new Set(all('a[href]').map((a) => a.getAttribute('href')).filter((h) => /privacy|terms|cookie|accessib|disclaimer|vulnerab|security/i.test(h || '')).map((h) => { const u = abs(h); return u && u.host === location.host ? u.pathname : h; }))],
    };
  });
}

async function scrollThrough(page) {
  await page.evaluate(async () => {
    const step = Math.max(400, window.innerHeight * 0.8);
    for (let y = 0; y < Math.min(document.documentElement.scrollHeight, 20000); y += step) {
      window.scrollTo(0, y);
      await new Promise((r) => setTimeout(r, 120));
    }
    window.scrollTo(0, 0);
  }).catch(() => {});
  await page.waitForTimeout(800);
}

// Interaction probes: each returns a short verdict string.
async function probes(page, mobile) {
  const r = {};
  // Slider: does the visible slide change on its own within 8s, or after clicking next?
  r.slider = await page.evaluate(async () => {
    const s = document.querySelector('.et_pb_slider,.swiper,.swiper-container,.slick-slider,.owl-carousel,.elementor-slides,.n2-section-smartslider,.rev_slider,.metaslider,.flexslider,.splide,.elementor-image-carousel');
    if (!s) return 'none';
    s.scrollIntoView();
    const sig = () => {
      const act = s.querySelector('.et-pb-active-slide,.swiper-slide-active,.slick-current,.owl-item.active,.is-active,.flex-active-slide,.active');
      const t = s.getBoundingClientRect();
      return (act ? (act.innerText || '') + (act.querySelector('img')?.src || '') + getComputedStyle(act).backgroundImage : '') + '|' + [...s.querySelectorAll('*')].slice(0, 400).map((e) => e.style.transform || '').join('').slice(0, 300) + t.height;
    };
    const a = sig();
    await new Promise((r) => setTimeout(r, 8000));
    if (sig() !== a) return 'moves';
    const next = s.querySelector('.et-pb-arrow-next,.swiper-button-next,.slick-next,.owl-next,.flex-next,.splide__arrow--next,.elementor-swiper-button-next,[aria-label*=ext]');
    if (next) { next.click(); await new Promise((r) => setTimeout(r, 1500)); if (sig() !== a) return 'moves on click'; return 'stuck (next arrow does nothing)'; }
    return 'static (no autoplay, no arrows)';
  }).catch((e) => 'error ' + e.message.slice(0, 60));
  // Toggle/accordion: click the first closed one and see whether content appears.
  r.toggle = await page.evaluate(async () => {
    const t = document.querySelector('.et_pb_toggle_close,.et_pb_toggle,.elementor-tab-title,.elementor-toggle-title,details > summary,.e-n-accordion-item-title,.accordion-button,.accordion-header');
    if (!t) return 'none';
    const box = t.closest('.et_pb_toggle,.elementor-accordion-item,.elementor-toggle-item,details,.e-n-accordion-item,.accordion-item') || t.parentElement;
    const h0 = box.getBoundingClientRect().height;
    const head = box.querySelector('.et_pb_toggle_title,.elementor-tab-title,summary,.e-n-accordion-item-title,.accordion-button') || t;
    head.scrollIntoView(); head.click();
    await new Promise((r) => setTimeout(r, 1200));
    const h1 = box.getBoundingClientRect().height;
    if (Math.abs(h1 - h0) > 10) return 'opens/closes';
    return 'does nothing on click';
  }).catch((e) => 'error ' + e.message.slice(0, 60));
  r.tabs = await page.evaluate(async () => {
    const tabs = [...document.querySelectorAll('.et_pb_tabs_controls li a,.elementor-tab-desktop-title,[role=tab]')];
    if (tabs.length < 2) return 'none';
    const panelText = () => [...document.querySelectorAll('.et_pb_tab,.elementor-tab-content,[role=tabpanel]')].filter((p) => p.getBoundingClientRect().height > 2 && getComputedStyle(p).display !== 'none').map((p) => p.innerText.slice(0, 60)).join('|');
    const a = panelText(); tabs[1].scrollIntoView(); tabs[1].click();
    await new Promise((r) => setTimeout(r, 1000));
    return panelText() !== a ? 'switch' : 'do not switch';
  }).catch((e) => 'error ' + e.message.slice(0, 60));
  // Mobile menu: tap the visible toggle and count links that become visible.
  if (mobile) {
    r.mobileMenu = await (async () => {
      const sel = '.mobile_menu_bar,.mobile_nav,.et_mobile_nav_menu .mobile_menu_bar,.menu-toggle,.elementor-menu-toggle,.wp-block-navigation__responsive-container-open,.hamburger,.navbar-toggler,button[aria-controls*=menu],button[aria-label*=enu],.mobile-menu-toggle,.toggle-menu,.ast-mobile-menu-trigger-minimal,.menu-toggle-open';
      const handles = await page.$$(sel);
      let toggle = null;
      for (const h of handles) if (await h.isVisible().catch(() => false)) { toggle = h; break; }
      const visLinks = () => page.evaluate(() => [...document.querySelectorAll('a[href]')].filter((a) => { const r = a.getBoundingClientRect(); const cs = getComputedStyle(a); return r.width > 2 && r.height > 2 && r.top < window.innerHeight && r.bottom > 0 && cs.visibility !== 'hidden' && Number(cs.opacity) > 0.05; }).length);
      if (!toggle) return { verdict: 'no visible menu toggle', before: await visLinks() };
      await page.evaluate(() => window.scrollTo(0, 0));
      const before = await visLinks();
      await toggle.click({ timeout: 3000 }).catch(() => {});
      await page.waitForTimeout(1200);
      const after = await visLinks();
      await toggle.click({ timeout: 2000 }).catch(() => {});
      return { verdict: after > before ? 'opens' : 'tap does nothing', before, after };
    })().catch((e) => ({ verdict: 'error ' + e.message.slice(0, 60) }));
  }
  return r;
}

async function visit(ctx, url, shotFile, maxH) {
  const page = await ctx.newPage();
  const consoleErrors = [], pageErrors = [], failed = [], bad = [], hosts = new Set();
  page.on('console', (m) => { if (m.type() === 'error') consoleErrors.push(m.text().slice(0, 200)); });
  page.on('pageerror', (e) => pageErrors.push(String(e.message).slice(0, 200)));
  page.on('requestfailed', (r) => failed.push(`${r.failure()?.errorText || ''} ${r.url().slice(0, 150)}`));
  page.on('response', (r) => { if (r.status() >= 400) bad.push(`${r.status()} ${r.url().slice(0, 150)}`); });
  page.on('request', (r) => { try { hosts.add(new URL(r.url()).hostname); } catch {} });
  let status = 0, error = null;
  try {
    const resp = await page.goto(url, { waitUntil: 'networkidle', timeout: 45000 });
    status = resp?.status() || 0;
  } catch (e) {
    error = String(e.message).split('\n')[0];
    await page.waitForLoadState('load', { timeout: 10000 }).catch(() => {});
  }
  await page.waitForTimeout(1200);
  await scrollThrough(page);
  const f = await facts(page).catch((e) => ({ error: String(e.message).slice(0, 100) }));
  const mobile = (await page.viewportSize()).width < 600;
  const p = await probes(page, mobile).catch(() => ({}));
  let shot = null;
  try {
    await page.evaluate(() => window.scrollTo(0, 0));
    const h = Math.min(f.height || 900, maxH);
    const vw = (await page.viewportSize()).width;
    const buf = await page.screenshot({ clip: { x: 0, y: 0, width: vw, height: Math.max(h, 600) }, fullPage: true });
    shot = buf;
    await writeFile(shotFile, await page.screenshot({ type: 'jpeg', quality: 40, clip: { x: 0, y: 0, width: vw, height: Math.max(h, 600) }, fullPage: true }));
  } catch {}
  await page.close();
  return { url, status, error, facts: f, probes: p, consoleErrors: [...new Set(consoleErrors)].slice(0, 10), pageErrors: [...new Set(pageErrors)].slice(0, 10), failed: [...new Set(failed)].slice(0, 15), bad: [...new Set(bad)].slice(0, 15), hosts: [...hosts].sort(), shot };
}

function pixelDiff(a, b) {
  try {
    const A = PNG.sync.read(a), B = PNG.sync.read(b);
    const w = Math.min(A.width, B.width), h = Math.min(A.height, B.height, 2400);
    const crop = (P) => { const o = new PNG({ width: w, height: h }); for (let y = 0; y < h; y++) P.data.copy(o.data, y * w * 4, y * P.width * 4, y * P.width * 4 + w * 4); return o; };
    const ca = crop(A), cb = crop(B), d = new PNG({ width: w, height: h });
    const n = pixelmatch(ca.data, cb.data, d.data, w, h, { threshold: 0.15 });
    return { pct: Math.round((n / (w * h)) * 1000) / 10, diffPng: PNG.sync.write(d) };
  } catch (e) { return { pct: null }; }
}

const main = async () => {
  await mkdir(out, { recursive: true });
  const server = await startServer(copyDir);
  const base = copyUrl || `http://127.0.0.1:${server.address().port}`;
  const pages = await listPages(copyDir);
  const args = oldIp ? [`--host-resolver-rules=MAP ${domain} ${oldIp},MAP www.${domain} ${oldIp}`] : [];
  const browser = await chromium.launch({ args });
  const profiles = {
    desktop: { viewport: { width: 1366, height: 900 }, ignoreHTTPSErrors: true },
    mobile: { ...devices['iPhone 13'], ignoreHTTPSErrors: true },
  };
  const rows = [];
  for (const pth of pages) {
    const row = { path: pth };
    for (const [pn, opts] of Object.entries(profiles)) {
      for (const side of ['live', 'copy']) {
        const ctx = await browser.newContext(opts);
        const url = (side === 'live' ? live : base) + pth;
        await mkdir(path.join(out, pn, side), { recursive: true });
        const v = await visit(ctx, url, path.join(out, pn, side, slug(pth) + '.jpg'), pn === 'mobile' ? 6000 : 5000);
        await ctx.close();
        row[`${pn}_${side}`] = v;
      }
      const a = row[`${pn}_live`].shot, b = row[`${pn}_copy`].shot;
      if (a && b) {
        const d = pixelDiff(a, b);
        row[`${pn}_diffPct`] = d.pct;
      }
      delete row[`${pn}_live`].shot; delete row[`${pn}_copy`].shot;
    }
    rows.push(row);
    console.log(pth, 'desktop diff', row.desktop_diffPct, 'mobile diff', row.mobile_diffPct);
  }
  // Copy-only site checks: internal links resolve, 404 page, cookie accept, policy pages.
  const site = {};
  const allInternal = new Set();
  for (const r of rows) for (const l of r.desktop_copy.facts?.internal || []) allInternal.add(l.split('#')[0]);
  const brokenInternal = [];
  for (const l of allInternal) {
    const res = await fetch(base + l, { redirect: 'follow' }).catch(() => null);
    if (!res || res.status >= 400) brokenInternal.push(`${res?.status || 'ERR'} ${l}`);
  }
  site.internalLinksChecked = allInternal.size;
  site.brokenInternal = brokenInternal;
  const nf = await fetch(base + '/no-such-page-ffc-review/');
  const nfText = await nf.text();
  site.notFound = { status: nf.status, hasSiteHeader: /<header|main-header|site-header|et-l--header/i.test(nfText), bytes: nfText.length };
  for (const f of ['CNAME', 'robots.txt', 'sitemap.xml', '.nojekyll', 'favicon.ico', '.well-known/security.txt']) {
    const r = await fetch(base + '/' + f).catch(() => null);
    site[f] = r ? r.status + (f === 'CNAME' && r.ok ? ' ' + (await r.text()).trim() : '') : 'ERR';
  }
  // Cookie banner: accept, then see what analytics loads.
  {
    const ctx = await browser.newContext(profiles.desktop);
    const page = await ctx.newPage();
    const hosts = new Set();
    page.on('request', (r) => { try { hosts.add(new URL(r.url()).hostname); } catch {} });
    await page.goto(base + '/', { waitUntil: 'networkidle' }).catch(() => {});
    const beforeHosts = [...hosts];
    const btn = page.getByRole('button', { name: /accept|agree|allow|ok/i }).first();
    const has = await btn.isVisible().catch(() => false);
    if (has) { await btn.click().catch(() => {}); await page.waitForTimeout(3000); }
    const reload = await (async () => { await page.reload({ waitUntil: 'networkidle' }).catch(() => {}); return page.evaluate(() => !![...document.querySelectorAll('[id*=cookie i],[class*=cookie i],[id*=consent i]')].find((e) => e.getBoundingClientRect().height > 2 && getComputedStyle(e).display !== 'none')); })();
    site.cookie = { acceptButton: has, hostsBeforeAccept: beforeHosts.filter((h) => !/127\.0\.0\.1|github\.io/.test(h)), hostsAfterAccept: [...hosts].filter((h) => !/127\.0\.0\.1|github\.io/.test(h) && !beforeHosts.includes(h)), bannerAfterReload: reload };
    await ctx.close();
  }
  await browser.close();
  server.close();
  const report = { domain, generatedAt: new Date().toISOString(), copyDir, pages: pages.length, site, rows };
  await writeFile(path.join(out, 'report.json'), JSON.stringify(report, null, 1));
};
main().catch((e) => { console.error(e); process.exit(1); });
