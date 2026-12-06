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
