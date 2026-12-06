/**
 * FFC standard additions for a faithful static clone (workflow 702).
 *
 * A cloned WordPress page is served as-is from public/, so the Next layout's
 * footer and cookie consent never render on it. Clarke's bar for a copy
 * (2026-12-05): keep the design and content, and ADD the footer, policies and
 * cookies. This appends a small, self-contained strip to each cloned page:
 * the "Supported by Free For Charity" attribution (never "a project of"), links
 * to the policy pages the Next app still builds, and a cookie notice that
 * writes the same `cookie-consent` cookie the template's banner writes, so the
 * two agree when a visitor moves between a cloned page and a policy page.
 *
 * Everything is scoped (an id prefix, inline styles, no global CSS) so the
 * clone's own styling is untouched. Idempotent: a page that already carries
 * the marker is returned unchanged.
 */

export const FFC_FOOTER_MARKER = 'ffc-standard-footer';

const POLICY_LABELS = {
  'privacy-policy': 'Privacy Policy',
  'cookie-policy': 'Cookie Policy',
  'terms-of-service': 'Terms of Service',
  'donation-policy': 'Donation Policy',
  'vulnerability-disclosure-policy': 'Vulnerability Disclosure',
  'security-acknowledgements': 'Security Acknowledgements',
};

/** The strip's markup for the given policy routes (route slugs, in order). */
export function ffcFooterHtml(policies) {
  const links = policies
    .filter((p) => POLICY_LABELS[p])
    .map(
      (p) =>
        `<a href="/${p}/" style="color:inherit;text-decoration:underline;margin:0 .5em">${POLICY_LABELS[p]}</a>`,
    )
    .join('');
  const year = new Date().getUTCFullYear();
  return (
    `<footer id="${FFC_FOOTER_MARKER}" style="clear:both;background:#111;color:#ddd;` +
    'font:14px/1.6 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;text-align:center;' +
    'padding:14px 12px;position:relative;z-index:1">' +
    (links ? `<nav aria-label="Policies" style="margin-bottom:6px">${links}</nav>` : '') +
    `<p style="margin:0">&copy; ${year} | Supported by ` +
    '<a href="https://freeforcharity.org" style="color:#2EA3F2;text-decoration:underline">' +
    'Free For Charity</a> | ' +
    '<a href="#" id="ffc-cookie-settings" style="color:inherit;text-decoration:underline">' +
    'Cookie settings</a></p></footer>' +
    COOKIE_NOTICE
  );
}

// Necessary-only by default; the copy carries no analytics (702 strips the old
// host's). Same cookie name and JSON shape as the template's banner.
const COOKIE_NOTICE =
  '<div id="ffc-cookie-notice" role="dialog" aria-label="Cookie notice" hidden ' +
  'style="position:fixed;left:12px;right:12px;bottom:12px;z-index:2147483000;' +
  'max-width:640px;margin:0 auto;background:#fff;color:#111;border:1px solid #ccc;' +
  'border-radius:8px;box-shadow:0 4px 18px rgba(0,0,0,.2);padding:14px 16px;' +
  'font:14px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif">' +
  '<p style="margin:0 0 10px">This site uses only the cookies it needs to work. See our ' +
  '<a href="/cookie-policy/" style="color:#0a58ca">Cookie Policy</a>.</p>' +
  '<button type="button" data-ffc-consent="accept" style="margin-right:8px;padding:6px 14px;' +
  'border:0;border-radius:4px;background:#2EA3F2;color:#fff;cursor:pointer">Accept</button>' +
  '<button type="button" data-ffc-consent="decline" style="padding:6px 14px;border:1px solid #888;' +
  'border-radius:4px;background:#fff;color:#111;cursor:pointer">Decline</button></div>' +
  '<script>(function(){var n=document.getElementById("ffc-cookie-notice");if(!n)return;' +
  'var has=/(?:^|;\\s*)cookie-consent=/.test(document.cookie);if(!has)n.hidden=false;' +
  'function set(a){var p={necessary:true,functional:a,analytics:false,marketing:false};' +
  'document.cookie="cookie-consent="+encodeURIComponent(JSON.stringify(p))+' +
  '"; path=/; max-age=31536000; SameSite=Lax"+(location.protocol==="https:"?"; Secure":"");' +
  'n.hidden=true;}' +
  'n.addEventListener("click",function(e){var v=e.target&&e.target.getAttribute("data-ffc-consent");' +
  'if(v)set(v==="accept");});' +
  'var s=document.getElementById("ffc-cookie-settings");if(s)s.addEventListener("click",' +
  'function(e){e.preventDefault();n.hidden=false;});})();</script>';

/**
 * Append the strip just before `</body>` (or at the end when there is none).
 * Returns the page unchanged when it already has the marker, or when it is a
 * meta-refresh stub with no body content worth a footer.
 */
export function injectFfcFooter(html, policies) {
  const s = String(html);
  if (s.includes(`id="${FFC_FOOTER_MARKER}"`)) return s;
  // httrack redirect stubs bounce the visitor away; a footer there is noise.
  if (/<meta[^>]+http-equiv=["']?refresh/i.test(s)) return s;
  const strip = ffcFooterHtml(policies);
  // The LAST </body>: an inline script may hold the string earlier.
  const i = s.toLowerCase().lastIndexOf('</body>');
  return i === -1 ? s + strip : s.slice(0, i) + strip + s.slice(i);
}
