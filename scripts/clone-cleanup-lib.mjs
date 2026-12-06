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

/**
 * Walk public/ once: drop artifact pages, decode obfuscated emails in the rest.
 * Returns { removed: [{ path, reason }], emailsDecoded, pagesWithEmails }.
 */
export function applyCloneCleanup(publicDir) {
  const removed = [];
  let emailsDecoded = 0;
  let pagesWithEmails = 0;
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
      const { html: fixed, decoded } = decodeCloneEmails(html);
      if (decoded) {
        writeFileSync(p, fixed);
        emailsDecoded += decoded;
        pagesWithEmails++;
      }
    }
  };
  walk(publicDir);
  return { removed, emailsDecoded, pagesWithEmails };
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
