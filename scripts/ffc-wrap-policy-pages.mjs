#!/usr/bin/env node
/**
 * Re-wrap the policy pages of a 702 static clone in the CLONED site's own
 * header, footer, colours and fonts.
 *
 * Why: a clone keeps the template's Next.js policy routes (privacy, cookies,
 * terms, ...). Built as-is they render inside the TEMPLATE layout, with its own
 * header, footer ("Website hosted by ..."), colours and a second cookie banner,
 * so they look like another website (Clarke, nj4israel.org copy, 2026-12-06:
 * "the info in the new page footer does not seem to match that of the main
 * home footer" / "the colors are totally off brand for the site").
 *
 * What: after `next build`, for each policy page in out/, take the page's
 * <main> content, drop the template's class attributes (its colours and type
 * scale), and put it inside the clone's home page in place of that page's own
 * content region. The home page already carries the FFC footer strip and the
 * one cookie notice (integrate-clone-into-nextjs.mjs adds them), so the result
 * has exactly one of each, in the site's own design.
 *
 * Self-contained on purpose: integrate copies this file into the FFC-EX repo
 * and appends it to the repo's build script, so the repo's own Pages deploy
 * produces the same output as the 702 run.
 *
 *   node scripts/ffc-wrap-policy-pages.mjs [outDir]       (default: out)
 */
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

export const POLICY_ROUTES = [
  'privacy-policy',
  'cookie-policy',
  'terms-of-service',
  'donation-policy',
  'vulnerability-disclosure-policy',
  'security-acknowledgements',
  'accessibility-statement',
];

export const WRAP_MARKER = 'ffc-policy-content';

/**
 * Find the element that opens at `start` (index of its `<`) and return the
 * index just past its matching close tag, counting nested tags of the same
 * name. -1 when unbalanced.
 */
function matchingClose(html, start, tag) {
  const re = new RegExp(`<(/?)${tag}(?=[\\s>/])[^>]*>`, 'gi');
  re.lastIndex = start;
  let depth = 0;
  let m;
  while ((m = re.exec(html))) {
    if (m[1]) {
      depth--;
      if (depth === 0) return re.lastIndex;
    } else if (!m[0].endsWith('/>')) {
      depth++;
    }
  }
  return -1;
}

/** Locate the content region of a page: [innerStart, innerEnd] or null. */
export function contentRegion(html) {
  const candidates = [
    /<main(?=[\s>])[^>]*>/i,
    /<(div|section)\b[^>]*(?<![\w-])id=["']?main-content(?=["'\s>])[^>]*>/i,
    /<(div|section)\b[^>]*(?<![\w-])id=["']?content(?=["'\s>])[^>]*>/i,
    /<(div|section)\b[^>]*(?<![\w-])class=["'](?:[^"']*\s)?site-content(?=["'\s])[^>]*>/i,
    /<(div|section)\b[^>]*(?<![\w-])id=["']?primary(?=["'\s>])[^>]*>/i,
    // Elementor theme-builder sites (Hello / ElementsKit) have no <main>: the page body is the wp-page block.
    /<div\b[^>]*\sdata-elementor-type=["']wp-page["'][^>]*>/i,
    /<article(?=[\s>])[^>]*>/i,
  ];
  for (const re of candidates) {
    const m = re.exec(html);
    if (!m) continue;
    const tag = /^<([a-z0-9]+)/i.exec(m[0])[1].toLowerCase();
    const end = matchingClose(html, m.index, tag);
    if (end === -1) continue;
    const innerStart = m.index + m[0].length;
    const innerEnd = html.lastIndexOf('</', end - 1);
    if (innerEnd >= innerStart) return [innerStart, innerEnd];
  }
  return null;
}

/**
 * Fallback when the home page has no content region at all: a coming-soon or
 * maintenance screen (CMP Coming Soon on lifelessonslearned.us.org,
 * 2026-12-14), where the policy pages then kept the template's own look and a
 * second cookie banner. Use everything between <body> and the FFC footer
 * strip, so the policy text sits on the site's own fonts and colours with the
 * strip and the one cookie notice kept. Null when the page has no FFC strip.
 */
export function bodyRegion(html) {
  const s = String(html);
  const open = /<body\b[^>]*>/i.exec(s);
  const strip = s.indexOf('<footer id="ffc-standard-footer"');
  if (!open || strip === -1) return null;
  const innerStart = open.index + open[0].length;
  return strip >= innerStart ? [innerStart, strip] : null;
}

/** The template page's <main> inner HTML with its styling classes removed. */
export function policyBody(policyHtml) {
  const s = String(policyHtml);
  // Older FFC-EX repos wrap the policy text in <article> with no <main>, and
  // older template seeds use neither: the page is one padded <div> between
  // <Header /> and <Footer /> (class "pt-[140px] pb-[54px]"; five of the six
  // policy pages on canadatokeywestcoastalrun.org, 2026-12-14).
  const r =
    /<main(?=[\s>])[^>]*>/i.exec(s) ||
    /<article(?=[\s>])[^>]*>/i.exec(s) ||
    /<div\b[^>]*\bclass=["']pt-\[\d+px\] pb-\[\d+px\]["'][^>]*>/i.exec(s);
  if (!r) return null;
  const end = matchingClose(s, r.index, /^<([a-z]+)/i.exec(r[0])[1].toLowerCase());
  if (end === -1) return null;
  let inner = s.slice(r.index + r[0].length, s.lastIndexOf('</', end - 1));
  // Next's RSC payload and any template scripts stay behind.
  inner = stripUntilStable(inner, /<script\b[\s\S]*?<\/script\b[^>]*>/gi);
  // Template colours, sizes and fonts live in class/style; the site's own CSS
  // styles bare h1/h2/p/ul/a, which is the point.
  inner = inner.replace(/\s(class|style)=("[^"]*"|'[^']*')/gi, '');
  return inner.trim();
}

/**
 * Remove every match, again until nothing changes, so a removal cannot splice
 * a new match together (`<scr<script></script>ipt>`). The input is this
 * site's own build output, not user content, but the copy should not depend
 * on that.
 */
function stripUntilStable(html, re) {
  let prev;
  let cur = html;
  do {
    prev = cur;
    cur = cur.replace(re, '');
  } while (cur !== prev);
  return cur;
}

const URL_ATTRS =
  /(\s(?:src|href|poster|action|data-src|data-bg|data-background|data-lazy-src)=)(["'])([^"']*)\2/gi;
const SRCSET_ATTRS = /(\s(?:srcset|data-srcset|data-lazy-srcset)=)(["'])([^"']*)\2/gi;

/** Prefix a document-relative URL with `up`; leave absolute, root, fragment and scheme URLs. */
function lift(url, up) {
  const u = url.trim();
  if (!u || /^(?:[a-z][a-z0-9+.-]*:|\/|#|\?|\{)/i.test(u)) return url;
  return up + u;
}

/**
 * httrack writes document-relative links (`wp-content/...`, `about/index.html`).
 * The shell is the home page, but the wrapped page lives `depth` folders down,
 * so every relative reference has to climb back up or it 404s. Rewriting
 * (rather than a <base> tag) keeps in-page `#anchors` working and stays
 * correct under a Pages basePath.
 */
export function liftRelativeUrls(html, depth) {
  // A string is the prefix itself (the 404 page: the site root's path).
  const up = typeof depth === 'string' ? depth : '../'.repeat(depth);
  if (!up) return html;
  return (
    String(html)
      .replace(URL_ATTRS, (m, a, q, v) => `${a}${q}${lift(v, up)}${q}`)
      .replace(
        SRCSET_ATTRS,
        (m, a, q, v) =>
          `${a}${q}${v
            .split(',')
            .map((c) => c.replace(/^(\s*)(\S+)/, (x, sp, url) => sp + lift(url, up)))
            .join(',')}${q}`,
      )
      // Inline scripts: only quoted WordPress paths. A block theme's importmap
      // and the emoji settings name "./wp-content/..." (made relative from the
      // home page), so on a policy page the phone menu's module never loaded
      // (Krystal copies, 2026-12-14). JSON-LD is metadata and stays as written.
      .replace(
        /(<script\b(?![^>]*\bsrc=)([^>]*)>)([\s\S]*?)(<\/script>)/gi,
        (m, open, attrs, js, z) =>
          /application\/ld\+json/i.test(attrs)
            ? m
            : open +
              js.replace(
                /(["'])(?:\.(?:\\?\/))?(wp-(?:content|includes)(?:\\?\/))/g,
                (x, q, path) => q + (path.includes('\\') ? up.replace(/\//g, '\\/') : up) + path,
              ) +
              z,
      )
      .replace(
        /(<style\b[^>]*>)([\s\S]*?)(<\/style>)/gi,
        (m, a, css, z) => a + liftCssUrls(css, up) + z,
      )
      .replace(/(\sstyle=)(?:"([^"]*)"|'([^']*)')/gi, (m, a, dq, sq) =>
        dq !== undefined ? `${a}"${liftCssUrls(dq, up)}"` : `${a}'${liftCssUrls(sq, up)}'`,
      )
  );
}

/**
 * CSS `url()` only: inside <style> and style="" — never inline JS, where
 * `new URL(x)` would be rewritten into a syntax error. `&quot;`/`&#39;` count
 * as quotes because style attributes carry them entity-encoded.
 */
function liftCssUrls(css, up) {
  return css.replace(
    /(?<![\w$.-])(url\(\s*)("|'|&quot;|&#39;|&#x27;)?((?:(?!&quot;|&#39;|&#x27;)[^"')])+?)\2?(\s*\))/gi,
    (m, a, q = '', v, z) => `${a}${q}${lift(v, up)}${q}${z}`,
  );
}

function titleOf(html) {
  const m = /<title[^>]*>([\s\S]*?)<\/title>/i.exec(String(html));
  return m ? m[1].trim() : null;
}

/**
 * Put `policyHtml`'s content into `shellHtml` (the clone's home page).
 * Returns null when either page lacks a usable region, so the caller keeps
 * the original page rather than shipping a broken one.
 */
export function wrapPolicyPage(shellHtml, policyHtml, route, depthOverride) {
  const shell = String(shellHtml);
  const body = policyBody(policyHtml);
  // The whole-body fallback is for a shell with no site navigation (a
  // coming-soon screen); on a real page it would replace the header and menu.
  const region =
    contentRegion(shell) || (/<(?:header|nav)\b/i.test(shell) ? null : bodyRegion(shell));
  const depth = depthOverride ?? (route ? String(route).split('/').filter(Boolean).length : 0);
  if (!body || !region) return null;
  const block =
    `<div id="${WRAP_MARKER}" style="max-width:860px;margin:40px auto;padding:0 20px;` +
    `line-height:1.7">${body}</div>`;
  // Lift only the shell's own URLs; the policy body's links are root-relative.
  let out =
    liftRelativeUrls(shell.slice(0, region[0]), depth) +
    block +
    liftRelativeUrls(shell.slice(region[1]), depth);
  // The shell's <body> says "this is the front page" (WordPress: home, blog,
  // front-page...). Themes such as Altitude Pro then make the header
  // transparent over a hero that is no longer there, which hid the site title
  // and menu (canadatokeywestcoastalrun.org, 2026-12-14). Use inner-page classes.
  out = out.replace(/<body\b[^>]*>/i, (tag) =>
    tag.replace(/(\sclass=)(["'])([^"']*)\2/i, (m, a, q, cls) => {
      const all = cls.split(/\s+/).filter(Boolean);
      const kept = all.filter(
        (c) => !/^(?:home|blog|front-page(?:-\d+)?|featured-section)$/.test(c),
      );
      if (kept.length === all.length) return m;
      return `${a}${q}${['page', ...kept.filter((c) => c !== 'page')].join(' ')}${q}`;
    }),
  );
  // The home page's menu marks its own Home link as the current page.
  out = out.replace(/(<li\b[^>]*\sclass=)(["'])([^"']*)\2/gi, (m, a, q, cls) => {
    const kept = cls
      .split(/\s+/)
      .filter((c) => c && !/^(?:current[-_]menu[-_]item|current_page_item)$/.test(c));
    return `${a}${q}${kept.join(' ')}${q}`;
  });
  const title = titleOf(policyHtml);
  if (title) out = out.replace(/<title[^>]*>[\s\S]*?<\/title>/i, () => `<title>${title}</title>`);
  // The shell is the home page: its canonical and description describe `/`.
  out = out.replace(/<link\b[^>]*rel=["']canonical["'][^>]*>/gi, '');
  out = out.replace(/<meta\b[^>]*name=["']description["'][^>]*>/gi, '');
  out = out.replace(
    /<meta\b[^>]*(?:property|name)=["'](?:og|twitter):(?:url|title|description)["'][^>]*>/gi,
    '',
  );
  out = stripUntilStable(
    out,
    /<script\b[^>]*type=["']application\/ld\+json["'][^>]*>[\s\S]*?<\/script\b[^>]*>/gi,
  );
  if (route) {
    out = out.replace(
      /<\/title>/i,
      () => `</title><link rel="canonical" href="/${route}${depthOverride === 0 ? '' : '/'}">`,
    );
  }
  return out;
}

/** A page Next.js rendered (it loads /_next/ chunks), not a cloned WordPress page. */
export function isNextBuilt(html) {
  return /<script\b[^>]*\ssrc=["'][^"']*\/_next\/static\//i.test(String(html));
}

/** Re-wrap every policy page present in outDir. Returns the routes changed. */
export function wrapPolicyPages(outDir) {
  const shellPath = join(outDir, 'index.html');
  if (!existsSync(shellPath)) return [];
  const shell = readFileSync(shellPath, 'utf8');
  const done = [];
  for (const route of POLICY_ROUTES) {
    // trailingSlash: true exports route/index.html; the default exports
    // route.html beside index.html (falloutshelterecovillage.org), one level up.
    const found = [
      [join(outDir, route, 'index.html'), undefined],
      [join(outDir, `${route}.html`), 0],
    ].filter(([p]) => existsSync(p));
    for (const [p, depth] of found) {
      const page = readFileSync(p, 'utf8');
      if (page.includes(`id="${WRAP_MARKER}"`)) continue;
      // Only the template's own (Next-built) policy pages. A policy page the
      // cloned site had itself is already in its design (instituteofforgiveness.org).
      if (!isNextBuilt(page)) continue;
      const wrapped = wrapPolicyPage(shell, page, route, depth);
      if (!wrapped) continue;
      writeFileSync(p, wrapped);
      if (!done.includes(route)) done.push(route);
    }
  }
  return done;
}

// The text of the site's own 404 page. Generic on purpose: the template's
// not-found page names FFC, and the copy knows nothing else about the site.
const notFoundPage = (home) =>
  '<html><head><title>Page not found</title></head><body><main>' +
  '<h1>Page not found</h1><p>Sorry, that page is not on this site.</p>' +
  `<p><a href="${home}">Go to the home page</a>.</p></main></body></html>`;

/**
 * The site's 404 page. Next renders not-found in the template layout (FFC
 * header, EIN, phone and address on canadatokeywestcoastalrun.org,
 * 2026-12-14), so give it the clone's shell like a policy page. GitHub Pages
 * serves 404.html at ANY missing path, so the shell's document-relative URLs
 * cannot be lifted by a fixed depth: they are made root-absolute under the
 * Pages base path instead. Not a <base> tag, which would send in-page
 * #anchors (skip links, menu toggles) to the home page. Returns the files changed.
 */
export function wrapNotFoundPages(outDir, basePath = process.env.NEXT_PUBLIC_BASE_PATH || '') {
  const shellPath = join(outDir, 'index.html');
  if (!existsSync(shellPath)) return [];
  const shell = readFileSync(shellPath, 'utf8');
  const done = [];
  for (const p of [join(outDir, '404.html'), join(outDir, '404', 'index.html')]) {
    if (!existsSync(p)) continue;
    const page = readFileSync(p, 'utf8');
    if (page.includes(`id="${WRAP_MARKER}"`) || !isNextBuilt(page)) continue;
    // Root-absolute, e.g. "/FFC-EX-x.org/" on the preview and "/" on the domain.
    const root = `/${String(basePath).replace(/^\/+|\/+$/g, '')}/`.replace(/^\/\/$/, '/');
    let wrapped = wrapPolicyPage(shell, notFoundPage(root), null, root);
    if (!wrapped) continue;
    wrapped = wrapped.replace(/<meta\b[^>]*name=["']robots["'][^>]*>/gi, '');
    wrapped = wrapped.replace(
      /<head\b[^>]*>/i,
      (h) => `${h}<meta name="robots" content="noindex">`,
    );
    writeFileSync(p, wrapped);
    done.push(p);
  }
  return done;
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const outDir = resolve(process.argv[2] || 'out');
  const done = wrapPolicyPages(outDir);
  console.log(
    `[ffc-wrap-policy-pages] ${done.length ? done.join(', ') : 'no policy pages'} wrapped in the site's own design`,
  );
  const nf = wrapNotFoundPages(outDir);
  console.log(`[ffc-wrap-policy-pages] 404 page ${nf.length ? 'wrapped' : 'not wrapped'}`);
}
