#!/usr/bin/env node
/**
 * clone-site-static.mjs — produce a faithful, self-contained static clone of a
 * live WordPress (often Divi) site so it can be served from GitHub Pages after
 * WordPress is decommissioned (FFC-EX cutover; project #157).
 *
 * Wraps httrack with strict containment so the clone:
 *   - mirrors ONLY the target domain's HTML pages (no spidering into linked
 *     external sites), but
 *   - still pulls in page assets (images/CSS/JS/fonts) referenced off-domain
 *     (e.g. CDN/S3-hosted wp-content uploads, Google Fonts) and rewrites links
 *     to local — so the result has the exact visuals with assets localized.
 *
 * A third blind spot sits alongside the two closed in #902: httrack does not
 * understand `srcset`. It treats the whole comma-separated attribute as ONE
 * opaque URL — percent-encoding the separators, fetching that pseudo-URL,
 * saving the 404 body under a filename built from the string, and rewriting the
 * attribute to point at that stub. Every responsive image then resolves to an
 * HTML error page wearing an image extension, and the fabricated files get
 * committed as if they were assets. `localizeLegacyUrls` cannot repair it: the
 * mangled reference is already relative and carries httrack's `https_/` form,
 * not `https://`. The mangling also truncates the attribute's tail, so the real
 * candidates are unrecoverable from the mirror — the pass below re-fetches each
 * page from the live site and rebuilds its srcset from the real markup.
 *
 * It then VERIFIES the clone (page count, localized image count, and any
 * still-external http(s) references it could not localize) and writes a JSON
 * report. It changes nothing on the live site (read-only HTTP GETs).
 *
 * Usage:
 *   node scripts/clone-site-static.mjs --domain <domain> --out <dir> \
 *        [--depth 8] [--timeout 600] [--exclude /beta,/members] [--only /,/about-us/]
 *
 * --only copies exactly the listed pages (plus their assets) and nothing else:
 * no sitemap seeding, no link-following into other pages, and links to pages
 * that were not copied are unlinked. For a hacked site whose real pages are a
 * handful among hundreds of spam posts (tribute-aviation.com, 2026-12-06).
 *
 * The servable site root is <out>/<domain>/ (index.html at its root).
 */
import { spawnSync } from 'node:child_process';
import {
  readdirSync,
  statSync,
  writeFileSync,
  existsSync,
  readFileSync,
  mkdirSync,
  unlinkSync,
  rmdirSync,
  copyFileSync,
} from 'node:fs';
import { join, extname, relative, sep, dirname } from 'node:path';
import { createHash } from 'node:crypto';
import { metaRefreshTarget } from './runtime-assets-lib.mjs';
import {
  blockedPageReason,
  findBlockedPages,
  isScriptUrlArtifact,
} from './clone-blocked-pages.mjs';

function arg(name, def = undefined) {
  const i = process.argv.indexOf(`--${name}`);
  return i > -1 && process.argv[i + 1] ? process.argv[i + 1] : def;
}

/**
 * Build the pattern that finds legacy absolute URLs for `domain`.
 *
 * The entity boundary must stop the match itself rather than be trimmed after:
 * a global replace resumes scanning after the whole match, so a pattern that
 * runs past `&quot;` swallows the rest of an escaped-JSON blob and every
 * following URL in it silently goes unrewritten.
 */
export function legacyUrlPattern(domain) {
  const ENTITY_BOUNDARY = '&(?:quot|apos|lt|gt|#0?3[49]|#x27);';
  const URL_CHAR = `(?:(?!${ENTITY_BOUNDARY})[^\\s"'<>()\\\\])`;
  const escapedDomain = domain.replace(/\./g, '\\.');
  // Matches the plain form and the JSON-escaped `https:\/\/host\/path` form.
  return new RegExp(
    `https?:(?:\\\\?/){2}(?:www\\.)?${escapedDomain}((?:\\\\?/${URL_CHAR}*)*)`,
    'g',
  );
}

/** Drop scheme+host from every legacy URL, keeping the path as-written. */
export function localizeLegacyUrls(html, domain) {
  return html.replace(legacyUrlPattern(domain), (_m, path) => path || '/');
}

/**
 * Matches a `srcset`/`imagesrcset` attribute and captures its name, quote and value.
 * The lazy-load forms (`data-srcset`, `data-lazy-srcset`, `data-original-srcset`: WPMU
 * Smush, Divi, a3 Lazy Load) are captured WITH their prefix. `\b` already matched the `srcset` inside
 * them, so they were always counted, but an edit then rewrote or blanked only the
 * suffix and left a dangling `data-` behind (browncanyonranch.org gallery, 2026-12-06).
 */
export const SRCSET_ATTR_RE = /\b((?:data-[a-z-]*)?srcset|imagesrcset)\s*=\s*(["'])([\s\S]*?)\2/gi;

/**
 * Parse a srcset attribute into candidates, per the WHATWG image-candidate
 * algorithm: a URL runs to the first ASCII whitespace, and trailing commas on
 * the URL token terminate the candidate. A URL may therefore contain commas —
 * this repo ships one (`Svgs/Goal-of-$1,000,000.svg`), which a naive split on
 * "," would corrupt.
 */
export function parseSrcset(input) {
  const out = [];
  const s = String(input);
  const isWs = (c) => c === ' ' || c === '\t' || c === '\n' || c === '\r' || c === '\f';
  let i = 0;
  while (i < s.length) {
    while (i < s.length && (isWs(s[i]) || s[i] === ',')) i++;
    if (i >= s.length) break;
    const start = i;
    while (i < s.length && !isWs(s[i])) i++;
    let url = s.slice(start, i);
    let sawTrailingComma = false;
    while (url.endsWith(',')) {
      url = url.slice(0, -1);
      sawTrailingComma = true;
    }
    let descriptor = '';
    if (!sawTrailingComma) {
      const dStart = i;
      while (i < s.length && s[i] !== ',') i++;
      descriptor = s.slice(dStart, i).trim();
      if (i < s.length) i++; // consume the separating comma
    }
    if (url) out.push({ url, descriptor });
  }
  return out;
}

/** Render candidates back into a srcset attribute value. */
export function serializeSrcset(candidates) {
  return candidates.map((c) => (c.descriptor ? `${c.url} ${c.descriptor}` : c.url)).join(', ');
}

/**
 * True when httrack collapsed a srcset into one percent-encoded pseudo-URL —
 * `%20<descriptor>%2c` is the fingerprint. Such an attribute cannot be repaired
 * from the mirror: the mangling truncates its tail.
 */
export function isCollapsedSrcset(value) {
  return /%20\d+(?:\.\d+)?[wx]%2c/i.test(value);
}

/**
 * True for FILESYSTEM paths httrack fabricated from an unparsed srcset. Note the
 * separators are literal here (`… 300w, https_/…`) even though the same string
 * appears percent-encoded inside the attribute — the two forms are why this and
 * isCollapsedSrcset are separate predicates. A descriptor embedded in a filename
 * is the tell; a real URL path never carries one.
 */
/**
 * True when any page-local candidate of a srcset value names a file that is not in
 * the mirror. Catches collapsed attributes that do NOT carry the percent-encoded
 * fingerprint isCollapsedSrcset looks for: after localization httrack can leave
 * `…-1-2-3-/browncanyonranch.org/wp-content/…` or `…orig.jpg%204/…html`, both of
 * which render a broken image. `exists` is injectable for the self-test.
 */
export function srcsetHasMissingCandidate(value, pageDir, exists = existsSync) {
  return srcsetExistingCandidates(value, pageDir, exists).length < parseSrcset(value).length;
}

/**
 * The candidates of a srcset that are usable: absolute, data: or external URLs,
 * plus page-local ones whose file is in the mirror. A raw `%` in a real filename
 * (`100%-off.jpg`) is tried undecoded when it does not decode.
 */
export function srcsetExistingCandidates(value, pageDir, exists = existsSync) {
  const keep = [];
  for (const c of parseSrcset(value)) {
    const u = c.url;
    if (/^(?:[a-z][a-z0-9+.-]*:|\/\/)/i.test(u)) {
      keep.push(c); // absolute / data: / external
      continue;
    }
    const raw = u.split('#')[0].split('?')[0];
    const paths = [raw];
    try {
      const d = decodeURIComponent(raw);
      if (d !== raw) paths.unshift(d);
    } catch {
      // keep only the undecoded form
    }
    const resolve = (p) =>
      p.startsWith('/') ? join(siteRootForCheck(pageDir), p) : join(pageDir, p);
    if (paths.some((p) => exists(resolve(p)))) keep.push(c);
  }
  return keep;
}

// Resolve the site root for a root-relative candidate: the nearest ancestor that
// holds index.html at the top of the clone. Callers in the main pass set it once.
let SITE_ROOT_FOR_CHECK = null;
function siteRootForCheck(pageDir) {
  return SITE_ROOT_FOR_CHECK || pageDir;
}
export function setSiteRootForCheck(root) {
  SITE_ROOT_FOR_CHECK = root;
}

export function isSrcsetArtifactPath(p) {
  return /\s\d+(?:\.\d+)?[wx],/.test(p);
}

/** Local filename for a remote asset: stable, collision-free, extension-preserving. */
export function localAssetName(url) {
  const hash = createHash('sha1').update(url).digest('hex').slice(0, 16);
  let ext = '';
  try {
    ext = extname(new URL(url).pathname).toLowerCase();
  } catch {
    /* keep empty */
  }
  if (!/^\.[a-z0-9]{1,5}$/.test(ext)) ext = '';
  return `${hash}${ext}`;
}

/**
 * The live URL a mirrored page came from. httrack writes directory pages as
 * `<path>/index.html`, so those map back to the directory URL.
 */
export function originUrlForPage(pageRelPath, domain) {
  const rel = pageRelPath.split(sep).join('/').replace(/^\/+/, '');
  if (rel === 'index.html') return `https://${domain}/`;
  if (rel.endsWith('/index.html')) return `https://${domain}/${rel.slice(0, -'index.html'.length)}`;
  return `https://${domain}/${rel}`;
}

/**
 * Same-site <loc> URLs in a sitemap document, split into child sitemaps and
 * pages. WordPress menus that link only #anchors leave most pages unreachable
 * by link-following (soulcap.org: 23 of ~67 captured), so 702 seeds httrack
 * with every page the site's own sitemap lists.
 */
export function sitemapLocs(xml, domain) {
  const host = (h) => h === domain || h === `www.${domain}`;
  const sitemaps = [];
  const pages = [];
  for (const m of String(xml).matchAll(/<loc>\s*(?:<!\[CDATA\[)?\s*([^<\]\s]+)/gi)) {
    let u;
    try {
      u = new URL(m[1].replace(/&amp;/g, '&'));
    } catch {
      continue;
    }
    if (!/^https?:$/.test(u.protocol) || !host(u.hostname.toLowerCase())) continue;
    u.hash = '';
    // httrack only admits the apex host, so a www <loc> would land outside the
    // served folder; seed the apex form.
    u.hostname = domain;
    if (/\.xml\.gz$/i.test(u.pathname)) continue;
    // Category/tag archives and author pages are reached from the posts
    // themselves and cost httrack budget that real pages need (soulcap.org).
    if (/wp-sitemap-(taxonomies|users)-/i.test(u.pathname)) continue;
    (/\.xml$/i.test(u.pathname) ? sitemaps : pages).push(u.href);
  }
  return { sitemaps, pages };
}

/** Every page URL the site's sitemaps list (bounded); [] when it has none. */
async function sitemapSeeds(
  domain,
  ua,
  { maxSitemaps = 50, maxPages = 2000, budgetMs = 120_000 } = {},
) {
  const roots = ['/wp-sitemap.xml', '/sitemap_index.xml', '/sitemap.xml'];
  const deadline = Date.now() + budgetMs;
  for (const root of roots) {
    if (Date.now() > deadline) break;
    const queue = [`https://${domain}${root}`];
    const seen = new Set();
    const pages = new Set();
    while (
      queue.length &&
      seen.size < maxSitemaps &&
      pages.size < maxPages &&
      Date.now() < deadline
    ) {
      const url = queue.shift();
      if (seen.has(url)) continue;
      seen.add(url);
      let xml;
      try {
        const r = await fetch(url, {
          headers: { 'user-agent': ua },
          signal: AbortSignal.timeout(20_000),
        });
        if (!r.ok) continue;
        xml = await r.text();
      } catch {
        continue;
      }
      const { sitemaps, pages: found } = sitemapLocs(xml, domain);
      queue.push(...sitemaps);
      for (const p of found) if (pages.size < maxPages) pages.add(p);
    }
    if (pages.size) return [...pages];
  }
  return [];
}

/**
 * Page and post links from the WordPress REST API, published only. A page no
 * menu or sitemap links to is otherwise never copied (educationandempowerment.org
 * /183-2/ and /187-2/, whose sitemap.xml lists the home page alone, 2026-12-14).
 * Pure: `json` is one /wp-json/wp/v2/<type> response body.
 */
export function restPageLinks(json, domain) {
  let items;
  try {
    items = JSON.parse(json);
  } catch {
    return [];
  }
  if (!Array.isArray(items)) return [];
  const bare = String(domain)
    .replace(/^www\./i, '')
    .toLowerCase();
  const out = [];
  for (const it of items) {
    if (!it || typeof it.link !== 'string' || (it.status && it.status !== 'publish')) continue;
    let u;
    try {
      u = new URL(it.link);
    } catch {
      continue;
    }
    const h = u.hostname.toLowerCase().replace(/^www\./, '');
    if (!/^https?:$/.test(u.protocol) || h !== bare || u.search) continue;
    u.hash = '';
    u.hostname = domain;
    out.push(u.href);
  }
  return out;
}

async function restSeeds(domain, ua, { budgetMs = 60_000 } = {}) {
  const deadline = Date.now() + budgetMs;
  const out = new Set();
  for (const type of ['pages', 'posts']) {
    for (let page = 1; page <= 10 && Date.now() < deadline; page++) {
      let body;
      try {
        const r = await fetch(
          `https://${domain}/wp-json/wp/v2/${type}?per_page=100&page=${page}&_fields=link,status`,
          { headers: { 'user-agent': ua }, signal: AbortSignal.timeout(20_000) },
        );
        if (!r.ok) break;
        body = await r.text();
      } catch {
        break;
      }
      restPageLinks(body, domain).forEach((l) => out.add(l));
      // Stop on the raw page size: filtering (drafts, ?page_id= links) can
      // shorten a full page, and later pages would never be read.
      let raw = 0;
      try {
        const items = JSON.parse(body);
        raw = Array.isArray(items) ? items.length : 0;
      } catch {
        raw = 0;
      }
      if (raw < 100) break;
    }
  }
  return [...out];
}

/**
 * Normalize an --only list into root-relative page paths ("/", "/about-us/").
 * Throws on anything that is not a same-site path, so a typo cannot widen the copy.
 */
export function parseOnlyPaths(spec) {
  const out = [];
  for (const raw of String(spec || '').split(',')) {
    const s = raw.trim();
    if (!s) continue;
    if (!s.startsWith('/') || /[*?#\s]|\.\./.test(s))
      throw new Error(`--only: not a plain site path: ${s}`);
    const path = s === '/' || /\.[a-z0-9]{2,5}$/i.test(s) || s.endsWith('/') ? s : `${s}/`;
    if (!out.includes(path)) out.push(path);
  }
  return out;
}

/** httrack filters that admit only the listed pages, plus WordPress asset folders. */
export function onlyFilters(domain, paths) {
  return [
    '-*',
    `+${domain}/wp-content/*`,
    `+${domain}/wp-includes/*`,
    ...paths.flatMap((p) =>
      p.endsWith('/') ? [`+${domain}${p}`, `+${domain}${p}index.html`] : [`+${domain}${p}`],
    ),
  ];
}

/**
 * Remove the href from links to this site's pages that were not copied, so an
 * --only copy neither 404s nor points back at the old host. The home page,
 * /wp-content/ and /wp-includes/ assets, and in-page anchors are left alone.
 */
export function unlinkUncopiedPages(html, domain, keptPaths) {
  // httrack always fetches the home page (its start URL), so it is always kept.
  const kept = new Set(
    ['/', ...keptPaths].map((p) =>
      (p.endsWith('/') || /\.[a-z0-9]{2,5}$/i.test(p) ? p : `${p}/`).toLowerCase(),
    ),
  );
  const esc = domain.replace(/[.]/g, '\\.');
  const re = new RegExp(
    `(<a\\b[^>]*?)\\s+href\\s*=\\s*(["'])((?:https?:)?//(?:www\\.)?${esc}(?=[/"'?#])|(?=/(?!/)))([^"'#?]*)([^"']*)\\2`,
    'gi',
  );
  return String(html).replace(re, (all, head, _q, _origin, path, _rest) => {
    let p = path || '/';
    p = p.replace(/index\.html?$/i, '');
    // An asset in the WordPress folders the filters copy. Anything else that was
    // not listed (wp-login.php, a stray PDF) was not copied and would 404.
    if (/^\/wp-(?:content|includes)\//i.test(p)) return all;
    if (!p.endsWith('/') && !/\.[a-z0-9]{2,5}$/i.test(p)) p += '/';
    return kept.has(p.toLowerCase()) ? all : head;
  });
}

/**
 * Off-host asset URLs a copy must carry with it: anything under /wp-content/ on
 * another host (a staging or template site's uploads), and images on hosts that
 * serve only one site's pasted images. The Online Impacts sites on Krystal load
 * their images from *.oidev.org / *.oitemplates.org, which die with the reseller
 * account (QA of teamwrangell, lighthouseycs, muckfichigan, 2026-12-06).
 * Returns unique absolute URLs, in order of appearance.
 */
export function crossHostAssetUrls(text, domain) {
  const own = (h) => h === domain || h === `www.${domain}`;
  const found = [];
  // The path stops at an HTML-escaped quote (an inline style's url(&quot;...&quot;))
  // and at a backslash (a JS string). JSON's escaped slashes are read as plain ones.
  const re =
    /(?:https?:)?\/\/([a-z0-9.-]+\.[a-z]{2,})(\/(?:(?!&quot;|&#0?3[49];|&#x2[27];)[^\s"'()<>,\\])*)/gi;
  const src = String(text);
  for (const m of `${src}\n${src.replace(/\\\//g, '/')}`.matchAll(re)) {
    const host = m[1].toLowerCase();
    if (own(host)) continue;
    const path = m[2].replace(/&amp;/g, '&');
    const imageHost = /^lh\d+(?:-rt)?\.googleusercontent\.com$|^images\.rawpixel\.com$/.test(host);
    if (!/\/wp-content\//i.test(path) && !imageHost) continue;
    const url = `https://${host}${path}`;
    if (!found.includes(url)) found.push(url);
  }
  return found;
}

/** Where httrack writes a seeded page URL under the site root. */
export function seedLocalPath(url) {
  const p = decodeURIComponent(new URL(url).pathname).replace(/^\/+/, '');
  if (p === '') return 'index.html';
  return p.endsWith('/') ? `${p}index.html` : /\.[a-z0-9]{2,5}$/i.test(p) ? p : `${p}/index.html`;
}

/**
 * Same-site paths a captured page forwards the visitor to on load: a meta
 * refresh, or a plain `location = '/x/'` / `location.href = ...` /
 * `location.replace('/x/')` script. WordPress on PATHINFO permalinks serves
 * /index.php/our-stories/ as such a forward to /our-stories/, and httrack
 * captures only the forwarding page (e2inc.org, 702 run 47654213294). Other
 * hosts and a forward back to the same page are ignored.
 */
export function forwardTargets(html, pagePath, domain) {
  const own = String(domain)
    .toLowerCase()
    .replace(/^www\./, '');
  const norm = (p) => {
    const q = p.replace(/\/index\.html?$/i, '/');
    return q.endsWith('/') ? q : `${q}/`;
  };
  const found = new Set();
  // Returns still-encoded pathnames: the fetch URL is built from them, and only
  // the local-file check (seedLocalPath) decodes, once.
  const add = (raw) => {
    let u;
    try {
      u = new URL(String(raw).trim().replace(/&amp;/g, '&'), `http://local.invalid${pagePath}`);
    } catch {
      return;
    }
    if (!/^https?:$/.test(u.protocol)) return;
    const host = u.hostname.toLowerCase().replace(/^www\./, '');
    if (host !== 'local.invalid' && host !== own) return;
    let decoded;
    try {
      decoded = decodeURIComponent(u.pathname);
    } catch {
      return;
    }
    if (norm(decoded) === norm(pagePath)) return;
    found.add(u.pathname);
  };
  // metaRefreshTarget hands back a decoded path; re-encode it so it is not
  // decoded a second time below.
  const meta = metaRefreshTarget(html, pagePath, domain);
  if (meta) add(meta.split('/').map(encodeURIComponent).join('/'));
  // Navigation only: `location = '...'`, `window.location.href = '...'`,
  // `location.replace('...')`. Not data-location="...", obj.location = ...,
  // or a `var location = ...` declaration.
  const js =
    /(?<![\w$.\-])(?<!\b(?:var|let|const)\s+)(?:(?:window|document|top|self)\.)?location(?:\.href)?\s*=(?!=)\s*["']([^"']+)["']|(?<![\w$.\-])(?:(?:window|document|top|self)\.)?location\.replace\(\s*["']([^"']+)["']\s*\)/g;
  for (const m of String(html).matchAll(js)) add(m[1] || m[2]);
  return [...found];
}

/**
 * Whether a forward target (an encoded pathname from forwardTargets) may be
 * fetched: no whitespace or `..` segment once decoded, not an admin, login,
 * feed or REST path (the main pass drops those too), and not under an
 * operator --exclude prefix. Start URLs bypass httrack's filters, so this is
 * the only place those rules apply to the forward pass.
 */
export function forwardTargetAllowed(path, excludedPrefixes = []) {
  let decoded;
  try {
    decoded = decodeURIComponent(path);
  } catch {
    return false;
  }
  if (/\s/.test(decoded)) return false;
  if (decoded.split('/').some((seg) => seg === '..' || seg === '.')) return false;
  if (/(^|\/)(wp-login\.php|wp-admin|wp-json|xmlrpc[^/]*|feed)(\/|$)/i.test(decoded)) return false;
  const dir = (decoded.endsWith('/') ? decoded : `${decoded}/`).toLowerCase();
  return !excludedPrefixes.some((p) => dir.startsWith(p.toLowerCase()));
}

/**
 * Copy files from src into dest without replacing anything already there; a
 * name that exists in dest as the other kind (file vs folder) is skipped.
 * (fs.cpSync with force:false aborted the whole Node process on such a
 * collision when tried.)
 */
export function mergeTreeNoOverwrite(src, dest) {
  let copied = 0;
  for (const e of readdirSync(src, { withFileTypes: true })) {
    const from = join(src, e.name);
    const to = join(dest, e.name);
    if (e.isDirectory()) {
      if (existsSync(to) && !statSync(to).isDirectory()) continue;
      if (!existsSync(to)) mkdirSync(to, { recursive: true });
      copied += mergeTreeNoOverwrite(from, to);
    } else if (e.isFile() && !existsSync(to)) {
      copyFileSync(from, to);
      copied++;
    }
  }
  return copied;
}

/** The URL path a captured file under the site root was served at. */
export function pagePathForFile(relPath) {
  const p = '/' + relPath.split(sep).join('/');
  return p.endsWith('/index.html') ? p.slice(0, -'index.html'.length) : p;
}

/**
 * True when a captured page is a host's bot challenge or interstitial rather
 * than the site (Imunify360 "One moment, please...", Cloudflare "Just a
 * moment..."). cvrs-us.org's whole copy was one such page and passed every
 * gate because a challenge page is self-contained (702 run 47616153940).
 */
export function isChallengePage(html) {
  // One list of signatures for the home-page gate and the every-page gate
  // (lockouts, critical errors and challenge titles): clone-blocked-pages.mjs.
  return blockedPageReason(html) !== null;
}

if (process.argv.includes('--self-test')) {
  const cases = [
    {
      name: 'entity-escaped JSON: every URL in the blob is rewritten',
      domain: 'example.org',
      in:
        '{&quot;url&quot;:&quot;https://example.org/wp-content/a.jpg&quot;},' +
        '{&quot;url&quot;:&quot;https://example.org/wp-content/b.webp&quot;}',
      want:
        '{&quot;url&quot;:&quot;/wp-content/a.jpg&quot;},' +
        '{&quot;url&quot;:&quot;/wp-content/b.webp&quot;}',
    },
    {
      name: 'JSON-escaped slashes are preserved',
      domain: 'example.org',
      in: '"bg":"https:\\/\\/example.org\\/wp-content\\/c.png"',
      want: '"bg":"\\/wp-content\\/c.png"',
    },
    {
      name: 'www host is localized too',
      domain: 'example.org',
      in: '<img src="https://www.example.org/wp-content/d.jpg">',
      want: '<img src="/wp-content/d.jpg">',
    },
    {
      name: 'other hosts are left alone',
      domain: 'example.org',
      in: '<img src="https://cdn.other.com/e.jpg">',
      want: '<img src="https://cdn.other.com/e.jpg">',
    },
    {
      name: 'bare origin becomes root',
      domain: 'example.org',
      in: '<a href="https://example.org">home</a>',
      want: '<a href="/">home</a>',
    },
  ];
  let failed = 0;
  for (const c of cases) {
    const got = localizeLegacyUrls(c.in, c.domain);
    if (got !== c.want) {
      failed++;
      console.error(`FAIL ${c.name}\n  want: ${c.want}\n  got : ${got}`);
    } else {
      console.log(`ok   ${c.name}`);
    }
  }

  // srcset repair. The mangled strings below are verbatim from the clone that
  // shipped in FFC-EX-canadatokeywestcoastalrun.org#68, where 167 attributes and
  // 37 fabricated files went out with a green build.
  const MANGLED_ATTR =
    '../../../../wp-content/uploads/2015/11/20151104_083235-300x169.jpg%20300w%2c%20' +
    'https_/x.org/wp-content/uploads/2015/11/20151104_083235-1024x576.jp/20151104_083235.e3.dela';
  const MANGLED_PATH =
    'public/wp-content/smush-webp/2015/07/20150713_114143-300x169.jpg.webp 300w, ' +
    'https_/x.org/wp-content/smush-webp/2015/07/20150713_114143-/20150713_114143.148.del';
  const ONLY_HTML =
    '<a href="https://x.org/about-us/">A</a> <a href="https://x.org/spam-post/">S</a> ' +
    '<a class="b" href="/blog/">B</a> <a href="https://www.x.org/">H</a> <a href="#top">T</a> ' +
    '<a href="/wp-content/f.pdf">F</a> <a href="https://other.org/x/">O</a> <a href="//x.org/donate">D</a>';
  const onlyOut = unlinkUncopiedPages(ONLY_HTML, 'x.org', ['/', '/about-us/', '/donate/']);
  const XHOST =
    '<img src="https://nurse.oidev.org/wp-content/uploads/2024/01/a.jpg" ' +
    'srcset="https://block20.oitemplates.org/wp-content/uploads/b-300.jpg 300w, //block20.oitemplates.org/wp-content/uploads/b.jpg 900w">' +
    '<div style="background:url(https://x.org/wp-content/uploads/own.jpg)"></div>' +
    '<img src="https://lh7-rt.googleusercontent.com/docsz/AD_abc?key=1">' +
    '<a href="https://other.org/page/">x</a><img src="https://cdn.other.org/logo.png">';
  const xhost = crossHostAssetUrls(XHOST, 'x.org');
  const xhostEsc = crossHostAssetUrls(
    '<div style="background-image:url(&quot;https://h.oidev.org/wp-content/a.jpg&quot;)"></div>' +
      '<div data-settings="{&quot;bg&quot;:&quot;https:\\/\\/h.oidev.org\\/wp-content\\/b.jpg&quot;}"></div>' +
      "<script>var u='https://h.oidev.org/wp-content/c.jpg\\';</script>",
    'x.org',
  );
  const homeOut = unlinkUncopiedPages(
    '<a href="https://x.org/">L</a><a href="https://X.ORG/About-Us/">A</a>' +
      '<a href="/wp-login.php">W</a><a href="/wp-content/f.pdf">F</a>',
    'x.org',
    ['/about-us/'],
  );
  const checks = [
    [
      'off-host uploads: an escaped quote, a JSON-escaped slash or a JS backslash ends the URL',
      xhostEsc.join(' ') ===
        [
          'https://h.oidev.org/wp-content/a.jpg',
          'https://h.oidev.org/wp-content/c.jpg',
          'https://h.oidev.org/wp-content/b.jpg',
        ].join(' '),
    ],
    [
      '--only: the home page is always kept, paths compare without case, unlisted .php is unlinked',
      homeOut ===
        '<a href="https://x.org/">L</a><a href="https://X.ORG/About-Us/">A</a>' +
          '<a>W</a><a href="/wp-content/f.pdf">F</a>',
    ],
    [
      "off-host uploads: another host's /wp-content/ and pasted-image hosts are carried; own host and others are not",
      xhost.join(' ') ===
        [
          'https://nurse.oidev.org/wp-content/uploads/2024/01/a.jpg',
          'https://block20.oitemplates.org/wp-content/uploads/b-300.jpg',
          'https://block20.oitemplates.org/wp-content/uploads/b.jpg',
          'https://lh7-rt.googleusercontent.com/docsz/AD_abc?key=1',
        ].join(' '),
    ],
    [
      '--only: links to copied pages stay, links to uncopied pages are unlinked',
      onlyOut.includes('href="https://x.org/about-us/"') &&
        onlyOut.includes('href="https://www.x.org/"') &&
        onlyOut.includes('href="//x.org/donate"') &&
        !onlyOut.includes('spam-post') &&
        onlyOut.includes('<a>S</a>') &&
        onlyOut.includes('<a class="b">B</a>'),
    ],
    [
      '--only: in-page anchors, assets and other sites are left alone',
      onlyOut.includes('href="#top"') &&
        onlyOut.includes('href="/wp-content/f.pdf"') &&
        onlyOut.includes('href="https://other.org/x/"'),
    ],
    [
      '--only: paths are normalized and a wildcard or foreign URL is refused',
      parseOnlyPaths('/, /about-us,/about-us/,/team').join(' ') === '/ /about-us/ /team/' &&
        (() => {
          try {
            parseOnlyPaths('/blog/*');
            return false;
          } catch {
            return true;
          }
        })() &&
        (() => {
          try {
            parseOnlyPaths('https://x.org/');
            return false;
          } catch {
            return true;
          }
        })(),
    ],
    [
      '--only: httrack filters admit the listed pages and WordPress assets only',
      onlyFilters('x.org', ['/', '/team/']).join(' ') ===
        '-* +x.org/wp-content/* +x.org/wp-includes/* +x.org/ +x.org/index.html +x.org/team/ +x.org/team/index.html',
    ],
    [
      'srcset: three WordPress candidates parse',
      parseSrcset('a-300.jpg 300w, a-1024.jpg 1024w, a.jpg 2048w').length === 3,
    ],
    [
      'srcset: a comma inside a URL is not a separator',
      parseSrcset('/Svgs/Goal-of-$1,000,000.svg 300w, /Svgs/big.svg 600w').length === 2 &&
        parseSrcset('/Svgs/Goal-of-$1,000,000.svg 300w')[0].url === '/Svgs/Goal-of-$1,000,000.svg',
    ],
    [
      'srcset: round trip is lossless',
      serializeSrcset(parseSrcset('a-300.jpg 300w, a.jpg 2048w')) === 'a-300.jpg 300w, a.jpg 2048w',
    ],
    ['srcset: candidate without a descriptor', parseSrcset('a.jpg, b.jpg 2x').length === 2],
    ['collapsed attribute is detected (percent-encoded)', isCollapsedSrcset(MANGLED_ATTR)],
    [
      'collapsed detection ignores a healthy attribute',
      !isCollapsedSrcset('/a-300.jpg 300w, /a.jpg 2048w'),
    ],
    ['artifact path is detected (literal separators)', isSrcsetArtifactPath(MANGLED_PATH)],
    [
      'lazy-load data-srcset is captured with its prefix',
      (() => {
        SRCSET_ATTR_RE.lastIndex = 0;
        const m = SRCSET_ATTR_RE.exec('<img data-src="a.jpg" data-srcset="a.jpg 1x">');
        return m && m[1] === 'data-srcset';
      })(),
    ],
    [
      'a localized-but-collapsed candidate with no file is detected (browncanyonranch.org)',
      srcsetHasMissingCandidate(
        '../wp-content/uploads/2022/06/house-exterior-set6-browncanranch-010815-1-2-3-/browncanyonranch.org/wp-content/uploads/2022/06/house-exterior-set6-browncanranch-010815-1-2-3-4-5hdr_1_orig-4',
        '/m/gallery',
        () => false,
      ),
    ],
    [
      'a healthy srcset whose files exist is kept',
      !srcsetHasMissingCandidate('../a-300.jpg 300w, https://cdn.x/b.jpg 600w', '/m/p', () => true),
    ],
    [
      'data-original-srcset is captured with its whole prefix',
      (() => {
        SRCSET_ATTR_RE.lastIndex = 0;
        const m = SRCSET_ATTR_RE.exec('<img data-original-srcset="a.jpg 1x">');
        return m && m[1] === 'data-original-srcset';
      })(),
    ],
    [
      'candidates resolve against the page dir, the site root, query/fragment and percent-decoding',
      (() => {
        setSiteRootForCheck('/m');
        const files = new Set(['/m/p/a b.jpg', '/m/wp-content/c.jpg', '/m/p/100%-off.jpg']);
        const keep = srcsetExistingCandidates(
          'a%20b.jpg 1x, /wp-content/c.jpg?ver=2#x 2x, 100%-off.jpg 3x, missing.jpg 4x, //cdn.x/d.jpg 5x',
          '/m/p',
          (f) => files.has(f.split(sep).join('/')),
        );
        setSiteRootForCheck(null);
        return (
          serializeSrcset(keep) ===
          'a%20b.jpg 1x, /wp-content/c.jpg?ver=2#x 2x, 100%-off.jpg 3x, //cdn.x/d.jpg 5x'
        );
      })(),
    ],
    [
      'artifact detection spares a normal sized-image filename',
      !isSrcsetArtifactPath('public/uploads/a-300x169.jpg'),
    ],
    [
      'artifact detection spares a real filename containing commas',
      !isSrcsetArtifactPath('public/Svgs/Goal-of-$1,000,000.svg'),
    ],
    [
      'asset name is deterministic and keeps the extension',
      localAssetName('https://x.org/a.jpg.webp') === localAssetName('https://x.org/a.jpg.webp') &&
        localAssetName('https://x.org/a.jpg.webp').endsWith('.webp'),
    ],
    [
      'asset name survives a query string',
      localAssetName('https://x.org/a.png?ver=6.8').endsWith('.png'),
    ],
    [
      'directory pages map back to the directory URL',
      originUrlForPage('blog/post/index.html', 'x.org') === 'https://x.org/blog/post/',
    ],
    [
      'sitemap: child sitemaps and same-site pages are split; other hosts dropped',
      (() => {
        const r = sitemapLocs(
          '<sitemapindex><sitemap><loc>https://x.org/wp-sitemap-posts-page-1.xml</loc></sitemap>' +
            '<url><loc>https://www.x.org/people/#top</loc></url>' +
            '<url><loc><![CDATA[https://x.org/a/?p=1&amp;q=2]]></loc></url>' +
            '<url><loc>https://evil.example/x/</loc></url><url><loc>not a url</loc></url></sitemapindex>',
          'x.org',
        );
        return (
          r.sitemaps.join() === 'https://x.org/wp-sitemap-posts-page-1.xml' &&
          r.pages.join() === 'https://x.org/people/,https://x.org/a/?p=1&q=2'
        );
      })(),
    ],
    [
      'seed URLs map to the files httrack writes',
      seedLocalPath('https://x.org/') === 'index.html' &&
        seedLocalPath('https://x.org/people/jo/') === 'people/jo/index.html' &&
        seedLocalPath('https://x.org/about') === 'about/index.html' &&
        seedLocalPath('https://x.org/a/file.pdf') === 'a/file.pdf',
    ],
    [
      'taxonomy and user sub-sitemaps are not followed',
      sitemapLocs(
        '<loc>https://x.org/wp-sitemap-taxonomies-category-1.xml</loc><loc>https://x.org/wp-sitemap-users-1.xml</loc><loc>https://x.org/wp-sitemap-posts-page-1.xml</loc>',
        'x.org',
      ).sitemaps.join() === 'https://x.org/wp-sitemap-posts-page-1.xml',
    ],
    [
      'REST API pages no menu links to are seeded; other hosts, queries and drafts are not',
      restPageLinks(
        JSON.stringify([
          { link: 'https://www.x.org/183-2/', status: 'publish' },
          { link: 'https://x.org/187-2/' },
          { link: 'https://x.org/?page_id=9' },
          { link: 'https://other.org/a/' },
          { link: 'https://x.org/draft/', status: 'draft' },
        ]),
        'x.org',
      ).join() === 'https://x.org/183-2/,https://x.org/187-2/' &&
        restPageLinks('{"code":"rest_no_route"}', 'x.org').length === 0 &&
        restPageLinks('<html>', 'x.org').length === 0,
    ],
    [
      'a host challenge page is recognised; a normal page is not',
      isChallengePage('<html><head><title>One moment, please...</title>') &&
        isChallengePage('<title>Just a moment...</title>') &&
        !isChallengePage('<title>Home | Coastal Run</title>'),
    ],
    [
      'forward targets: meta refresh and a JS location hop to the same site are found',
      forwardTargets(
        '<meta http-equiv="refresh" content="0; url=/our-stories/">',
        '/index.php/our-stories/',
        'x.org',
      ).join() === '/our-stories/' &&
        forwardTargets(
          "<script>window.location.href = 'https://www.x.org/contact-us/';</script>",
          '/index.php/contact-us/',
          'x.org',
        ).join() === '/contact-us/' &&
        forwardTargets("<script>location.replace('/a/')</script>", '/b/', 'x.org').join() === '/a/',
    ],
    [
      'forward targets: another host and a hop back to the same page are ignored',
      forwardTargets(
        "<script>location.href='https://givebutter.com/x'</script>",
        '/donate/',
        'x.org',
      ).length === 0 &&
        forwardTargets(
          '<meta http-equiv="refresh" content="0; url=/donate/index.html">',
          '/donate/',
          'x.org',
        ).length === 0 &&
        forwardTargets("<a href='/x/'>x</a>", '/y/', 'x.org').length === 0,
    ],
    [
      'forward targets: data attributes, property writes and var declarations are not navigation',
      forwardTargets('<div data-location="New York, NY">', '/contact/', 'x.org').length === 0 &&
        forwardTargets('<script>var location = "x";</script>', '/a/', 'x.org').length === 0 &&
        forwardTargets("<script>obj.location = '/z/'</script>", '/a/', 'x.org').length === 0 &&
        forwardTargets("<script>if (location == '/q/') {}</script>", '/a/', 'x.org').length === 0,
    ],
    [
      'forward targets: a page path with a literal % does not throw',
      forwardTargets(
        "<script>location.href='/x/'</script>",
        pagePathForFile(['100%-off', 'index.html'].join(sep)),
        'x.org',
      ).join() === '/x/' &&
        forwardTargets(
          '<meta http-equiv="refresh" content="0; url=/a%3Fb/">',
          '/c/',
          'x.org',
        ).join() === '/a%3Fb/',
    ],
    [
      'forward targets: a meta refresh target is not decoded twice',
      forwardTargets(
        '<meta http-equiv="refresh" content="0; url=/a%253Fb/">',
        '/index.php/a/',
        'x.org',
      ).join() === '/a%253Fb/',
    ],
    [
      'forward targets: whitespace, dot segments, admin/feed paths and excluded prefixes are refused',
      forwardTargetAllowed('/our-stories/') &&
        !forwardTargetAllowed('/a%20evil.com/x/') &&
        !forwardTargetAllowed('/%2e%2e/%2e%2e/etc/') &&
        !forwardTargetAllowed('/wp-login.php') &&
        !forwardTargetAllowed('/wp-admin/x/') &&
        !forwardTargetAllowed('/blog/feed/') &&
        !forwardTargetAllowed('/members/area/', ['/members/']) &&
        !forwardTargetAllowed('/Members/area/', ['/members/']) &&
        !forwardTargetAllowed('/wp-admin') &&
        !forwardTargetAllowed('/blog/wp-json/x/') &&
        !forwardTargetAllowed('/blog/feed') &&
        forwardTargetAllowed('/feedback/'),
    ],
    [
      'a captured file maps back to the page path it was served at',
      pagePathForFile(['index.php', 'our-stories', 'index.html'].join(sep)) ===
        '/index.php/our-stories/' && pagePathForFile('index.html') === '/',
    ],
    [
      'the site root maps to the apex',
      originUrlForPage('index.html', 'x.org') === 'https://x.org/',
    ],
  ];
  for (const [name, ok] of checks) {
    if (ok) console.log(`ok   ${name}`);
    else {
      failed++;
      console.error(`FAIL ${name}`);
    }
  }

  const total = cases.length + checks.length;
  console.log(failed ? `${failed} failure(s)` : `${total}/${total} passed`);
  process.exit(failed ? 2 : 0);
}

const domain = arg('domain');
const out = arg('out');
const depth = parseInt(arg('depth', '8'), 10);
const timeoutSec = parseInt(arg('timeout', '600'), 10);
const extraExcludes = (arg('exclude', '') || '').split(',').filter(Boolean);
let onlyPaths = [];
try {
  onlyPaths = parseOnlyPaths(arg('only', ''));
} catch (e) {
  console.error(`[clone] ERROR: ${e.message}`);
  process.exit(2);
}
if (!domain || !out) {
  console.error('Usage: --domain <domain> --out <dir> [--depth N] [--timeout S] [--exclude /a,/b]');
  process.exit(2);
}

const UA = 'Mozilla/5.0 (FFC static-clone bot; +https://freeforcharity.org)';
// Asset hosts we DO want localized when referenced by the site's pages.
const assetHostFilters = ['+*.gstatic.com/*', '+fonts.googleapis.com/*', '+fonts.gstatic.com/*'];
// WordPress endpoints / dynamic cruft that should never be in a static clone.
const dropFilters = [
  `-${domain}/wp-json/*`,
  `-${domain}/xmlrpc*`,
  '-*/feed/*',
  '-*/comments/feed/*',
  '-*/wp-json/*',
  // Event-calendar views (All-in-One Event Calendar's action_*/cat_ids_*,
  // The Events Calendar's ?ical / ?tribe-bar-date / eventDisplay) are an
  // endless crawl of filter permutations: 494 of 647 pages on
  // instituteofforgiveness.org before the timeout. The calendar page itself
  // and each single event are kept.
  '-*/action_*',
  '-*/cat_ids_*',
  '-*/tag_ids_*',
  '-*/exact_date*',
  '-*?ical=*',
  '-*&ical=*',
  '-*?tribe-bar-date=*',
  '-*&tribe-bar-date=*',
  '-*?eventDisplay=*',
  '-*&eventDisplay=*',
  // Uploads are files, never calendar views: keep `action_day.jpg` (last match wins).
  `+${domain}/wp-content/uploads/*`,
  ...extraExcludes.map((p) => `-${domain}${p.startsWith('/') ? '' : '/'}${p.replace(/^\//, '')}/*`),
];

// httrack filter order matters: deny everything, then allow the target domain
// (HTML + same-host assets), then allow specific off-host asset providers.
// --near pulls images/objects referenced by a kept page even if off-domain,
// while -%e0 stops httrack from following <a> links into external HTML sites.
const filters = onlyPaths.length
  ? [...onlyFilters(domain, onlyPaths), ...assetHostFilters, ...dropFilters]
  : ['-*', `+${domain}/*`, ...assetHostFilters, ...dropFilters];

// Seed with the sitemap's pages (deduped against the root, which stays first).
const excludedPrefixes = extraExcludes.map((p) => '/' + p.replace(/^\/+|\/+$/g, '') + '/');
const seeds = (
  onlyPaths.length
    ? onlyPaths.map((p) => `https://${domain}${p}`)
    : [...new Set([...(await sitemapSeeds(domain, UA)), ...(await restSeeds(domain, UA))])]
).filter((u) => {
  if (u === `https://${domain}/`) return false;
  const path = new URL(u).pathname;
  const dir = path.endsWith('/') ? path : path + '/';
  return !excludedPrefixes.some((p) => dir.startsWith(p));
});
console.error(
  onlyPaths.length
    ? `[clone] --only: copying exactly ${onlyPaths.length} page(s): ${onlyPaths.join(' ')}`
    : `[clone] sitemap seeds: ${seeds.length} page(s)`,
);

const args = [
  `https://${domain}/`,
  ...seeds,
  '-O',
  out,
  '--mirror',
  '--near', // grab page assets (images, etc.) even if hosted off-domain
  '-%e0', // external HTML depth 0: do NOT spider into linked external sites
  `-r${depth}`,
  '-c6', // connections
  // A stalled asset used to hold a connection for httrack's default timeout,
  // retried; soulcap.org averaged ~12 s a page against ~0.5 s in a browser and
  // hit the 600 s budget twice (2026-12-06). Give up on one link after 30 s,
  // retry once, and let the runtime-asset sync fetch what was skipped.
  '-T30',
  '-R1',
  '-A50000000', // per-file size cap (50 MB)
  '--robots=0',
  '--disable-security-limits',
  // IPv4 only. GitHub's Ubuntu runners have no IPv6 route; Node's fetch falls
  // back to IPv4, but httrack kept dialling a host's AAAA address and timed out
  // with nothing captured (ghcd.onlineimpacts.org on Hostinger, 2026-12-13).
  '-@i4',
  '-F',
  UA,
  '-%v', // verbose progress
  ...filters,
];

console.error(`[clone] httrack ${domain} (depth=${depth}, timeout=${timeoutSec}s)`);
const cloneStartedAt = Date.now();
const res = spawnSync('httrack', args, {
  stdio: ['ignore', 'ignore', 'inherit'],
  timeout: timeoutSec * 1000,
});
const timedOut = res.error && res.error.code === 'ETIMEDOUT';
if (timedOut) {
  console.error('[clone] httrack hit the time budget; verifying what was captured so far.');
  // Say where the time went: httrack's own log names every link it gave up on.
  try {
    const log = readFileSync(join(out, 'hts-log.txt'), 'utf8').split('\n');
    const errors = log.filter((l) => /Error:/.test(l));
    const byHost = {};
    for (const l of errors) {
      const h = (l.match(/https?:\/\/([^/\s"]+)/) || l.match(/at link ([^/\s"]+)/) || [])[1] || '?';
      byHost[h] = (byHost[h] || 0) + 1;
    }
    console.error(
      `[clone] httrack logged ${errors.length} error(s); by host: ` +
        (Object.entries(byHost)
          .sort((a, b) => b[1] - a[1])
          .map(([h, n]) => `${h} ${n}`)
          .join(', ') || 'none'),
    );
    for (const l of errors.slice(0, 15)) console.error(`   ${l.trim()}`);
  } catch {
    console.error('[clone] (no hts-log.txt to say where the time went)');
  }
} else if (res.status !== 0 && res.status !== null)
  console.error(`[clone] httrack exit ${res.status}`);

const siteRoot = join(out, domain);
if (!existsSync(join(siteRoot, 'index.html'))) {
  console.error(`[clone] ERROR: no index.html at site root ${siteRoot}`);
  process.exit(1);
}

// Forward targets: a captured page that only forwards to another page of the
// site (WordPress PATHINFO permalinks: /index.php/x/ -> /x/) leaves the real
// page uncaptured, and the self-contained gate then refuses the copy. Fetch
// those targets in one extra shallow pass; still-missing ones are warned about
// and left for the gate to name. Not with --only, which copies exactly the
// listed pages.
if (!onlyPaths.length) {
  const pending = new Set();
  const scan = (dir) => {
    for (const e of readdirSync(dir, { withFileTypes: true })) {
      const p = join(dir, e.name);
      if (e.isDirectory()) scan(p);
      else if (/\.html?$/i.test(e.name) && pending.size < 50) {
        let html;
        try {
          html = readFileSync(p, 'utf8');
        } catch {
          continue;
        }
        let found = [];
        try {
          found = forwardTargets(html, pagePathForFile(relative(siteRoot, p)), domain);
        } catch {
          continue;
        }
        for (const t of found) {
          if (!forwardTargetAllowed(t, excludedPrefixes)) continue;
          const url = `https://${domain}${t}`;
          let local;
          try {
            local = seedLocalPath(url);
          } catch {
            continue;
          }
          if (!existsSync(join(siteRoot, local)) && pending.size < 50) pending.add(url);
        }
      }
    }
  };
  scan(siteRoot);
  // The forward pass shares the clone's --timeout budget (at most 5 min of it).
  const remainingMs = timeoutSec * 1000 - (Date.now() - cloneStartedAt);
  if (pending.size && remainingMs < 30_000) {
    console.error(
      `::warning::${pending.size} forward target(s) not captured and no clone time left to fetch them`,
    );
  } else if (pending.size) {
    const targets = [...pending];
    console.error(`[clone] ${targets.length} forward target(s) not captured; fetching them`);
    for (const u of targets.slice(0, 20)) console.error(`   + ${u}`);
    const fwdOut = `${out}-forward-targets`;
    const fwdArgs = [
      ...targets,
      // A separate output dir, merged in below without overwriting: an
      // --update pass over the main mirror would purge every file this pass
      // does not reference (httrack's default -X).
      '-O',
      fwdOut,
      '--near',
      '-%e0',
      '-r1',
      '-c4',
      '-T30',
      '-R1',
      '-A50000000',
      '--robots=0',
      '--disable-security-limits',
      '-@i4',
      '-F',
      UA,
      ...filters,
    ];
    spawnSync('httrack', fwdArgs, {
      stdio: ['ignore', 'ignore', 'inherit'],
      timeout: Math.min(300_000, remainingMs),
    });
    const fwdRoot = join(fwdOut, domain);
    try {
      if (existsSync(fwdRoot)) mergeTreeNoOverwrite(fwdRoot, siteRoot);
    } catch (e) {
      console.error(`::warning::could not merge forward targets: ${e.message}`);
    }
    const still = targets.filter((u) => !existsSync(join(siteRoot, seedLocalPath(u))));
    console.error(`[clone] fetched ${targets.length - still.length} forward target(s)`);
    for (const u of still) console.error(`::warning::forward target still missing: ${u}`);
  }
}

// Walk the captured site root.
const IMG = new Set(['.png', '.jpg', '.jpeg', '.webp', '.gif', '.svg', '.avif', '.ico']);
let htmlPages = 0,
  images = 0,
  totalBytes = 0;
const htmlFiles = [];
const cssFiles = [];
const artifactFiles = [];
function walk(dir) {
  for (const e of readdirSync(dir, { withFileTypes: true })) {
    const p = join(dir, e.name);
    if (e.isDirectory()) {
      walk(p);
      continue;
    }
    if (isSrcsetArtifactPath(p)) {
      // An HTML error page wearing an image extension — never a real asset.
      artifactFiles.push(p);
      continue;
    }
    const ext = extname(e.name).toLowerCase();
    totalBytes += statSync(p).size;
    if (ext === '.html' || ext === '.htm') {
      htmlPages++;
      htmlFiles.push(p);
    } else if (ext === '.css') cssFiles.push(p);
    else if (IMG.has(ext)) images++;
  }
}
walk(out);

// A sitemap page that never made it into the mirror. After a timeout that is a
// silent partial copy (soulcap.org: 47 of 83 seeds), so it fails the run.
const missingSeeds = seeds.filter((u) => {
  try {
    return !existsSync(join(siteRoot, seedLocalPath(u)));
  } catch {
    return false;
  }
});
if (missingSeeds.length) {
  console.error(`[clone] ${missingSeeds.length} sitemap page(s) are not in the mirror:`);
  for (const u of missingSeeds.slice(0, 40)) console.error(`   - ${u}`);
  if (onlyPaths.length) {
    console.error(
      '[clone] ERROR: a page listed in --only was not captured (a 404, or a redirect to a ' +
        'path the list does not name). Fix the list; links to it would 404 after cutover.',
    );
    process.exit(1);
  }
  if (timedOut) {
    console.error(
      '[clone] ERROR: httrack ran out of time before capturing every sitemap page. ' +
        'Rerun with a smaller depth (every page is already a seed) or a larger timeout.',
    );
    process.exit(1);
  }
}

const homeBlocked = blockedPageReason(readFileSync(join(siteRoot, 'index.html'), 'utf8'));
if (homeBlocked) {
  console.error(
    `[clone] ERROR: the home page is a ${homeBlocked} screen, not the site (${htmlPages} HTML page(s) captured).` +
      ' Allowlist the runner on the host, or build the copy from the account backup.',
  );
  process.exit(1);
}

// --only: unlink links to this site's pages that were deliberately not copied.
if (onlyPaths.length) {
  let unlinked = 0;
  for (const f of htmlFiles) {
    const html = readFileSync(f, 'utf8');
    const next = unlinkUncopiedPages(html, domain, onlyPaths);
    if (next !== html) {
      writeFileSync(f, next);
      unlinked++;
    }
  }
  console.error(`[clone] --only: unlinked pages that were not copied in ${unlinked} file(s)`);
}

// Localize legacy URLs httrack could not see, then count what is still external.
//
// httrack rewrites links it finds in markup, but page builders also embed URLs
// inside HTML-entity-escaped JSON (Elementor's data-settings, where a URL is
// delimited by `&quot;` rather than a quote character). Those survive the mirror
// pointing at the host being decommissioned, and after the DNS cutover they
// resolve back to this same static site and 404.
//
// The entity boundary has to stop the match itself, not be trimmed afterwards:
// a global replace resumes scanning after the whole match, so a pattern that
// runs past `&quot;` swallows the rest of the JSON blob and every following URL
// in it silently goes unrewritten.
// Stylesheets too: cache plugins (WP Hummingbird, Autoptimize) write minified
// CSS with absolute `url(https://<host>/wp-content/...)` backgrounds, which
// httrack neither rewrites nor downloads. cortesdesignworks.com's Divi hero
// image kept the page calling the old host (702 run 47613523123).
let localizedInPlace = 0;
for (const f of [...htmlFiles, ...cssFiles]) {
  const html = readFileSync(f, 'utf8');
  const rewritten = localizeLegacyUrls(html, domain);
  if (rewritten !== html) {
    writeFileSync(f, rewritten);
    localizedInPlace++;
  }
}

// Fail when any captured page is a lockout, challenge or error screen. A
// security plugin can let the home page through and lock the crawler out
// part-way, and every page after that is saved as the lockout screen
// (instituteofforgiveness.org: 94 WPMU Defender pages; browncanyonranch.org:
// 7 `indexXXXX.html` stubs; armstrongacesbaseball.org: 3 WordPress critical
// error pages, 2026-12-06). See scripts/clone-blocked-pages.mjs.
// Files named from a script-built URL (`p,window.location.html`) are junk, not
// pages: drop them so neither the check nor the copy carries them.
let scriptUrlArtifacts = 0;
for (let i = htmlFiles.length - 1; i >= 0; i--) {
  if (isScriptUrlArtifact(htmlFiles[i])) {
    console.error(`[clone] removing script-URL junk: ${relative(siteRoot, htmlFiles[i])}`);
    unlinkSync(htmlFiles[i]);
    htmlPages--;
    htmlFiles.splice(i, 1);
    scriptUrlArtifacts++;
  }
}
if (scriptUrlArtifacts)
  console.error(
    `[clone] removed ${scriptUrlArtifacts} file(s) httrack named from a script-built URL`,
  );
const blockedPages = findBlockedPages(htmlFiles);
if (blockedPages.length) {
  console.error(
    `[clone] ERROR: ${blockedPages.length} of ${htmlPages} captured page(s) are a lockout, challenge or error screen, not the site:`,
  );
  for (const { file, reason } of blockedPages.slice(0, 50)) {
    console.error(`  ${relative(siteRoot, file).split(sep).join('/')}  (${reason})`);
  }
  if (blockedPages.length > 50) console.error(`  ... and ${blockedPages.length - 50} more`);
  console.error(
    '[clone] Allowlist the runner in the host or security plugin (WPMU Defender, Imunify360) and rerun,' +
      ' fix the site error, or build the copy from the account backup.',
  );
  process.exit(1);
}

// Repair srcset. httrack collapsed each attribute into one percent-encoded
// pseudo-URL pointing at a 404 stub, and the mangling truncated the tail, so the
// real candidates only exist upstream — re-fetch each page and rebuild from its
// live markup. Paths are emitted root-relative to match localizeLegacyUrls.
const REQUEST_TIMEOUT_MS = 30_000; // --timeout bounds httrack only
const assetsDirName = '_ffc-assets';
const assetsDir = join(siteRoot, assetsDirName);
const downloaded = new Map(); // url -> root-relative path, or null when the fetch failed
let srcsetAttrs = 0,
  srcsetRebuilt = 0,
  srcsetUnalignable = 0,
  pagesRefetched = 0;

async function fetchAsset(url) {
  if (downloaded.has(url)) return downloaded.get(url);
  let localPath = null;
  try {
    const r = await fetch(url, {
      headers: { 'User-Agent': UA },
      redirect: 'follow',
      signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
    });
    const isHtml = /text\/html/i.test(r.headers.get('content-type') || '');
    if (
      r.ok &&
      isHtml &&
      /\.(?:jpe?g|png|gif|webp|avif|svg|ico|css|js|woff2?|ttf|otf|eot|mp4|webm|pdf)(?:[?#]|$)/i.test(
        url,
      )
    ) {
      // A suspended or parked host answers 200 with a placeholder page.
      console.error(`[clone] asset answered with an HTML page, not saved: ${url}`);
    } else if (r.ok) {
      const buf = Buffer.from(await r.arrayBuffer());
      if (buf.length > 0) {
        mkdirSync(assetsDir, { recursive: true });
        const name = localAssetName(url);
        writeFileSync(join(assetsDir, name), buf);
        localPath = `/${assetsDirName}/${name}`;
      }
    } else {
      console.error(`[clone] srcset asset HTTP ${r.status}: ${url}`);
    }
  } catch (e) {
    console.error(`[clone] srcset asset failed: ${url} (${e.message})`);
  }
  downloaded.set(url, localPath);
  return localPath;
}

async function fetchText(url) {
  try {
    const r = await fetch(url, {
      headers: { 'User-Agent': UA },
      redirect: 'follow',
      signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
    });
    return r.ok ? await r.text() : null;
  } catch {
    return null;
  }
}

setSiteRootForCheck(siteRoot);
for (const page of htmlFiles) {
  const html = readFileSync(page, 'utf8');
  const attrs = [];
  SRCSET_ATTR_RE.lastIndex = 0;
  let m;
  while ((m = SRCSET_ATTR_RE.exec(html)))
    attrs.push({
      start: m.index,
      end: m.index + m[0].length,
      attr: m[1],
      quote: m[2],
      value: m[3],
    });
  if (!attrs.length) continue;
  srcsetAttrs += attrs.length;

  const live = await fetchText(originUrlForPage(relative(siteRoot, page), domain));
  pagesRefetched++;
  const liveValues = [];
  if (live) {
    SRCSET_ATTR_RE.lastIndex = 0;
    let lm;
    while ((lm = SRCSET_ATTR_RE.exec(live))) liveValues.push(lm[3]);
  }

  const edits = [];
  if (live && liveValues.length === attrs.length) {
    for (let i = 0; i < attrs.length; i++) {
      const cands = parseSrcset(liveValues[i]);
      for (const c of cands) {
        let abs;
        try {
          abs = new URL(c.url, `https://${domain}/`);
        } catch {
          continue;
        }
        const host = abs.host;
        if (
          host !== domain &&
          host !== `www.${domain}` &&
          !/(\.googleapis|\.gstatic)\.com$/i.test(host)
        )
          continue; // genuinely external, leave alone
        const localPath = await fetchAsset(abs.href);
        if (localPath) c.url = localPath;
      }
      const a = attrs[i];
      edits.push({
        start: a.start,
        end: a.end,
        text: `${a.attr}=${a.quote}${serializeSrcset(cands)}${a.quote}`,
      });
      srcsetRebuilt++;
    }
  } else {
    // Cannot align live markup with the mirror. A collapsed attribute left in
    // place renders a broken image, so drop it and let `src` serve.
    srcsetUnalignable++;
    // A lazy-load attribute may be the only real image on a placeholder `src`,
    // so keep the candidates that exist and drop the attribute only when none do.
    for (const a of attrs) {
      if (isCollapsedSrcset(a.value)) {
        edits.push({ ...a, text: '' });
        continue;
      }
      const all = parseSrcset(a.value);
      const keep = srcsetExistingCandidates(a.value, dirname(page));
      if (keep.length === all.length) continue;
      edits.push({
        ...a,
        text: keep.length ? `${a.attr}=${a.quote}${serializeSrcset(keep)}${a.quote}` : '',
      });
    }
    console.error(
      `[clone] srcset: could not align ${page} (live=${liveValues.length}, mirror=${attrs.length})`,
    );
  }

  if (edits.length) {
    let next = html;
    for (const e of edits.sort((x, y) => y.start - x.start))
      next = next.slice(0, e.start) + e.text + next.slice(e.end);
    writeFileSync(page, next);
  }
}

// Carry off-host uploads with the copy (crossHostAssetUrls says which). A URL
// that cannot be fetched is left as it is, for the self-contained gate to name.
let crossHostLocalized = 0;
let crossHostFailed = 0;
for (const f of [...htmlFiles, ...cssFiles]) {
  const text = readFileSync(f, 'utf8');
  let next = text;
  // Longest first, so a URL that is a prefix of another cannot corrupt it.
  for (const url of crossHostAssetUrls(text, domain).sort((a, b) => b.length - a.length)) {
    const localPath = await fetchAsset(url);
    if (!localPath) {
      crossHostFailed++;
      continue;
    }
    const bare = url.replace(/^https:/, '');
    const forms = [`https:${bare}`, `http:${bare}`, bare];
    for (const form of [...forms, ...forms.map((u) => u.replace(/&/g, '&amp;'))]) {
      // Replace only a whole URL, never the front of a longer one that failed.
      const tail = '(?=["\'()\\s,&\\\\<>]|$)';
      const plain = form.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
      next = next.replace(new RegExp(plain + tail, 'g'), localPath);
      const json = form.replace(/\//g, '\\/').replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
      next = next.replace(new RegExp(json + tail, 'g'), localPath.replace(/\//g, '\\/'));
    }
    crossHostLocalized++;
  }
  if (next !== text) writeFileSync(f, next);
}
if (crossHostLocalized || crossHostFailed)
  console.error(
    `[clone] off-host uploads: ${crossHostLocalized} localized, ${crossHostFailed} could not be fetched`,
  );

// Drop httrack's fabricated srcset files; nothing references them now.
let artifactsRemoved = 0;
for (const f of artifactFiles) {
  try {
    unlinkSync(f);
    artifactsRemoved++;
  } catch {
    /* best effort */
  }
  // ...and the directories httrack made for them, which can carry a real
  // image's exact name (`x-169x300.jpg.webp/`) and pass for that image later
  // (canadatokeywestcoastalrun.org, 2026-12-06). rmdirSync refuses a non-empty
  // directory, so only debris that held nothing else goes.
  for (let d = dirname(f); d.startsWith(siteRoot + sep) && d !== siteRoot; d = dirname(d)) {
    try {
      rmdirSync(d);
    } catch {
      break;
    }
  }
}

// Count http(s) references that remain external (not localized) in the HTML.
const externalRefs = new Set();
const refRe = /(?:src|href)\s*=\s*["'](https?:\/\/[^"']+)["']/gi;
for (const f of htmlFiles.slice(0, 400)) {
  const html = readFileSync(f, 'utf8');
  let m;
  while ((m = refRe.exec(html))) {
    try {
      const host = new URL(m[1]).host;
      if (host !== domain && !host.endsWith('.googleapis.com') && !host.endsWith('.gstatic.com')) {
        externalRefs.add(host);
      }
    } catch {
      /* ignore */
    }
  }
}

const report = {
  domain,
  siteRoot,
  timedOut: Boolean(timedOut),
  htmlPages,
  localizedImages: images,
  totalMB: +(totalBytes / 1048576).toFixed(1),
  localizedInPlace,
  srcsetAttributes: srcsetAttrs,
  srcsetAttributesRebuilt: srcsetRebuilt,
  srcsetPagesRefetched: pagesRefetched,
  // Non-zero means the live page and the mirror disagreed on attribute count, so
  // those responsive images were dropped rather than repaired — re-clone.
  srcsetPagesUnalignable: srcsetUnalignable,
  srcsetArtifactsRemoved: artifactsRemoved,
  srcsetAssetsDownloaded: [...downloaded.values()].filter(Boolean).length,
  srcsetAssetsFailed: [...downloaded.values()].filter((v) => v === null).length,
  remainingExternalHosts: [...externalRefs].sort(),
  // remainingExternalHosts is a static scan of src/href only. It cannot see
  // URLs that JavaScript assembles at runtime (Elementor's content-hashed
  // webpack chunks), so it is NOT sufficient as a cutover gate on its own.
  // Run scripts/sync-runtime-assets.mjs then scripts/verify-no-legacy.mjs.
  gate: 'run sync-runtime-assets.mjs + verify-no-legacy.mjs before cutover',
};
writeFileSync(join(out, 'clone-report.json'), JSON.stringify(report, null, 2));
console.error('[clone] ' + JSON.stringify(report, null, 2));
