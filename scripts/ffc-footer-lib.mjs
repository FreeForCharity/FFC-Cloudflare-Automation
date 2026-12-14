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

import { MANAGE_LINK_TEXT, manageThisSiteUrl } from './manage-this-site-lib.mjs';

export const FFC_FOOTER_MARKER = 'ffc-standard-footer';

const POLICY_LABELS = {
  'privacy-policy': 'Privacy Policy',
  'cookie-policy': 'Cookie Policy',
  'terms-of-service': 'Terms of Service',
  'donation-policy': 'Donation Policy',
  'vulnerability-disclosure-policy': 'Vulnerability Disclosure',
  'security-acknowledgements': 'Security Acknowledgements',
};

/**
 * The strip's markup for the given policy routes (route slugs, in order).
 * With `repo` (the FFC-EX repository name) the nav also carries the
 * "Manage this site" link to that repository's README section.
 */
export function ffcFooterHtml(policies, repo) {
  const links =
    policies
      .filter((p) => POLICY_LABELS[p])
      .map(
        (p) =>
          `<a href="/${p}/" style="color:inherit;text-decoration:underline;margin:0 .5em">${POLICY_LABELS[p]}</a>`,
      )
      .join('') +
    (repo
      ? `<a href="${manageThisSiteUrl(repo)}" rel="noopener" style="color:inherit;text-decoration:underline;margin:0 .5em">${MANAGE_LINK_TEXT}</a>`
      : '');
  const year = new Date().getUTCFullYear();
  return (
    // No colours or fonts of our own: BRAND_SCRIPT copies the site's footer
    // (Clarke 2026-12-06: template colours were "totally off brand").
    `<footer id="${FFC_FOOTER_MARKER}" style="clear:both;font-size:14px;line-height:1.6;` +
    'text-align:center;padding:14px 12px;position:relative;z-index:1">' +
    (links ? `<nav aria-label="Policies" style="margin-bottom:6px">${links}</nav>` : '') +
    `<p style="margin:0">&copy; ${year} | Supported by ` +
    '<a href="https://freeforcharity.org" style="color:inherit;text-decoration:underline">' +
    'Free For Charity</a> | ' +
    '<a href="#" id="ffc-cookie-settings" style="color:inherit;text-decoration:underline">' +
    'Cookie settings</a></p></footer>' +
    cookieNotice(policies) +
    BRAND_SCRIPT
  );
}

// Necessary-only until the visitor accepts. The copy loads no analytics today
// (702 strips the old host's), but FFC adds GA to these sites (Clarke
// 2026-12-06), so Accept grants analytics in the template's cookie-consent
// shape, which its GA/GTM component reads.
function cookieNotice(policies) {
  // Link only a page the copy actually has (702 copies had a dead /cookie-policy/).
  const page = ['cookie-policy', 'privacy-policy'].find((p) => policies.includes(p));
  const link = page
    ? ` See our <a href="/${page}/" style="color:inherit;text-decoration:underline">${POLICY_LABELS[page]}</a>.`
    : '';
  return COOKIE_NOTICE.replace('__FFC_POLICY_LINK__', link);
}

const COOKIE_NOTICE =
  '<div id="ffc-cookie-notice" role="dialog" aria-label="Cookie notice" hidden ' +
  'style="position:fixed;left:12px;right:12px;bottom:12px;z-index:2147483000;' +
  'max-width:640px;margin:0 auto;background:#fff;color:#222;border:1px solid rgba(0,0,0,.2);' +
  'border-radius:8px;box-shadow:0 4px 18px rgba(0,0,0,.2);padding:14px 16px;' +
  'font-size:14px;line-height:1.5">' +
  '<p style="margin:0 0 10px">This site uses cookies it needs to work and, with your consent, ' +
  'cookies that help us understand how visitors use it.__FFC_POLICY_LINK__</p>' +
  // !important inline: a theme rule like `button{color:#fff!important}` (CMP
  // Coming Soon, lifelessonslearned.us.org 2026-12-14) otherwise wins and the
  // Accept button turns white on white.
  '<button type="button" data-ffc-consent="accept" style="margin-right:8px!important;padding:6px 14px!important;' +
  'border:0!important;border-radius:4px!important;background:#333!important;color:#fff!important;' +
  'cursor:pointer;font:inherit;opacity:1!important;visibility:visible!important">Accept</button>' +
  '<button type="button" data-ffc-consent="decline" style="padding:6px 14px!important;' +
  'border:1px solid #222!important;border-radius:4px!important;background:#fff!important;color:#222!important;' +
  'cursor:pointer;font:inherit;opacity:1!important;visibility:visible!important">Decline</button></div>' +
  '<script>(function(){var n=document.getElementById("ffc-cookie-notice");if(!n)return;' +
  'var has=/(?:^|;\\s*)cookie-consent=/.test(document.cookie);if(!has)n.hidden=false;' +
  'function set(a){var p={necessary:true,functional:a,analytics:a,marketing:false};' +
  'document.cookie="cookie-consent="+encodeURIComponent(JSON.stringify(p))+' +
  '"; path=/; max-age=31536000; SameSite=Lax"+(location.protocol==="https:"?"; Secure":"");' +
  'n.hidden=true;}' +
  'n.addEventListener("click",function(e){var v=e.target&&e.target.getAttribute("data-ffc-consent");' +
  'if(v)set(v==="accept");});' +
  'var s=document.getElementById("ffc-cookie-settings");if(s)s.addEventListener("click",' +
  'function(e){e.preventDefault();n.hidden=false;});})();</script>';

// Take the site's own look at load time: the strip copies the background,
// text colour and font of the site's footer (or body), and the cookie notice
// takes the body font and uses the site's link colour for its Accept button.
// A static copy has no build step that could read the theme's CSS for us.
export const BRAND_SCRIPT =
  '<script id="ffc-brand-match">(function(){var f=document.getElementById("ffc-standard-footer");' +
  'if(!f||!window.getComputedStyle)return;var g=getComputedStyle;' +
  'function bg(el){while(el){var c=g(el).backgroundColor;' +
  'if(c&&c!=="transparent"&&!/rgba\\([^)]*,\\s*0\\)/.test(c))return c;el=el.parentElement;}return "";}' +
  'var src=document.querySelector("#colophon,#main-footer,.site-footer,#footer,footer:not(#ffc-standard-footer)")||document.body;' +
  // A block-theme footer (nochaos) or Astra's #colophon (facinggiants) is
  // transparent itself and paints black on a wide child; walking up from it
  // reaches the white <body>. Look down first, at children as wide as it.
  'function down(el){var w=el.getBoundingClientRect().width,k=el.querySelectorAll("*");' +
  'for(var i=0;i<k.length&&i<60;i++){var c=g(k[i]).backgroundColor;' +
  'if(c&&c!=="transparent"&&!/rgba\\([^)]*,\\s*0\\)/.test(c)&&k[i].getBoundingClientRect().width>=w*0.9)' +
  'return {c:c,el:k[i]};}return null;}' +
  'var s=g(src),own=g(src).backgroundColor,d=(src!==document.body&&(!own||own==="transparent"||/rgba\\([^)]*,\\s*0\\)/.test(own)))?down(src):null;' +
  'if(d)s=g(d.el);f.style.background=d?d.c:bg(src);f.style.color=s.color;f.style.fontFamily=s.fontFamily;' +
  'var n=document.getElementById("ffc-cookie-notice");if(n){var b=g(document.body);' +
  'n.style.fontFamily=b.fontFamily;var a=document.querySelector("main a,#content a,.entry-content a,a");' +
  // The site's link colour only when white text stays readable on it.
  'var acc=n.querySelector("[data-ffc-consent=accept]");if(a&&acc){var c=g(a).color,' +
  'm=/rgba?\\((\\d+),\\s*(\\d+),\\s*(\\d+)/.exec(c);' +
  'if(m&&(0.2126*m[1]+0.7152*m[2]+0.0722*m[3])<140)acc.style.setProperty("background",c,"important");}}})();</script>';

/**
 * Append the strip just before `</body>` (or at the end when there is none).
 * `repo` is passed to ffcFooterHtml for the "Manage this site" link.
 * Returns the page unchanged when it already has the marker, or when it is a
 * meta-refresh stub with no body content worth a footer.
 */
export function injectFfcFooter(html, policies, repo) {
  const s = String(html);
  if (s.includes(`id="${FFC_FOOTER_MARKER}"`)) return s;
  // httrack redirect stubs bounce the visitor away; a footer there is noise.
  if (/<meta[^>]+http-equiv=["']?refresh/i.test(s)) return s;
  const strip = ffcFooterHtml(policies, repo);
  // The LAST </body>: an inline script may hold the string earlier.
  const i = s.toLowerCase().lastIndexOf('</body>');
  return i === -1 ? s + strip : s.slice(0, i) + strip + s.slice(i);
}
