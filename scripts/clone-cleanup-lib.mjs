/**
 * Post-clone cleanup for a workflow-702 faithful copy (httrack mirror in public/).
 *
 * Found by the 2026-12-06 overnight QA of the Hostinger and soulcap copies:
 *
 * 1. Cloudflare email obfuscation survives the mirror and breaks every address.
 *    The live sites sit behind Cloudflare, which rewrites `mailto:` links into
 *    `/cdn-cgi/l/email-protection#<hex>` and `<span data-cfemail="<hex>">`
 *    placeholders that its edge-served `email-decode.min.js` undoes in the
 *    browser. httrack rewrites the link to a relative `../cdn-cgi/l/email-protection.html#<hex>`,
 *    and `cleanCloneCruft` then deletes `cdn-cgi/`, so the link points nowhere and
 *    a placeholder shows `[email protected]`. Measured: nochaos 19 broken
 *    contact links, educationandempowerment 15, facinggiants 6, soulcap 75,
 *    canadatokeywest 10 (+10 placeholders). Workflow 706 already decodes these
 *    (`decodeCloudflareEmails` in capture-wordpress-api.mjs); 702 did not, and
 *    its version only matched the absolute `/cdn-cgi/...#hex` form.
 *
 * 2. httrack saves pages that are not pages. It follows strings in inline JS as
 *    if they were links (`$1.html`, `Bun/`, `` `.html ``, `p,window.location.html`)
 *    and stores whatever the server answered: the site's 404 page, or a WP
 *    Defender lockout/masked-login stub. It also mirrors wp-login and wp-admin.
 *    Each becomes a published URL and, because installCloneSitemap reads
 *    public/, an entry in sitemap.xml. Measured: nochaos 49 such files out of
 *    68 HTML files, facinggiants 2 404s plus a Defender stub, my-missions and
 *    educationandempowerment a wp-login copy each.
 *
 * Found by the 2026-12-13 QA of the veterans.onlineimpacts.org copy:
 *
 * 3. httrack saves its own "Page has moved" stub for every URL the server
 *    redirected, under a hashed name (`index0345.html` for `/?p=22`). The only
 *    thing linking to them was WordPress's `<link rel="shortlink">`, so the copy
 *    published six redirect pages and listed them in its sitemap. Likewise the
 *    404 pages httrack saved under wp-content/ for CSS-referenced images
 *    (`events-manager/includes/img/globe.html`), which the walk never entered.
 *
 * 4. WordPress head plumbing (EditURI/xmlrpc, wlwmanifest, oEmbed and feed
 *    alternates, wp-json, shortlink, pingback, generator), the wp-emoji loader
 *    and httrack's "Mirrored from <host>" comments survived into every page:
 *    links to PHP routes a static copy cannot serve, several naming the source
 *    host. 706's capture strips the same set (stripWordPressHeadLinks in
 *    capture-wordpress-api.mjs); 702's did not.
 *
 * decodeCloneEmails, cloneArtifactReason and stripWordPressPlumbing are pure;
 * applyCloneCleanup walks public/ with them and is called by
 * integrate-clone-into-nextjs.mjs.
 */
import { readdirSync, readFileSync, writeFileSync, rmSync } from 'node:fs';
import { join, relative, sep, basename } from 'node:path';
import { findFormSpans, formKind, isPlausibleEmail } from './replace-forms-with-mailto.mjs';

const decodeHex = (hex) => {
  if (!/^[0-9a-f]+$/i.test(hex) || hex.length < 4 || hex.length % 2) return null;
  const key = parseInt(hex.slice(0, 2), 16);
  let out = '';
  for (let i = 2; i < hex.length; i += 2) {
    out += String.fromCharCode(parseInt(hex.slice(i, i + 2), 16) ^ key);
  }
  // A failed decode must leave the markup alone rather than write nonsense.
  return /^[^\s@<>"']+@[^\s@<>"']+\.[^\s@<>"']+$/.test(out) ? out : null;
};

const EMAIL = /^[^\s@<>"']+@[^\s@<>"']+\.[a-z]{2,}$/i;
// Any prefix httrack or the origin may have written before the path: absolute
// URL, root-relative, or a run of ../ segments; with or without httrack's `.html`.
const PROTECTED = String.raw`(?:https?:\/\/[^"'#]*?)?(?:\.{1,2}\/)*\/?cdn-cgi\/l\/email-protection(?:\.html)?`;

/**
 * Turn Cloudflare-obfuscated addresses back into real ones.
 * Returns { html, decoded }.
 */
export function decodeCloneEmails(html) {
  let decoded = 0;
  // Placeholders: <span data-cfemail> (inside an existing link) and the
  // <a class="__cf_email__" data-cfemail> form Cloudflare uses for an address
  // that was not a link, which must come back as a link.
  let out = html.replace(
    /<(span|a)\b[^>]{0,2000}?\bdata-cfemail\s*=\s*["']([0-9a-fA-F]+)["'][^>]{0,2000}>[\s\S]*?<\/\1>/gi,
    (whole, tag, hex) => {
      const addr = decodeHex(hex);
      if (!addr) return whole;
      decoded++;
      return tag.toLowerCase() === 'a' ? `<a href="mailto:${addr}">${addr}</a>` : addr;
    },
  );
  // href="…email-protection(.html)#<hex>"
  out = out.replace(
    new RegExp(String.raw`(href\s*=\s*["'])${PROTECTED}#([0-9a-fA-F]+)(["'])`, 'gi'),
    (whole, pre, hex, post) => {
      const addr = decodeHex(hex);
      if (!addr) return whole;
      decoded++;
      return `${pre}mailto:${addr}${post}`;
    },
  );
  // href="…email-protection(.html)" with no hash, whose visible text is the
  // address (Cloudflare leaves the text alone when it is not itself a link).
  out = out.replace(
    new RegExp(
      String.raw`(<a\b[^>]*?href\s*=\s*["'])${PROTECTED}(["'][^>]*>)\s*([^<\s]+@[^<\s]+)\s*(<\/a>)`,
      'gi',
    ),
    (whole, pre, mid, text, end) => {
      if (!EMAIL.test(text)) return whole;
      decoded++;
      return `${pre}mailto:${text}${mid}${text}${end}`;
    },
  );
  return { html: out, decoded };
}

/** A path segment that only exists because httrack read inline JS as a link. */
// Spaces and apostrophes are left out on purpose: a non-WordPress source can
// legitimately publish "annual report.html".
const JS_STRING_NAME = /[$`",]|&apos;|&quot;|^p,window\.location/;
// Bare JS variable names httrack has been seen to follow, at any depth.
// ajaxWpUrl: a coming-soon plugin on lifelessonslearned.us.org (17 copies).
const JS_VARIABLE_FILES = new Set(['ajaxWpUrl.html']);

/**
 * Should this mirrored HTML file be dropped from public/?
 * `rel` is the path relative to public/ with `/` separators.
 * Returns a short reason string, or null to keep the file.
 */
const WP_NOT_FOUND = /<body\b[^>]*\bclass\s*=\s*["'][^"']*\berror404\b/i;

export function cloneArtifactReason(rel, html) {
  const parts = rel.split('/');
  if (parts[0] === 'wp-content' || parts[0] === 'wp-includes') {
    // Plugin and upload files are never judged by name, but a WordPress 404
    // page is not an asset wherever httrack put it.
    return typeof html === 'string' && WP_NOT_FOUND.test(html)
      ? 'the source answered 404 (WordPress not-found page)'
      : null;
  }
  if (parts.some((p) => JS_STRING_NAME.test(p)) || JS_VARIABLE_FILES.has(parts[parts.length - 1]))
    return 'name came from inline JS';
  if (/^wp-login[^/]*\.html?$/i.test(parts[parts.length - 1]) || parts[0] === 'wp-login.php')
    return 'WordPress login page';
  if (parts[0] === 'wp-admin') return 'WordPress admin page';
  if (typeof html === 'string') {
    if (WP_NOT_FOUND.test(html)) return 'the source answered 404 (WordPress not-found page)';
    if (
      /\/wp-content\/plugins\/wp-defender\//i.test(html) &&
      /class\s*=\s*["'][^"']*\bwp-defender\b/i.test(html)
    )
      return 'WP Defender lockout / masked-login page';
  }
  return null;
}

/**
 * Is this httrack's own redirect stub ("Page has moved", a meta refresh and
 * nothing else)? httrack writes one for every URL the source redirected.
 */
export function isHttrackRedirectStub(html) {
  const s = String(html);
  return (
    s.length < 4096 &&
    /HTTrack/.test(s) &&
    /<title>\s*Page has moved\s*<\/title>/i.test(s) &&
    /<meta[^>]+http-equiv\s*=\s*["']?refresh/i.test(s)
  );
}

// <link rel> values that only point a reader at the WordPress backend (or warm
// a connection to a third party a static copy should not need).
const PLUMBING_RELS = new Set([
  'edituri',
  'wlwmanifest',
  'https://api.w.org/',
  'shortlink',
  'pingback',
  'profile',
  'dns-prefetch',
  'preconnect',
]);
// An `alternate` that names a WordPress route rather than content: RSS feeds,
// oEmbed and the REST API. A hreflang alternate for a real page is kept.
const PLUMBING_HREF =
  /(?:xmlrpc\.php|wlwmanifest|(?:^|\/)wp-json\/|[?&]rest_route=|(?:^|\/)feed\/?(?:$|[?#])|osd\.xml)/i;
// Or a type that only a WordPress route serves (httrack rewrites the href itself).
const PLUMBING_TYPE = /(?:\+oembed|rss\+xml|atom\+xml|rsd\+xml)/i;

const attrValue = (tag, name) => {
  const m = new RegExp(`\\s${name}\\s*=\\s*(["'])([\\s\\S]*?)\\1`, 'i').exec(tag);
  return m ? m[2] : '';
};

/**
 * Strip WordPress plumbing from one cloned page. Scripts and stylesheets the
 * page renders with are never touched; only what points at the dead backend,
 * the emoji loader (it fetches images from s.w.org at runtime), an inline
 * script whose only job is an admin-ajax.php request at load (Forminator's
 * nonce refresh, a 404 on every page view of a copy), and httrack's own
 * "Mirrored from <source host>" comments. Returns { html, removed }.
 */
export function stripWordPressPlumbing(html) {
  const removed = [];
  let out = String(html).replace(/<link\b[^>]*>/gi, (tag) => {
    const rels = attrValue(tag, 'rel').trim().toLowerCase().split(/\s+/);
    const href = attrValue(tag, 'href');
    if (
      rels.some((r) => PLUMBING_RELS.has(r)) ||
      (rels.includes('alternate') &&
        (PLUMBING_HREF.test(href) || PLUMBING_TYPE.test(attrValue(tag, 'type'))))
    ) {
      removed.push(rels.join(' '));
      return '';
    }
    return tag;
  });
  out = out.replace(/<meta\b[^>]*\bname\s*=\s*["']generator["'][^>]*>/gi, () => {
    removed.push('generator');
    return '';
  });
  out = out.replace(/<script\b([^>]*)>([\s\S]*?)<\/script>/gi, (tag, attrs, body) => {
    if (
      /wp-emoji|_wpemojiSettings/i.test(attrs) ||
      /_wpemojiSettings|wp-emoji-release/.test(body)
    ) {
      removed.push('wp-emoji');
      return '';
    }
    if (
      !/\ssrc\s*=/i.test(attrs) &&
      /^\s*(?:jQuery|\$)\s*\(\s*function\s*\(\s*\)\s*\{\s*(?:jQuery|\$)\s*\.\s*(?:ajax|post)\s*\(\s*\{?\s*url\s*:\s*['"][^'"]*admin-ajax\.php['"]/.test(
        body,
      )
    ) {
      removed.push('admin-ajax request at load');
      return '';
    }
    return tag;
  });
  out = out.replace(/<!--\s*(?:Mirrored from|Created by HTTrack)[^>]*?-->\n?/g, () => {
    removed.push('httrack comment');
    return '';
  });
  return { html: out, removed };
}

/**
 * Walk public/ once: drop artifact pages, decode obfuscated emails and strip
 * WordPress plumbing in the rest; then drop httrack redirect stubs nothing
 * links to any more. A stub that a remaining page or stylesheet still names is
 * kept: it is the only thing making that link work.
 * Returns { removed: [{ path, reason }], emailsDecoded, pagesWithEmails, plumbingStripped }.
 */
export function applyCloneCleanup(publicDir) {
  const removed = [];
  const stubs = [];
  const texts = [];
  let emailsDecoded = 0;
  let pagesWithEmails = 0;
  let plumbingStripped = 0;
  const isWp = (rel) => /^wp-(?:content|includes)(?:\/|$)/.test(rel);
  const walk = (dir) => {
    for (const e of readdirSync(dir, { withFileTypes: true })) {
      const p = join(dir, e.name);
      const rel = relative(publicDir, p).split(sep).join('/');
      if (e.isDirectory()) {
        walk(p);
        if (readdirSync(p).length === 0) rmSync(p, { recursive: true, force: true });
        continue;
      }
      if (/\.css$/i.test(e.name)) texts.push(p);
      if (!/\.html?$/i.test(e.name)) continue;
      const html = readFileSync(p, 'utf8');
      const reason = cloneArtifactReason(rel, html);
      if (reason) {
        rmSync(p, { force: true });
        removed.push({ path: rel, reason });
        continue;
      }
      texts.push(p);
      if (isWp(rel)) continue;
      if (isHttrackRedirectStub(html)) {
        stubs.push({ path: p, rel });
        continue;
      }
      const { html: decodedHtml, decoded } = decodeCloneEmails(html);
      const { html: fixed, removed: stripped } = stripWordPressPlumbing(decodedHtml);
      if (fixed !== html) writeFileSync(p, fixed);
      if (decoded) {
        emailsDecoded += decoded;
        pagesWithEmails++;
      }
      if (stripped.length) plumbingStripped++;
    }
  };
  walk(publicDir);
  if (stubs.length) {
    const names = new Map(stubs.map((st) => [st.path, basename(st.path)]));
    const referenced = new Set();
    for (const t of texts) {
      if (names.has(t)) continue;
      const body = readFileSync(t, 'utf8');
      for (const [path, name] of names) if (body.includes(name)) referenced.add(path);
    }
    for (const st of stubs) {
      if (referenced.has(st.path)) continue;
      rmSync(st.path, { force: true });
      removed.push({ path: st.rel, reason: 'httrack redirect stub nothing links to' });
    }
  }
  return { removed, emailsDecoded, pagesWithEmails, plumbingStripped };
}

/* ------------------------------------------------------------------ *
 * Forms -> mailto (Clarke's standard for a copy, 2026-12-13): a form that
 * sends a message opens the visitor's mail app addressed to the charity, with
 * what they typed in the body. The address is written into a small inline
 * script, never read from the page at submit time. Search and sign-in forms,
 * and forms that post to another site (PayPal, Stripe, Zeffy donations), are
 * left exactly as they are.
 * ------------------------------------------------------------------ */

export const FORM_MAILTO_ID = 'ffc-form-mailto';

/** Does this form open tag post somewhere other than this site? */
function postsOffSite(openTag, domain) {
  const action = attrValue(openTag, 'action').trim();
  if (!/^(?:[a-z][a-z0-9+.-]*:)?\/\//i.test(action)) return false;
  try {
    const host = new URL(action.replace(/^\/\//, 'https://')).hostname.toLowerCase();
    const own = String(domain || '')
      .toLowerCase()
      .replace(/^www\./, '');
    return !own || host.replace(/^www\./, '') !== own;
  } catch {
    return true;
  }
}

/** Forms on a page that send a message to the site itself (what the script handles). */
export function siteMessageFormCount(html, domain = '') {
  const s = String(html);
  return findFormSpans(s).spans.filter(({ start, end }) => {
    const form = s.slice(start, end);
    const open = (form.match(/^<form[^>]*>/i) || [''])[0];
    const named = `${attrValue(open, 'class')} ${attrValue(open, 'id')}`;
    return formKind(form) === 'message' && !postsOffSite(open, domain) && !/search/i.test(named);
  }).length;
}

/**
 * The charity's address as the copy itself publishes it: the mailto: address
 * that appears on the most pages (each page counts once), ties broken by first
 * seen. `pages` is [{ html }]. Returns a lower-cased address or null.
 */
export function charityEmailFromPages(pages) {
  const counts = new Map();
  for (const { html } of pages) {
    const seen = new Set();
    for (const m of String(html).matchAll(/mailto:([^"'?&<>\s;,]+)/gi)) {
      let addr;
      try {
        addr = decodeURIComponent(m[1]).trim().toLowerCase();
      } catch {
        continue;
      }
      if (!isPlausibleEmail(addr) || /^(?:no-?reply|wordpress)@|@example\./.test(addr)) continue;
      seen.add(addr);
    }
    for (const a of seen) counts.set(a, (counts.get(a) || 0) + 1);
  }
  let best = null;
  let n = 0;
  for (const [a, c] of counts) if (c > n) [best, n] = [a, c];
  return best;
}

/** The inline script, with the address written into it. */
export function formMailtoScript(email) {
  const to = JSON.stringify(String(email)).replace(/</g, '\\u003c');
  return (
    `<script id="${FORM_MAILTO_ID}">(function(){var TO=${to};` +
    'function t(n){return n?(n.textContent||"").replace(/\\s+/g," ").replace(/\\s*\\*\\s*$/,"").trim():""}' +
    'function lab(f,el){var s="";if(el.id){var ls=f.querySelectorAll("label[for]");' +
    'for(var i=0;i<ls.length;i++)if(ls[i].getAttribute("for")===el.id){s=t(ls[i]);break}}' +
    'if(!s&&el.closest){var c=el.closest("label");if(c)s=t(c)}' +
    'return s||el.getAttribute("aria-label")||el.getAttribute("placeholder")||el.name}' +
    'document.addEventListener("submit",function(e){var f=e.target;if(!f||!f.elements)return;' +
    'var m=(f.getAttribute("method")||"get").toLowerCase();' +
    'if(f.getAttribute("role")==="search"||/search/i.test((f.getAttribute("class")||"")+" "+(f.getAttribute("id")||""))||(m!=="post"&&f.querySelector("[name=s]")))return;' +
    'if(f.querySelector("input[type=password]"))return;' +
    'var a=f.getAttribute("action")||"";if(/^([a-z][a-z0-9+.-]*:)?\\/\\//i.test(a)){' +
    'try{if(new URL(a,location.href).host!==location.host)return}catch(x){return}}' +
    'e.preventDefault();e.stopImmediatePropagation();' +
    'if(f.reportValidity&&!f.reportValidity())return;' +
    'var L=[],G={};for(var i=0;i<f.elements.length;i++){var el=f.elements[i],ty=(el.type||"").toLowerCase();' +
    'if(!el.name||el.disabled||/^(hidden|submit|button|reset|password|file|image)$/.test(ty))continue;' +
    'if(/captcha|nonce|honeypot|_wp_http_referer/i.test(el.name))continue;' +
    'if(el.closest&&el.closest("[aria-hidden=true]"))continue;' +
    'if(ty==="checkbox"||ty==="radio"){if(!el.checked)continue;var k=el.name;' +
    'if(!G[k]){G[k]=[];L.push(G[k])}G[k].push(lab(f,el)||el.value);continue}' +
    'var v=String(el.value||"").trim();if(!v)continue;L.push(lab(f,el)+": "+v)}' +
    'for(var j=0;j<L.length;j++)if(typeof L[j]!=="string")L[j]="Selected: "+L[j].join(", ");' +
    'var ti=(document.title||location.hostname).split(/\\s+[|\\u2013\\u2014-]\\s+/)[0];' +
    'var b=L.join("\\n");if(b.length>1800)b=b.slice(0,1800)+"\\n...";' +
    'b+="\\n\\n(Sent from the form on "+location.href.split("#")[0]+")";' +
    'var u="mailto:"+TO+"?subject="+encodeURIComponent("Website form: "+ti)+"&body="+encodeURIComponent(b);' +
    'window.__ffcMailto=u;location.href=u},true)})();</script>'
  );
}

/**
 * Add the script to a page that has at least one form sending a message to the
 * site, before the LAST `</body>`. Idempotent. The page's forms are left as
 * they are, so their design is kept; the script decides on submit.
 */
export function injectFormMailto(html, email, domain = '') {
  const s = String(html);
  if (s.includes(`id="${FORM_MAILTO_ID}"`) || !siteMessageFormCount(s, domain)) return s;
  const tag = formMailtoScript(email);
  const i = s.toLowerCase().lastIndexOf('</body>');
  return i === -1 ? s + tag : s.slice(0, i) + tag + s.slice(i);
}

/**
 * Turn every message form in public/ into a mailto form. `email` may be
 * omitted: the copy's own most-published address is used. Returns
 * { email, source, pagesWithForms, pagesWired }; when there are forms but no
 * address, nothing is changed and `email` is null so the caller can warn.
 */
export function applyFormMailto(publicDir, { email = '', domain = '' } = {}) {
  const pages = [];
  const walk = (dir) => {
    for (const e of readdirSync(dir, { withFileTypes: true })) {
      const p = join(dir, e.name);
      const rel = relative(publicDir, p).split(sep).join('/');
      if (e.isDirectory()) {
        if (!/^wp-(?:content|includes)$/.test(rel)) walk(p);
      } else if (/\.html?$/i.test(e.name)) {
        pages.push({ path: p, html: readFileSync(p, 'utf8') });
      }
    }
  };
  walk(publicDir);
  const withForms = pages.filter((pg) => siteMessageFormCount(pg.html, domain) > 0);
  let source = 'given';
  let to = String(email || '').trim();
  if (to && !isPlausibleEmail(to)) throw new Error(`not a plausible email address: ${to}`);
  if (!to && withForms.length) {
    to = charityEmailFromPages(pages) || '';
    source = 'most-published mailto on the copy';
  }
  if (!withForms.length || !to) {
    return { email: to || null, source, pagesWithForms: withForms.length, pagesWired: 0 };
  }
  let wired = 0;
  for (const pg of withForms) {
    const next = injectFormMailto(pg.html, to, domain);
    if (next !== pg.html) {
      writeFileSync(pg.path, next);
      wired++;
    }
  }
  return { email: to, source, pagesWithForms: withForms.length, pagesWired: wired };
}

/* ------------------------------------------------------------------ *
 * Root-relative -> page-relative. A copy is first reviewed on
 * https://<org>.github.io/<repo>/, where the Next build serves public/ under a
 * base path, so `/_ffc-assets/x.jpg` (srcset rebuilt by clone-site-static) and
 * `/privacy-policy/` (the FFC footer) resolve to the github.io root and 404,
 * while the page-relative `src` beside them works. Page-relative URLs work both
 * there and on the custom domain.
 * ------------------------------------------------------------------ */

const ROOT_PATH_ATTR =
  /(\s(?:href|src|action|poster|data-src|data-lazy-src|data-bg|data-background)\s*=\s*)(["'])\/(?!\/)([^"']*)\2/gi;
const SRCSET_ATTR = /(\s(?:data-[a-z-]*)?(?:srcset|imagesrcset)\s*=\s*)(["'])([\s\S]*?)\2/gi;
const CSS_ROOT_URL = /(url\(\s*(?:["']|&quot;|&#0?39;|&#x27;)?)\/(?!\/)/gi;
const CSS_ROOT_IMPORT = /(@import\s+["'])\/(?!\/)/gi;

/** The prefix that leads from a file `depth` directories below the root back to it. */
export function rootPrefix(depth) {
  return depth > 0 ? '../'.repeat(depth) : './';
}

// A relative URL that climbs out of the site: httrack writes `../../` from a
// page one level down for the off-host directories it creates
// (`../../fonts.googleapis.com/css2031c.css` on /mission/). A browser clamps
// that at the host root, which is the site root only on a custom domain.
const CLIMB_ATTR =
  /(\s(?:href|src|action|poster|data-src|data-lazy-src|data-bg|data-background)\s*=\s*["'])((?:\.\.\/)+)/gi;

/**
 * Rewrite root-relative URLs in a page `depth` directories below the site
 * root, and cap a relative URL that climbs above the root at the root.
 */
export function relativizeRootUrls(html, depth) {
  const s = String(html);
  // A <base> changes what every relative URL means; leave such a page alone.
  if (/<base\b[^>]*\shref\s*=/i.test(s)) return s;
  const pre = rootPrefix(depth);
  const cap = (ups) => (ups.length / 3 > depth ? pre : ups);
  return s
    .replace(CLIMB_ATTR, (_m, a, ups) => `${a}${cap(ups)}`)
    .replace(ROOT_PATH_ATTR, (_m, a, q, rest) => `${a}${q}${pre}${rest}${q}`)
    .replace(
      SRCSET_ATTR,
      (_m, a, q, v) => `${a}${q}${v.replace(/(^|,\s*)\/(?!\/)/g, `$1${pre}`)}${q}`,
    )
    .replace(CSS_ROOT_URL, `$1${pre}`)
    .replace(CSS_ROOT_IMPORT, `$1${pre}`);
}

/** The same for a stylesheet, whose url()s resolve against the stylesheet itself. */
export function relativizeCssRootUrls(css, depth) {
  const pre = rootPrefix(depth);
  return String(css).replace(CSS_ROOT_URL, `$1${pre}`).replace(CSS_ROOT_IMPORT, `$1${pre}`);
}

/** Apply both across public/. Returns the number of files changed. */
export function relativizePublic(publicDir) {
  let changed = 0;
  const walk = (dir, depth) => {
    for (const e of readdirSync(dir, { withFileTypes: true })) {
      const p = join(dir, e.name);
      if (e.isDirectory()) {
        walk(p, depth + 1);
        continue;
      }
      const isHtml = /\.html?$/i.test(e.name);
      if (!isHtml && !/\.css$/i.test(e.name)) continue;
      // Search-console verification files must keep their exact bytes.
      if (/^google[0-9a-f]+\.html$/i.test(e.name)) continue;
      const before = readFileSync(p, 'utf8');
      const after = isHtml
        ? relativizeRootUrls(before, depth)
        : relativizeCssRootUrls(before, depth);
      if (after !== before) {
        writeFileSync(p, after);
        changed++;
      }
    }
  };
  walk(publicDir, 0);
  return changed;
}

/** The text a visitor reads on a page: no scripts, styles or tags. */
export function visibleText(html) {
  return html
    .replace(/<(script|style|noscript)\b[\s\S]*?<\/\1>/gi, ' ')
    .replace(/<[^>]{0,4000}>/g, ' ')
    .replace(/&nbsp;|&#160;/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

/**
 * Detect a site whose pages all show the same thing to visitors: a
 * "coming soon" / maintenance plugin, or a host challenge on every URL.
 *
 * lifelessonslearned.us.org (2026-12-06) passed every 702 gate with all 18
 * sitemap pages being one "SOMETHING NEW IS COMING SOON!" screen; nothing
 * compared pages with each other. Returns null when fine, otherwise
 * { pages, identical, sample } for the most common visible text.
 * `pages` is a list of { path, html }.
 */
export function uniformPagesFinding(pages, { minPages = 5, share = 0.8 } = {}) {
  if (pages.length < minPages) return null;
  const counts = new Map();
  for (const { html } of pages) {
    const t = visibleText(html);
    counts.set(t, (counts.get(t) || 0) + 1);
  }
  let top = '';
  let n = 0;
  for (const [t, c] of counts) if (c > n) [top, n] = [t, c];
  if (n / pages.length < share) return null;
  return { pages: pages.length, identical: n, sample: top.slice(0, 160) };
}

/** Read every routable page (`index.html` at any depth) under public/. */
export function readRoutablePages(publicDir) {
  const out = [];
  const walk = (dir) => {
    for (const e of readdirSync(dir, { withFileTypes: true })) {
      const p = join(dir, e.name);
      const rel = relative(publicDir, p).split(sep).join('/');
      if (e.isDirectory()) {
        if (rel !== 'wp-content' && rel !== 'wp-includes') walk(p);
      } else if (e.name === 'index.html') {
        out.push({ path: rel, html: readFileSync(p, 'utf8') });
      }
    }
  };
  walk(publicDir);
  return out;
}
