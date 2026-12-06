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
  if (s.includes('HTTP 404')) return true;
  const path = s.split(' ')[0];
  if (path.startsWith('/cdn-cgi/')) return true;
  // WordPress's dynamic endpoints are never files to mirror. Whether the copy
  // still CALLS them is verify-no-legacy's verdict, not this script's.
  if (/^\/(wp-admin\/admin-ajax\.php|wp-json\/|xmlrpc\.php|wp-cron\.php)/.test(path)) return true;
  const first = path.split('/')[1] || '';
  const own = String(domain)
    .toLowerCase()
    .replace(/^www\./, '');
  const host = first.toLowerCase().replace(/^www\./, '');
  if (/^[a-z0-9-]+(\.[a-z0-9-]+)+$/.test(host) && /\.[a-z]{2,}$/.test(host) && host !== own) {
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
