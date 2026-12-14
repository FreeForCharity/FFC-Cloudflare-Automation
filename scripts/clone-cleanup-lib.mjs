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
 * decodeCloneEmails and cloneArtifactReason are pure; applyCloneCleanup walks
 * public/ with them and is called by integrate-clone-into-nextjs.mjs.
 */
import { readdirSync, readFileSync, writeFileSync, rmSync } from 'node:fs';
import { join, relative, sep } from 'node:path';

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
export function cloneArtifactReason(rel, html) {
  const parts = rel.split('/');
  if (parts[0] === 'wp-content' || parts[0] === 'wp-includes') return null;
  if (parts.some((p) => JS_STRING_NAME.test(p)) || JS_VARIABLE_FILES.has(parts[parts.length - 1]))
    return 'name came from inline JS';
  if (/^wp-login[^/]*\.html?$/i.test(parts[parts.length - 1]) || parts[0] === 'wp-login.php')
    return 'WordPress login page';
  if (parts[0] === 'wp-admin') return 'WordPress admin page';
  if (typeof html === 'string') {
    if (/<body\b[^>]*\bclass\s*=\s*["'][^"']*\berror404\b/i.test(html))
      return 'the source answered 404 (WordPress not-found page)';
    if (
      /\/wp-content\/plugins\/wp-defender\//i.test(html) &&
      /class\s*=\s*["'][^"']*\bwp-defender\b/i.test(html)
    )
      return 'WP Defender lockout / masked-login page';
  }
  return null;
}

/** Remove each element whose opening tag matches `open`, with its balanced contents. */
function removeElements(html, open) {
  let s = html;
  for (let guard = 0; guard < 200; guard++) {
    const m = open.exec(s);
    open.lastIndex = 0;
    if (!m) break;
    const tag = /^<([a-z0-9]+)/i.exec(m[0])[1];
    const re = new RegExp(`<(/?)${tag}(?=[\\s>/])[^>]*>`, 'gi');
    // Count tags in markup only: a "<div" inside a script, style or comment
    // is text (wpDiscuz forms carry inline scripts). Same length, so indexes hold.
    const masked = s.replace(
      /<script\b[\s\S]*?<\/script>|<style\b[\s\S]*?<\/style>|<!--[\s\S]*?-->/gi,
      (x) => `${x.slice(0, 7)}${' '.repeat(Math.max(0, x.length - 7))}`,
    );
    re.lastIndex = m.index;
    let depth = 0;
    let end = -1;
    let t;
    while ((t = re.exec(masked))) {
      if (t[1]) {
        if (--depth === 0) {
          end = re.lastIndex;
          break;
        }
      } else if (!t[0].endsWith('/>')) depth++;
    }
    if (end === -1) break;
    s = s.slice(0, m.index) + s.slice(end);
  }
  return s;
}

/**
 * WordPress parts that cannot work on a static copy and fail silently there
 * (2026-12-14 reviews of the Hostinger copies): comment forms, which post to
 * wp-comments-post.php or admin-ajax (wpDiscuz), and the theme credit
 * ("Proudly powered by WordPress", "· Log in"). Contact, donation and pledge
 * forms are left for the per-site review: they need a replacement, not removal.
 * Returns { html, removed }.
 */
export function stripDeadWordPressBits(html) {
  let s = String(html);
  const before = s;
  s = removeElements(s, /<div\b[^>]*\bid=["']respond["'][^>]*>/i);
  s = removeElements(s, /<div\b[^>]*\bid=["']wpdcom["'][^>]*>/i);
  s = removeElements(
    s,
    /<form\b(?=[^>]*(?:wp-comments-post|\bid=["']commentform["']|\bwpd_comm_form\b))[^>]*>/i,
  );
  s = s.replace(/<a\b[^>]*>\s*Proudly powered by WordPress\s*<\/a>/gi, '');
  // The theme's login link, with the separator before it. Bounded whitespace
  // keeps this linear on pages with long blank runs.
  s = s.replace(
    /(?:[ \t]{0,8}(?:&middot;|·|\|))?[ \t]{0,8}<a\b[^>]*wp-login\.php[^>]*>\s{0,4}Log in\s{0,4}<\/a>/gi,
    '',
  );
  s = s.replace(/[ \t]{0,8}(?:&middot;|·)[ \t]{0,8}Log in(?=\s{0,4}<\/)/g, '');
  return { html: s, removed: s !== before };
}

/**
 * Walk public/ once: drop artifact pages, decode obfuscated emails in the rest.
 * Returns { removed: [{ path, reason }], emailsDecoded, pagesWithEmails }.
 */
export function applyCloneCleanup(publicDir) {
  const removed = [];
  let emailsDecoded = 0;
  let pagesWithEmails = 0;
  let wordPressBitsPages = 0;
  const walk = (dir) => {
    for (const e of readdirSync(dir, { withFileTypes: true })) {
      const p = join(dir, e.name);
      const rel = relative(publicDir, p).split(sep).join('/');
      if (e.isDirectory()) {
        if (rel === 'wp-content' || rel === 'wp-includes') continue;
        walk(p);
        if (readdirSync(p).length === 0) rmSync(p, { recursive: true, force: true });
        continue;
      }
      if (!/\.html?$/i.test(e.name)) continue;
      const html = readFileSync(p, 'utf8');
      const reason = cloneArtifactReason(rel, html);
      if (reason) {
        rmSync(p, { force: true });
        removed.push({ path: rel, reason });
        continue;
      }
      const stripped = stripDeadWordPressBits(html);
      const { html: fixed, decoded } = decodeCloneEmails(stripped.html);
      if (stripped.removed) {
        wordPressBitsPages++;
        if (!decoded) writeFileSync(p, fixed);
      }
      if (decoded) {
        writeFileSync(p, fixed);
        emailsDecoded += decoded;
        pagesWithEmails++;
      }
    }
  };
  walk(publicDir);
  return { removed, emailsDecoded, pagesWithEmails, wordPressBitsPages };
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

// Next-built or template-owned folders already carry basePath.
const RELATIVIZE_SKIP_DIRS = new Set(['_next', '_ffc-assets']);
const WP_ONLY_LINK =
  /<link\b[^>]*\brel=["'](?:alternate|EditURI|wlwmanifest|pingback|https:\/\/api\.w\.org\/|shortlink)["'][^>]*>\s*/gi;
const WP_ONLY_HREF = /href=["'][^"']*(?:\/feed\/|wp-json|xmlrpc\.php|oembed)[^"']*["']/i;

/** "/x" seen from a page `prefix` ("./" or "../../") -> prefix + "x"; "//cdn" stays. */
const relativeTo = (url, prefix) =>
  !url.startsWith('/') || url.startsWith('//') ? url : prefix + url.slice(1);

/**
 * Make one HTML or CSS file's root-absolute links ("/x") document-relative,
 * so the copy works both on the github.io project path (/FFC-EX-<domain>/),
 * where "/x" 404s, and on the custom domain after cutover. Absolute links to
 * the site's own domain become relative too, and WordPress-only <link> tags
 * (feeds, wp-json, xmlrpc, oEmbed, EditURI, wlwmanifest, pingback, shortlink)
 * are dropped, since a static host cannot serve them. `depth` is the file's
 * folder depth under public/. Pure; returns { text, refs }. Ported from the
 * Hostinger thread's scripts/relativize-static-links.mjs (FFC-EX-nochaos.org
 * PR 26), run by hand on seven copies on 2026-12-13.
 */
export function relativizeLinks(text, { html, depth, domain = '' }) {
  const prefix = depth ? '../'.repeat(depth) : './';
  let refs = 0;
  const own = domain
    ? new RegExp(
        `^https?://(?:www\\.)?${domain
          .replace(/^www\./i, '')
          .replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}(?=[/?#]|$)/?`,
        'i',
      )
    : null;
  // One link: own-domain absolute -> root-absolute -> document-relative.
  const rel = (u) => {
    const local = own && own.test(u) ? u.replace(own, '/') : u;
    const r = relativeTo(local, prefix);
    if (r !== u) refs++;
    return r;
  };
  // url() in CSS: a stylesheet, a <style> block or a style attribute only.
  const css = (t) =>
    t.replace(/url\(\s*(&quot;|["']?)([^)"'\s]+?)\1\s*\)/gi, (m, q, u) => `url(${q}${rel(u)}${q})`);
  if (!html) return { text: css(text), refs };
  let s = String(text);
  // A <base href> changes what every relative link means; such a page is left
  // as it is rather than rewritten against the wrong base.
  if (/<base\b[^>]*\bhref=/i.test(s)) return { text: s, refs };
  s = s.replace(WP_ONLY_LINK, (m) =>
    WP_ONLY_HREF.test(m) || /EditURI|wlwmanifest|pingback|api\.w\.org|shortlink/i.test(m) ? '' : m,
  );
  // httrack leaves canonical as "index.html": a relative canonical names the
  // wrong page. Drop it rather than guess the published address. This runs
  // before the href pass, which makes an own-domain canonical relative too.
  s = s.replace(
    /<link\b(?=[^>]*\brel=["']canonical["'])(?![^>]*\bhref=["']https?:)[^>]*>\s*/gi,
    '',
  );
  // Link attributes only: content=, value=, alt= and the like are content or
  // metadata (og:url, og:image need absolute URLs) and stay as written.
  s = s.replace(
    /(\s)(href|src|action|poster|data-src|data-bg|data-href)=(["'])([^"']*)\3/gi,
    (m, sp, a, q, u) => {
      let v = rel(u);
      const name = a.toLowerCase();
      // httrack turns protocol-relative embeds (//cdn.embedly.com/...) into
      // http://, which an https page blocks as mixed content (canadatokeywest).
      if (name === 'src' && /^http:\/\//i.test(v)) v = `https://${v.slice(7)}`;
      // "about/index.html" -> "about/": Pages serves the folder, and the address
      // bar no longer shows index.html (2026-12-14 reviews).
      if (name === 'href' && !/^[a-z][a-z0-9+.-]*:|^\/\//i.test(v)) {
        v = v.replace(/(^|\/)index\.html?(?=[?#]|$)/i, '$1') || './';
        // "index.html#team" -> "./#team": a bare "#team" would mean this page.
        if (/^[?#]/.test(v) && !/^[?#]/.test(u)) v = `./${v}`;
      }
      return `${sp}${a}=${q}${v}${q}`;
    },
  );
  // srcset: candidates are separated by a comma and whitespace; a comma inside a
  // URL (Cloudinary w_300,c_fill, Jetpack ?resize=300,200) is left alone.
  s = s.replace(/(\s)(srcset|data-srcset)=(["'])([^"']*)\3/gi, (m, sp, a, q, v) => {
    if (/data:/i.test(v)) return m;
    const out = v
      .split(/(,\s+)/)
      .map((part, k) => (k % 2 ? part : part.replace(/^(\s*)(\S+)/, (x, lead, u) => lead + rel(u))))
      .join('');
    return `${sp}${a}=${q}${out}${q}`;
  });
  // A meta-refresh redirect stub ("Page has moved") points at its target here.
  s = s.replace(
    /(<meta\b[^>]*\bcontent=(["'])\s*\d+\s*;\s*url\s*=\s*)([^"']+)(\2)/gi,
    (m, lead, q, u, tail) => lead + rel(u.trim()) + tail,
  );
  // Inline scripts that load an upload by its root path (a background video's
  // src: '/wp-content/uploads/...', lifelessonslearned.us.org 2026-12-14).
  // Only quoted /wp-content/ and /wp-includes/ strings, plain or JSON-escaped;
  // JSON-LD and scripts with a src are left alone.
  s = s.replace(/(<script\b([^>]*)>)([\s\S]*?)(<\/script>)/gi, (m, open, attrs, body, close) => {
    if (/\bsrc=|application\/ld\+json/i.test(attrs)) return m;
    const out = body.replace(
      /(["'])(\\?\/)(wp-content|wp-includes)(\\?\/)/g,
      (x, q, slash, dir, slash2) => {
        refs++;
        const up = slash === '/' ? prefix : prefix.replace(/\//g, '\\/');
        return `${q}${up}${dir}${slash2}`;
      },
    );
    return open + out + close;
  });
  s = s.replace(/(\sstyle=(["']))([^"']*)\2/gi, (m, lead, q, v) => `${lead}${css(v)}${q}`);
  s = s.replace(
    /(<style\b[^>]*>)([\s\S]*?)(<\/style>)/gi,
    (m, open, body, close) => open + css(body) + close,
  );
  return { text: s, refs };
}

/** Apply relativizeLinks to every HTML and CSS file under public/. Returns { files, refs }. */
export function relativizeStaticLinks(publicDir, domain = '') {
  let files = 0;
  let refs = 0;
  const walk = (dir, depth) => {
    for (const e of readdirSync(dir, { withFileTypes: true })) {
      const p = join(dir, e.name);
      if (e.isDirectory()) {
        if (!RELATIVIZE_SKIP_DIRS.has(e.name)) walk(p, depth + 1);
        continue;
      }
      if (!/\.(html?|css)$/i.test(e.name)) continue;
      const before = readFileSync(p, 'utf8');
      const out = relativizeLinks(before, { html: /\.html?$/i.test(e.name), depth, domain });
      if (out.text !== before) {
        writeFileSync(p, out.text);
        files++;
        refs += out.refs;
      }
    }
  };
  walk(publicDir, 0);
  return { files, refs };
}
