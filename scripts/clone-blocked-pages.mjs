/**
 * Find captured pages that are a host's lockout, challenge or error screen
 * instead of the site's own content.
 *
 * Workflow 702's earlier challenge check looked only at the home page. A
 * security plugin can let the home page through and then lock the crawler out
 * part-way through the crawl. Every page after that point is saved as the
 * lockout screen, and the copy still passes every gate, because a lockout page
 * is self-contained and contains no legacy URLs.
 *
 * Seen on the 2026-12-06 HostPapa copies:
 * - instituteofforgiveness.org: 94 of about 105 pages were WPMU Defender's
 *   "You have been blocked from accessing this website".
 * - browncanyonranch.org: 7 of the same screen saved as `indexXXXX.html` stubs
 *   (httrack's names for query-string URLs).
 * - armstrongacesbaseball.org: 3 pages were WordPress's "There has been a
 *   critical error on this website".
 *
 * The phrases are matched against the visible text only, with scripts and
 * styles removed. Plugin JSON often holds look-alike strings, for example a
 * form plugin's "Something went wrong when verifying the payment", which a
 * raw-HTML match would wrongly flag.
 */
import { readFileSync } from 'node:fs';

// Challenge and error screens have a fixed, whole title. Anchoring matters: these
// checks run on every page, and a content page titled "Just a Moment of Silence |
// Post 64" must not fail the clone.
const TITLE_RES = [
  // Host and CDN bot challenges (Imunify360, Cloudflare, Sucuri, generic DDoS
  // interstitials), optionally followed by "| Cloudflare" or similar.
  /^\s*(?:one moment,? please|just a moment|checking your browser(?: before accessing)?[^|]*|attention required!?|verifying you are human|ddos protection by [^|]+)\s*(?:\.\.\.|…|&hellip;|&#8230;)?\s*(?:\|\s*(?:cloudflare|sucuri[^|]*))?\s*$/i,
  // WordPress's fatal-error screen.
  /^\s*wordpress\s*(?:&rsaquo;|›|&#8250;)\s*error\s*$/i,
];

// Lockout and error screens are tiny. A blog post that quotes the WordPress
// error text is not one, so body phrases count only on a short page.
const MAX_SCREEN_TEXT = 2500;

const BODY_RES = [
  [/you have been blocked from accessing this website/i, 'WPMU Defender lockout'],
  [/there has been a critical error on (?:this|your) website/i, 'WordPress critical error'],
  [/please wait while your request is being verified/i, 'host verification screen'],
  [/access denied[\s\S]{0,40}unlock me/i, 'WPMU Defender lockout'],
  [/sorry, you have been blocked/i, 'Cloudflare block page'],
  [/the requested url was rejected/i, 'WAF rejection page'],
];

/** Visible text of an HTML document: tags, scripts, styles and comments removed. */
export function visibleText(html) {
  return String(html)
    .replace(/<!--[\s\S]*?-->/g, ' ')
    .replace(/<(script|style|noscript|template)\b[\s\S]*?<\/\1\s*>/gi, ' ')
    .replace(/<[^>]+>/g, ' ')
    .replace(/&nbsp;|&#160;/gi, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

/**
 * The reason a captured page is a lockout, challenge or error screen, or null
 * when it looks like the site's own content.
 */
export function blockedPageReason(html) {
  const s = String(html);
  // The document title lives in <head>; an inline <svg><title> in the body is not it.
  const head = (s.match(/<head\b[\s\S]*?<\/head>/i) || [s.split(/<body\b/i)[0]])[0];
  const title = ((head.match(/<title[^>]*>([\s\S]*?)<\/title>/i) || [])[1] || '').replace(
    /\s+/g,
    ' ',
  );
  if (TITLE_RES[0].test(title)) return 'bot challenge';
  if (TITLE_RES[1].test(title)) return 'WordPress critical error';
  const text = visibleText(s);
  if (text.length > MAX_SCREEN_TEXT) return null;
  for (const [re, why] of BODY_RES) if (re.test(text)) return why;
  return null;
}

/**
 * A file httrack saved from a URL a script builds at run time, such as
 * `give/p,window.location.html` (GiveWP). The page behind it is whatever the
 * server says to a nonsense path, often a critical-error screen, and no real
 * page links to it (lighthouseycs.org, run 47639686741).
 */
export function isScriptUrlArtifact(file) {
  const name = String(file).split(/[\\/]/).pop() || '';
  // A comma or plus joined to window./document. and a property, never just the extension.
  return /[,+]\s*(?:window|document)\.(?!html?$)[A-Za-z_]/i.test(name);
}

/**
 * Check every captured HTML file. Returns `[{ file, reason }]` for each page
 * that is not real content. `read` is injectable for tests.
 */
export function findBlockedPages(files, read = (f) => readFileSync(f, 'utf8')) {
  const hits = [];
  for (const file of files) {
    if (isScriptUrlArtifact(file)) continue;
    let html;
    try {
      html = read(file);
    } catch {
      continue;
    }
    const reason = blockedPageReason(html);
    if (reason) hits.push({ file, reason });
  }
  return hits;
}

if (
  process.argv[1] &&
  process.argv[1].endsWith('clone-blocked-pages.mjs') &&
  process.argv.includes('--self-test')
) {
  const defender =
    '<html><head><title>\n\t\tInstitute of Forgiveness\t</title></head><body><h1>Access Denied</h1>' +
    '<p>You have been blocked from accessing this website.</p><button>Unlock Me</button></body></html>';
  const critical =
    '<html><head><title>WordPress &rsaquo; Error</title></head><body><p>There has been a critical error on this website.</p></body></html>';
  const real =
    '<html><head><title>Home | Coastal Run</title><script>var x={"error":"Something went wrong when verifying the payment",' +
    '"msg":"You have been blocked from accessing this website"};</script></head><body><h1>Welcome</h1></body></html>';
  const cases = [
    [
      'Defender lockout with the site title is caught',
      blockedPageReason(defender) === 'WPMU Defender lockout',
    ],
    [
      'WordPress critical error is caught',
      blockedPageReason(critical) === 'WordPress critical error',
    ],
    [
      'Cloudflare challenge title is caught',
      blockedPageReason('<title>Just a moment...</title>') === 'bot challenge',
    ],
    [
      'Imunify challenge title is caught',
      blockedPageReason('<title>One moment, please...</title>') === 'bot challenge',
    ],
    ['look-alike phrases inside scripts do not flag a real page', blockedPageReason(real) === null],
    [
      'a file httrack named from a script-built URL is not judged',
      isScriptUrlArtifact('/m/x.org/give/p,window.location.html') &&
        isScriptUrlArtifact('a+document.title.html') &&
        !isScriptUrlArtifact('a,window.html') &&
        !isScriptUrlArtifact('document.location.html') &&
        !isScriptUrlArtifact('/m/x.org/give/index.html') &&
        findBlockedPages(['give/p,window.location.html'], () => critical).length === 0 &&
        findBlockedPages(['give/index.html'], () => critical).length === 1,
    ],
    [
      'content pages whose titles start like a challenge are not flagged',
      [
        'Just a Moment of Silence | Post 64',
        'Attention Required: Volunteers Needed | Food Bank',
        'DDoS Protection for Nonprofits | Blog',
      ]
        .map((t) => blockedPageReason(`<head><title>${t}</title></head><body><p>Hello</p></body>`))
        .every((r) => r === null),
    ],
    [
      'Cloudflare "Attention Required! | Cloudflare" is caught',
      blockedPageReason('<head><title>Attention Required! | Cloudflare</title></head>') ===
        'bot challenge',
    ],
    [
      'an inline svg title in the body is not the page title',
      blockedPageReason(
        '<head></head><body><svg><title>Just a moment</title></svg><p>Hi</p></body>',
      ) === null,
    ],
    [
      'a long article quoting the WordPress error text is not flagged',
      blockedPageReason(
        '<head><title>Fixing WP | Blog</title></head><body><p>If you see "There has been a critical error on this website", check plugins.</p>' +
          '<p>' +
          'Lorem ipsum dolor sit amet. '.repeat(120) +
          '</p></body>',
      ) === null,
    ],
    [
      'findBlockedPages names every blocked file, including indexXXXX.html stubs',
      JSON.stringify(
        findBlockedPages(['index.html', 'index3350.html', 'shop/index.html'], (f) =>
          f === 'index.html' ? real : f === 'index3350.html' ? defender : critical,
        ).map((h) => h.file),
      ) === '["index3350.html","shop/index.html"]',
    ],
  ];
  let failed = 0;
  for (const [name, ok] of cases) {
    console.log(`${ok ? 'PASS' : 'FAIL'} ${name}`);
    if (!ok) failed++;
  }
  console.log(`${cases.length - failed}/${cases.length} passed`);
  process.exit(failed ? 2 : 0);
}
