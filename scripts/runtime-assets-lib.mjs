import { createHash } from 'node:crypto';

/**
 * Which runtime-asset misses fail a clone (sync-runtime-assets.mjs exit 1).
 *
 * A miss is NOT fatal when nothing on the live origin could ever satisfy it:
 *
 * - HTTP 404: the reference is already broken upstream.
 * - /cdn-cgi/...: Cloudflare edge endpoints (RUM beacon, email obfuscation,
 *   challenge scripts). They exist only at the Cloudflare edge in front of the
 *   origin, never as files, and a GitHub Pages copy must not carry them.
 * - /<external-host>/...: httrack mirrors third-party files under a directory
 *   named after their host (e.g. /fonts.googleapis.com/cssded4.css) and renames
 *   query-string URLs, so the original request cannot be rebuilt and asking the
 *   charity's own origin for it returns 403/404. These are third-party assets;
 *   the parity review (design comparison) is where a lost one is judged.
 *
 * Seen 2026-12-06: browncanyonranch.org and the Coronado clone both failed on
 * exactly these two shapes while every first-party asset was fetched.
 */
export function isNonFatalMiss(entry, domain = '') {
  const s = String(entry);
  if (s.includes('HTTP 404') || s.includes('HTTP 410')) return true;
  // The live origin redirects the asset in a circle: broken upstream, nothing to mirror.
  if (s.includes('redirect loop on the origin')) return true;
  const path = s.split(' ')[0];
  if (path.startsWith('/cdn-cgi/')) return true;
  // WordPress's dynamic endpoints are never files to mirror. Whether the copy
  // still CALLS them is verify-no-legacy's verdict, not this script's.
  if (/^\/(wp-admin\/admin-ajax\.php|wp-json\/|wp\/v2\/|xmlrpc\.php|wp-cron\.php)/.test(path))
    return true;
  const first = path.split('/')[1] || '';
  const own = String(domain)
    .toLowerCase()
    .replace(/^www\./, '');
  const host = first.toLowerCase().replace(/^www\./, '');
  // The site's own subdomains and PATHINFO scripts (/index.php/...) are first party.
  const ownSub = own && (host === own || host.endsWith(`.${own}`));
  if (
    /^[a-z0-9-]+(\.[a-z0-9-]+)+$/.test(host) &&
    /\.[a-z]{2,}$/.test(host) &&
    !/\.(php|html?|aspx?|jsp|cgi)$/.test(host) &&
    !ownSub
  ) {
    // A directory that looks like a hostname, not a root file like /favicon.ico.
    return path.split('/').length > 2;
  }
  return false;
}

/**
 * Root-relative paths of every absolute reference to the site's own origin
 * (`http(s)://[www.]<domain>/...`, also JSON-escaped `https:\/\/...`) in a text
 * file, including protocol-relative `//<domain>/...` (Divi's inline
 * @font-face for ETmodules uses that form). httrack leaves these in CSS it did not parse (e.g. Divi's
 * `core/admin/fonts/modules.woff` in a theme stylesheet), the browser pass in
 * sync-runtime-assets never requests them, and the self-contained gate then
 * fails on them (browncanyonranch.org, 2026-12-06). Query strings and fragments
 * are dropped; only paths with a file extension are returned, since a page link
 * is the clone's own business and an endpoint is not a file.
 */
export function ownOriginAssetPaths(text, domain) {
  const host = String(domain)
    .toLowerCase()
    .replace(/^www\./, '')
    .replace(/\./g, '\\.');
  const re = new RegExp(
    `(?:https?:)?(?:\\\\?/){2}(?:www\\.)?${host}((?:\\\\?/[^\\s"'()<>\\\\?#]*)+)`,
    'gi',
  );
  const out = new Set();
  for (const m of String(text).matchAll(re)) {
    const path = m[1].replace(/\\\//g, '/');
    if (/\.[a-z0-9]{2,5}$/i.test(path)) out.add(path);
  }
  return [...out];
}

/**
 * WordPress asset references in a cloned page, relative (`../wp-content/...`)
 * or root-relative (`/wp-content/...`), resolved against the page's own path.
 * Covers src/href/srcset, their lazy-load forms, and `url(...)` in lazy-load
 * backgrounds (data-bg, data-bg-image, data-background) and inline styles.
 * httrack rewrites a reference relative even when its download failed, so neither ownOriginAssetPaths (absolute URLs
 * only) nor a browser pass that never reaches the image finds the gap
 * (canadatokeywestcoastalrun.org /635/, 2026-12-06). Only /wp-content/ and
 * /wp-includes/ files with an asset extension; returns root-relative paths.
 */
export function relativeAssetPaths(html, pagePath) {
  const base = `http://clone.invalid${pagePath.endsWith('/') ? pagePath : `${pagePath}/`}`;
  const values = [];
  for (const m of String(html).matchAll(
    /\s(src|href|data-src|data-lazy-src|srcset|data-srcset|data-bg|data-bg-image|data-background|data-background-image|style)\s*=\s*(?:"([^"]*)"|'([^']*)')/gi,
  )) {
    const v = (m[2] ?? m[3])
      .replace(/&amp;/g, '&')
      .replace(/&quot;|&#0*34;/g, '"')
      .replace(/&#0*39;|&apos;/g, "'");
    // Lazy-load backgrounds and inline styles carry `url('...')`, which a
    // browser pass never requests for a slide that is not on screen
    // (letsdanceactivities.org slider, Smush data-bg-image, 2026-12-12).
    const urls = [...v.matchAll(/url\(\s*(["']?)([^"')]+)\1\s*\)/gi)].map((u) => u[2]);
    if (urls.length || /^(?:style|data-bg|data-background)/i.test(m[1])) {
      // A bare data-bg value (no url()) is the url itself.
      if (!urls.length && !/^style$/i.test(m[1])) urls.push(v.trim());
      for (const u of urls) values.push(u.trim());
      continue;
    }
    // srcset holds "url size, url size" (the space after a comma is optional);
    // any other attribute is one url, which may itself contain a comma.
    const parts = /srcset$/i.test(m[1]) ? v.split(/,\s*(?=[^,\s])/) : [v];
    for (const part of parts) values.push(part.trim().split(/\s+/)[0]);
  }
  const out = new Set();
  for (const v of values) {
    if (!v || /^(?:[a-z][a-z0-9+.-]*:|\/\/|#)/i.test(v)) continue;
    let u;
    try {
      u = new URL(v, base);
    } catch {
      continue;
    }
    if (u.origin !== 'http://clone.invalid') continue;
    const path = u.pathname;
    if (!/^\/wp-(?:content|includes)\//.test(path)) continue;
    if (!/\.(?:jpe?g|png|gif|webp|avif|svg|ico|css|js|woff2?|ttf|eot)$/i.test(path)) continue;
    out.add(path);
  }
  return [...out];
}

/** Decode one Cloudflare email-obfuscation hex string (first byte is the XOR key). */
export function cfDecode(hex) {
  const key = parseInt(hex.slice(0, 2), 16);
  let out = '';
  for (let i = 2; i + 1 < hex.length; i += 2) {
    out += String.fromCharCode(parseInt(hex.slice(i, i + 2), 16) ^ key);
  }
  return out;
}

/**
 * Undo Cloudflare Email Obfuscation in a cloned page. The live site is proxied,
 * so Cloudflare rewrote every address into `[email protected]` plus a
 * `/cdn-cgi/l/email-protection#<hex>` link and an `email-decode.min.js` script
 * that only exists at the old edge. The copy must show the real address on its
 * own, so decode statically, point links at `mailto:`, and drop the script
 * (makeacalendarinvite.org, 2026-12-06: the self-contained gate failed on it).
 * Returns the text unchanged when nothing is obfuscated.
 */
export function decodeCfEmails(html) {
  let s = String(html);
  if (!/__cf_email__|email-protection|email-decode\.min\.js/.test(s)) return s;
  // Elements carrying data-cfemail: replace their placeholder text.
  s = s.replace(
    /(<([a-z][a-z0-9]*)\b[^>]*?)\s+data-cfemail=["']([0-9a-fA-F]+)["']([^>]*>)[\s\S]*?(<\/\2>)/gi,
    (_m, open, _tag, hex, rest, close) =>
      `${open.replace(/\s+class=["']__cf_email__["']/, '')}${rest.replace(/\s+class=["']__cf_email__["']/, '')}${cfDecode(hex)}${close}`,
  );
  // Links: href=".../cdn-cgi/l/email-protection#<hex>" -> mailto:. httrack localizes the
  // link before this runs, so it also arrives page-relative with a `.html` suffix
  // (`cdn-cgi/l/email-protection.html#<hex>`, no leading slash on a root page).
  s = s.replace(
    /(["'])(?:[^"'\s]*\/)?cdn-cgi\/l\/email-protection(?:\.html)?#([0-9a-fA-F]+)\1/g,
    (_m, q, hex) => `${q}mailto:${cfDecode(hex)}${q}`,
  );
  // Links whose address sat in a child element: href with no hash.
  s = s.replace(
    /(<a\b[^>]*?href=)(["'])(?:[^"'\s]*\/)?cdn-cgi\/l\/email-protection(?:\.html)?\2([^>]*>)([\s\S]*?)(<\/a>)/gi,
    (m, pre, q, rest, inner, close) => {
      const addr = inner.replace(/<[^>]*>/g, '').match(/[^\s<>"']+@[^\s<>"']+/);
      return addr ? `${pre}${q}mailto:${addr[0]}${q}${rest}${inner}${close}` : m;
    },
  );
  // The decoder script itself.
  s = s.replace(/<script\b[^>]*email-decode\.min\.js[^>]*>\s*<\/script>/g, '');
  return s;
}

/**
 * Google Fonts stylesheets httrack renamed but could not fetch: references like
 * `fonts.googleapis.com/cssded4.css?family=Open+Sans:...` left in a page, where
 * Google answered httrack's request with 403 (browncanyonranch.org, 2026-12-06).
 * Returns [{ file, query }] — `file` relative to the clone root
 * (`fonts.googleapis.com/cssded4.css`), `query` with HTML entities undone.
 */
export function googleFontRefs(text) {
  const re = /fonts\.googleapis\.com\/(css2?[a-z0-9]*\.css)\?([^"'\s)<>]+)/gi;
  const out = new Map();
  for (const m of String(text).matchAll(re)) {
    const file = `fonts.googleapis.com/${m[1]}`;
    const query = m[2].replace(/&amp;/g, '&').replace(/&#0?38;/g, '&');
    if (!out.has(file)) out.set(file, query);
  }
  return [...out].map(([file, query]) => ({ file, query }));
}

/**
 * Which Google Fonts API a renamed stylesheet stood for: 'css' (v1) or 'css2'.
 *
 * httrack names a query URL as its stem plus a 4-hex hash, so `css?…` becomes
 * `css2df1.css` and `css2?…` becomes `css2` + 4 hex. Reading "starts with css2"
 * sent southamptonfriends.org's v1 request (`css2df1` = css + 2df1) to css2,
 * which answered HTTP 400, and every page 404ed the stylesheet (2026-12-06).
 * The query's syntax decides first (css2 writes `wght@`/`ital,wght@`, v1 writes
 * `:400,700i` and `|`); the stem length decides when the query says neither.
 */
export function googleFontApi(file, query) {
  const q = decodeURIComponent(String(query || '').replace(/\+/g, ' '));
  if (/family=[^&]*@/i.test(q)) return 'css2';
  if (/family=[^&]*(\||:[0-9a-z,]+(?:&|$))/i.test(q)) return 'css';
  const stem = String(file)
    .split('/')
    .pop()
    .replace(/\.css$/i, '')
    .toLowerCase();
  if (stem === 'css2' || /^css2[0-9a-f]{4}$/.test(stem)) return 'css2';
  return 'css';
}

/** The real Google Fonts URL a renamed `css*.css` stood for. */
export function googleFontSourceUrl(file, query) {
  return `https://fonts.googleapis.com/${googleFontApi(file, query)}?${query}`;
}

/** The URL to try first, then the other API (one answers 400 to the other's syntax). */
export function googleFontSourceUrls(file, query) {
  const api = googleFontApi(file, query);
  const other = api === 'css2' ? 'css' : 'css2';
  return [api, other].map((a) => `https://fonts.googleapis.com/${a}?${query}`);
}

// Characters actions/upload-pages-artifact refuses in a file path.
const UNUPLOADABLE = /["?:<>|*\r\n]/;
const FONT_EXT = { woff2: '.woff2', woff: '.woff', truetype: '.ttf', opentype: '.otf' };

/**
 * The local path for one font file on a font CDN (`fonts.gstatic.com`,
 * `fonts.bunny.net`). Google's /l/font?kit=... URLs carry a query, and a file
 * saved under that name has a '?' that upload-pages-artifact refuses, so the
 * Pages build fails (e2inc PR 43, 2026-12-12). Such a path becomes
 * <dir>/<name>-<hash><ext>, with the extension from the stylesheet's format() hint.
 */
export function fontFileLocalPath(host, path, format = '') {
  if (!UNUPLOADABLE.test(path)) return `/${host}${path}`;
  const cut = path.search(UNUPLOADABLE);
  const head = path.slice(0, cut);
  const dir = head.slice(0, head.lastIndexOf('/') + 1);
  const name = head.slice(dir.length).replace(/[^A-Za-z0-9._-]/g, '') || 'font';
  const ext = /\.[a-z0-9]{2,5}$/i.test(name) ? '' : FONT_EXT[format.toLowerCase()] || '.woff2';
  const hash = createHash('sha1').update(path).digest('hex').slice(0, 12);
  return `/${host}${dir}${name.replace(/(\.[a-z0-9]{2,5})?$/i, `-${hash}$1`)}${ext}`;
}

/** The local path for one fonts.gstatic.com path (see fontFileLocalPath). */
export function gstaticLocalPath(path, format = '') {
  return fontFileLocalPath('fonts.gstatic.com', path, format);
}

/**
 * Point every fonts.gstatic.com URL in a Google Fonts stylesheet at a local copy
 * under /fonts.gstatic.com/, so the copy self-hosts its fonts. Returns the new
 * CSS, the gstatic URLs to download, and `paths`: the local path for each URL.
 *
 * `has(url)` decides whether a URL is rewritten (default: all). A caller that
 * could not download a file passes a predicate, so that reference keeps the
 * live URL rather than pointing at a file the copy does not have.
 *
 * Works on a page as well as a stylesheet: Divi inlines its Google Fonts as
 * `@font-face` blocks in a `<style>` element with absolute gstatic URLs, which
 * httrack neither downloads nor rewrites (veterans.onlineimpacts.org,
 * 2026-12-13: 66 font files, every page fetching them from Google).
 */
export function localizeGstatic(css, has = () => true) {
  const paths = {};
  const out = String(css).replace(
    /https:\/\/fonts\.gstatic\.com(\/[^)'"\s]+)(['"]?\)\s*format\(\s*['"]?([\w-]+))?/g,
    (m, p, tail = '', format = '') => {
      const url = `https://fonts.gstatic.com${p}`;
      paths[url] ??= gstaticLocalPath(p, format);
      return has(url) ? paths[url] + tail : m;
    },
  );
  return { css: out, urls: Object.keys(paths), paths };
}

/**
 * Undo httrack's rewrite of `new URL(<identifier>` into `new URL(/<identifier>`
 * in JavaScript it mirrored, in files and in pages' inline scripts. httrack
 * reads `URL(` as a CSS-style url( and
 * prefixes the argument with a slash (on a page, with the page's own path:
 * `new URL(/events/p,` on /events/), which turns the call into an
 * unterminated regex literal: the whole file fails to parse. On the
 * veterans.onlineimpacts.org copy (2026-12-13) that broke wp-includes'
 * url.min.js (and with it wp.apiFetch and every script depending on it),
 * events-manager.js, block-editor.min.js and WordPress's inline apiFetch
 * middleware (which then let `/wp/v2/users/me` through as a 404 on every
 * page). A real regex literal cannot
 * stand there followed directly by `,` or `)`, so the repair cannot misfire.
 */
export function repairHttrackUrlConstructor(js) {
  return String(js).replace(
    /(\bnew\s+URL\(\s*)(?:\/[\w.-]+)*\/(?=[A-Za-z_$][\w$.]*\s*[,)])/g,
    '$1',
  );
}

/**
 * fonts.gstatic.com font files a page or stylesheet references in httrack's
 * RELATIVE form (`url(../fonts.gstatic.com/s/x/v1/a.ttf)`). httrack rewrites
 * the reference but, with Google refusing its user agent, saves no file, so
 * the copy points at a font it does not have. Returns the `/s/...` paths.
 */
export function relativeGstaticFontPaths(text) {
  const out = new Set();
  const re =
    /(?:^|[(\s"'=]|\.\/)(?:\.\.\/)*fonts\.gstatic\.com(\/s\/[A-Za-z0-9._\/-]+\.(?:woff2?|ttf|otf|eot))(?=[)'"\s?#]|$)/g;
  for (const m of String(text).matchAll(re)) out.add(m[1]);
  return [...out];
}

// Font CDNs a page links a stylesheet from. Bunny Fonts is Forminator's default
// (`forminator-font-roboto-css`), and Google Fonts appears absolute when the
// page builder writes the <link> itself rather than through httrack.
const FONT_CSS_HOST = /^(?:fonts\.bunny\.net|fonts\.googleapis\.com)$/i;
const FONT_FILE_HOST = /^(?:fonts\.bunny\.net|fonts\.gstatic\.com)$/i;

const attrOf = (tag, name) => {
  const m = new RegExp(`\\s${name}\\s*=\\s*(["'])([\\s\\S]*?)\\1`, 'i').exec(tag);
  return m ? m[2] : null;
};
const unentity = (v) =>
  String(v)
    .replace(/&amp;/g, '&')
    .replace(/&#0?38;/g, '&');

/**
 * Absolute font-CDN stylesheets a page links: `<link rel="stylesheet"
 * href="https://fonts.bunny.net/css?family=Roboto&amp;ver=1.0">`. These load
 * from a third party on every visit and set no fonts once that host is gone.
 * Returns the absolute URLs (entities decoded), in order, without duplicates.
 */
export function externalFontStylesheets(html) {
  const out = [];
  for (const [tag] of String(html).matchAll(/<link\b[^>]*>/gi)) {
    const rel = (attrOf(tag, 'rel') || '').toLowerCase().split(/\s+/);
    const href = attrOf(tag, 'href');
    if (!rel.includes('stylesheet') || !href) continue;
    let u;
    try {
      u = new URL(unentity(href).replace(/^\/\//, 'https://'));
    } catch {
      continue;
    }
    if (!/^https?:$/.test(u.protocol) || !FONT_CSS_HOST.test(u.hostname)) continue;
    const url = u.href.replace(/^http:/, 'https:');
    if (!out.includes(url)) out.push(url);
  }
  return out;
}

/** Where a downloaded font stylesheet is kept: `/<host>/css-<hash>.css`. */
export function fontStylesheetLocalPath(url) {
  const host = new URL(url).hostname.toLowerCase();
  return `/${host}/css-${createHash('sha1').update(url).digest('hex').slice(0, 12)}.css`;
}

/**
 * Point the font files a downloaded font stylesheet names (absolute URLs on
 * fonts.bunny.net or fonts.gstatic.com) at local copies. Same shape as
 * localizeGstatic: { css, urls, paths }.
 */
export function localizeFontCss(css, has = () => true) {
  const paths = {};
  const out = String(css).replace(
    /url\(\s*(['"]?)(https?:)?\/\/([a-z0-9.-]+)(\/[^)'"\s]+)\1\s*\)(\s*format\(\s*['"]?([\w-]+))?/gi,
    (m, q, _scheme, host, p, fmtTail = '', format = '') => {
      if (!FONT_FILE_HOST.test(host)) return m;
      const url = `https://${host.toLowerCase()}${p}`;
      paths[url] ??= fontFileLocalPath(host.toLowerCase(), p, format);
      return has(url) ? `url(${q}${paths[url]}${q})${fmtTail}` : m;
    },
  );
  return { css: out, urls: Object.keys(paths), paths };
}

/**
 * Point each `<link rel="stylesheet">` whose (absolute) href is a key of
 * `local` at the local path it maps to. Other links are left alone.
 */
export function rewriteFontStylesheetLinks(html, local) {
  return String(html).replace(/<link\b[^>]*>/gi, (tag) => {
    const href = attrOf(tag, 'href');
    if (!href) return tag;
    let url;
    try {
      url = new URL(unentity(href).replace(/^\/\//, 'https://')).href.replace(/^http:/, 'https:');
    } catch {
      return tag;
    }
    const to = local[url];
    if (!to) return tag;
    return tag.replace(/(\shref\s*=\s*)(["'])[\s\S]*?\2/i, (_m, pre, q) => `${pre}${q}${to}${q}`);
  });
}

/**
 * The same-site target of a meta-refresh redirect stub, as a root-relative path
 * without query, or null when the page has no meta refresh or it leaves the site.
 * httrack writes such a stub ("Page has moved") for every URL the live site
 * 301-redirects, e.g. browncanyonranch.org /beta/visitors/ -> /visitors/. Loading
 * one in the browser navigates away mid-check, which the self-contained gate used
 * to report as a navigation error (2026-12-06).
 */
export function metaRefreshTarget(html, pagePath, domain) {
  const m = String(html).match(
    /<meta[^>]+http-equiv\s*=\s*["']?refresh["']?[^>]*content\s*=\s*["']\s*\d+\s*;\s*url\s*=\s*([^"'>]+)/i,
  );
  if (!m) return null;
  let target;
  try {
    target = new URL(m[1].trim().replace(/&amp;/g, '&'), `http://local.invalid${pagePath}`);
  } catch {
    return null;
  }
  const host = target.hostname.toLowerCase().replace(/^www\./, '');
  const own = String(domain)
    .toLowerCase()
    .replace(/^www\./, '');
  if (host !== 'local.invalid' && host !== own) return null;
  try {
    return decodeURIComponent(target.pathname);
  } catch {
    return null;
  }
}

/**
 * Remove the old host's WPMU DEV analytics (Matomo via analytics.wpmucdn.com /
 * analytics*.wpmudev.com): external <script src> tags and inline loaders that
 * name those hosts. Seen on every page of the nj4israel.org copy (2026-12-06).
 */
export function stripHostAnalytics(html) {
  const host = /analytics\.wpmucdn\.com|analytics\d*\.wpmudev\.com/i;
  return String(html).replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi, (tag) =>
    host.test(tag) ? '' : tag,
  );
}

const DIVI_REVEAL_ID = 'ffc-divi-reveal';
/**
 * Divi entrance animations start every .et_animated element at opacity 0 and
 * never fire on a static copy, so whole columns stay invisible (nj4israel.org
 * home page, 2026-12-06). Show them. Idempotent; pages without .et_animated
 * are returned unchanged.
 */
export function revealDiviAnimations(html) {
  const s = String(html);
  if (!/\bet_animated\b/.test(s) || s.includes(DIVI_REVEAL_ID)) return s;
  const style =
    `<style id="${DIVI_REVEAL_ID}">.et_animated{opacity:1!important;` +
    'animation:none!important;transform:none!important}</style>';
  return /<\/head>/i.test(s) ? s.replace(/<\/head>/i, `${style}</head>`) : style + s;
}
