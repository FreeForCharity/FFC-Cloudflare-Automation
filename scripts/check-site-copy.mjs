#!/usr/bin/env node
/**
 * check-site-copy.mjs: look at a published FFC-EX copy the way a visitor's
 * browser would ask for it, and report the faults earlier site moves shipped.
 *
 * Why it exists: 121's READY proves DNS, the certificate path and that the Pages
 * address answers. It says nothing about the copy (issue 1892). The same faults
 * were then found by hand on site after site: a default URL that redirects to
 * WordPress, policy links that 404, fonts that load only at a domain root, a
 * template "not found" page, missing footer links, forms with no server.
 *
 * What it can NOT do: say the copy looks like the live site, that a video plays
 * or that a link lands on the right page. Its best result is "nothing a script
 * can find". The side-by-side in .claude/skills/ffc-cutover/SKILL.md decides.
 *
 * Read-only: GET requests to the copy, a few raw files of the public repo, and
 * (with --live) the live site, one page at a time.
 *
 *   node scripts/check-site-copy.mjs --domain=example.org
 *   node scripts/check-site-copy.mjs --domain=a.org,b.org --no-live
 *   node scripts/check-site-copy.mjs --domain=example.org --origin=https://…/ --repo=FFC-EX-example.org
 *   node scripts/check-site-copy.mjs --self-test
 *
 * The output is public (Actions log and summary), so it never prints an email
 * address or a phone number, only how many differ and which mail domain.
 *
 * Exit codes: 0 no blocker found, 1 a blocker, or a copy that could not be fully
 * checked, 2 usage.
 */

import { appendFileSync } from 'node:fs';
import { request } from 'node:http';
import { pathToFileURL } from 'node:url';

import { parseDomains } from './preflight-cutover.mjs';

const ORG = 'FreeForCharity';
const PAGES_HOST = 'freeforcharity.github.io';
const FFC_LINK = /^https?:\/\/(www\.)?freeforcharity\.org\/?(\?|#|$)/i;
const FFC_GTM = 'GTM-TQ5H8HPR';
// Clarke, 2026-12-22 1:24 PM: "Manage this site is better use that".
const EDIT_LABEL = 'Manage this site';
const LOCKOUT =
  /you have been (temporarily )?(locked out|blocked)|one moment, please|just a moment\.\.\.|checking your browser|access (from your area|to this site) has been/i;
/** A screen, not a page that happens to use the words: those screens are short. */
const isLockout = (html) => {
  const text = textOf(withoutScripts(html));
  return text.length < 1500 && LOCKOUT.test(text);
};
const NOT_FOUND_TITLE =
  /^((error )?404( error)?([:\s–-]*(page )?not found)?|(page|nothing) (not )?found|not found)\s*([|–-].*)?$/i;
/** Security plugins plant a random link; following it locks the visitor out. */
const TRAP = /^\/[0-9a-f]{12,}\/?$/i;
const WP_FORM =
  /admin-ajax\.php|wp-comments-post\.php|wp-login\.php|forminator|wpforms|wpcf7|mc4wp|gform_|give-form|et_pb_contact_form|ninja-forms|fluentform|elementor-form/i;
const PLACEHOLDER_SRC =
  /^data:image\/(gif;base64,R0lGOD|svg\+xml|png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAAB)/i;

// --------------------------------------------------------------------------
// Pure helpers.
// --------------------------------------------------------------------------

const decode = (s) =>
  String(s ?? '')
    .replace(/&#x([0-9a-f]{1,6});/gi, (m, h) => codePoint(parseInt(h, 16), m))
    .replace(/&#(\d{1,7});/g, (m, d) => codePoint(Number(d), m))
    .replace(/&quot;/gi, '"')
    .replace(/&apos;|&rsquo;/gi, "'")
    .replace(/&nbsp;/gi, ' ')
    .replace(/&amp;/gi, '&');

function codePoint(n, fallback) {
  try {
    return String.fromCodePoint(n);
  } catch {
    return fallback;
  }
}

/** An open tag whose quoted values may hold `>`. */
const OPEN = (names) => new RegExp(`<(${names})\\b(?:[^>"']|"[^"]*"|'[^']*')*>`, 'gi');

/** Public logs: no address or phone number may survive, however the page spelled it. */
export function redact(text) {
  // Any run of 7 to 15 digits with at most two characters of punctuation between
  // them, unless it reads as a date path (2018/03/19) or a file hash.
  const gap = '(?:[-._ ()/+]|%20|%28|%29|%2B|%E2%80%9[0-4]){0,3}';
  const phone = new RegExp(
    `(?:(?:tel|call|phone|sms|fax)(?:%3A|:)?|(?<![0-9a-z]))[+(]?\\d(?:${gap}\\d){6,14}(?![0-9a-z])`,
    'gi',
  );
  const dated = /^(19|20)\d\d[-/_](0[1-9]|1[0-2])([-/_]\d{1,2})?[-/_]?\d{0,4}$/;
  return String(text)
    .replace(/\/?[^\s,;:/(|]+(?:@|%(?:25)*40)[^\s,;)|]+/gi, '[address]')
    .replace(phone, (m) => (dated.test(m) ? m : '[number]'));
}

const textOf = (html) =>
  decode(String(html).replace(/<[^>]+>/g, ' '))
    .replace(/\s+/g, ' ')
    .trim();

/** Drop what a browser never renders, so commented-out markup is not counted. */
export function visibleMarkup(html) {
  return String(html || '')
    .replace(/<script\b[\s\S]*?<\/script>|<!--[\s\S]*?-->/gi, (m) => (m[1] === '!' ? '' : m))
    .replace(/<noscript\b[\s\S]*?<\/noscript>/gi, '');
}

const withoutScripts = (html) =>
  html
    .replace(/<script\b[\s\S]*?<\/script>/gi, '')
    .replace(/<style\b[\s\S]*?<\/style>/gi, '')
    .replace(/<template\b[\s\S]*?<\/template>/gi, '');

export function attr(tag, name) {
  // In order and quote-aware, so `alt="x src=foo"` can not stand in for the real src.
  const re = /\s([^\s=>"'/]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g;
  const want = name.toLowerCase();
  for (const m of String(tag).matchAll(re))
    if (m[1].toLowerCase() === want) return decode(m[2] ?? m[3] ?? m[4] ?? '');
  return null;
}

export function anchors(html) {
  const clean = withoutScripts(html);
  const open = [...clean.matchAll(OPEN('a'))];
  const out = [];
  open.forEach((m, i) => {
    const href = attr(m[0], 'href');
    if (href === null) return;
    const from = m.index + m[0].length;
    const close = clean.slice(from).search(/<\/a\s*>/i);
    const next = open[i + 1]?.index ?? clean.length;
    const to = close === -1 ? next : Math.min(from + close, next);
    const inner = clean.slice(from, to);
    const picture = [...inner.matchAll(OPEN('img'))].map(([t]) => attr(t, 'alt') || '').join(' ');
    const text = textOf(inner) || attr(m[0], 'aria-label') || picture.trim();
    out.push({ href: href.trim(), text: text || attr(m[0], 'title') || '' });
  });
  return out;
}

/** The URL a page's relative addresses resolve against (a <base> wins). */
export function baseOf(html, pageUrl) {
  const tag = /<base\b[^>]*>/i.exec(html)?.[0];
  const href = tag && attr(tag, 'href');
  try {
    return href ? new URL(href, pageUrl).href : pageUrl;
  } catch {
    return pageUrl;
  }
}

function resolve(ref, base) {
  try {
    const u = new URL(ref, base);
    return /^https?:$/.test(u.protocol) ? u : null;
  } catch {
    return null;
  }
}

/** Files a page asks for: pictures, scripts, styles, media, and style="url()". */
export function assetRefs(html) {
  const refs = [];
  const body = html
    .replace(/(<script\b(?:[^>"']|"[^"]*"|'[^']*')*>)[\s\S]*?<\/script>/gi, '$1')
    .replace(/<style\b([^>]*)>([\s\S]*?)<\/style>/gi, (_, a, css) => {
      refs.push(...cssRefs(css));
      return `<style${a}></style>`;
    });
  for (const [tag, name] of body.matchAll(OPEN('img|script|source|video|audio|link|input'))) {
    if (/^link$/i.test(name)) {
      if (!/\b(stylesheet|icon|manifest|preload|apple-touch-icon)\b/i.test(attr(tag, 'rel') || ''))
        continue;
      refs.push(attr(tag, 'href'));
    } else {
      refs.push(attr(tag, 'src'), attr(tag, 'poster'));
    }
    for (const m of (attr(tag, 'srcset') || '').matchAll(
      /([^\s,]\S*[^\s,]|[^\s,])(?:\s+[\d.]+[wxh])?\s*(?:,|$)/g,
    ))
      refs.push(m[1]);
  }
  for (const m of body.matchAll(/\sstyle\s*=\s*(?:"([^"]*)"|'([^']*)')/gi))
    refs.push(...cssRefs(decode(m[1] ?? m[2])));
  return refs.filter((r) => r && !/^(data:|blob:|about:|#|%23|javascript:)/i.test(r));
}

export function cssRefs(css) {
  // A browser that finds the .woff2 or .woff never asks for the older formats.
  const text = String(css)
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/@font-face\s*\{[^}]*\}/gi, (rule) =>
      /\.woff2?\b/i.test(rule) || /data:[^)]*font/i.test(rule)
        ? rule.replace(/url\([^)]*\.(eot|ttf|otf|svg)[^)]*\)/gi, '')
        : rule,
    );
  return [
    ...text.matchAll(/url\(\s*(?:"([^"]*)"|'([^']*)'|([^)\s]*))\s*\)/gi),
    ...text.matchAll(/@import\s+(?:"([^"]*)"|'([^']*)')/gi),
  ]
    .map((m) => m[1] ?? m[2] ?? m[3])
    .filter((r) => r && !/^(data:|blob:|about:|#|%23)/i.test(r));
}

/** Shop and account pages are built by the old server for each visitor. */
const PLUGIN_PAGE = /\/(cart|checkout|my-account|login|register|account)\/?$/i;

/** Pages and files shown inside a page. */
export const frameRefs = (html) =>
  [...withoutScripts(html).matchAll(OPEN('iframe|embed|object'))]
    .map(([t]) => attr(t, 'src') || attr(t, 'data'))
    .filter((r) => r && !/^(data:|blob:|about:|#|javascript:)/i.test(r));

/** Where a page that only forwards sends its visitor. */
export function forwardsTo(html) {
  for (const [t] of html.matchAll(OPEN('meta')))
    if (/^refresh$/i.test(attr(t, 'http-equiv') || ''))
      return /url\s*=\s*['"]?([^'"]+)/i.exec(attr(t, 'content') || '')?.[1]?.trim() || '';
  return null;
}

/** Pictures whose real file waits in a data- attribute for a script that may be gone. */
export function lazyPlaceholders(html) {
  let n = 0;
  for (const [tag] of withoutScripts(html).matchAll(OPEN('img|iframe'))) {
    const src = attr(tag, 'src');
    const real = attr(tag, 'data-src') || attr(tag, 'data-lazy-src') || attr(tag, 'data-original');
    if (real && (!src || src === 'about:blank' || PLACEHOLDER_SRC.test(src))) n += 1;
  }
  for (const [tag] of withoutScripts(html).matchAll(/<[a-z][^>]*\sdata-bg(?:-image)?=[^>]*>/gi))
    if (!/background(-image)?\s*:[^;"']*url\(/i.test(attr(tag, 'style') || '')) n += 1;
  return n;
}

/** Forms that still need the old server. A mailto: or payment form is fine. */
export function deadForms(html, liveHost) {
  const out = [];
  for (const m of withoutScripts(html).matchAll(/<form\b([^>]*)>([\s\S]*?)<\/form>/gi)) {
    const open = `<form${m[1]}>`;
    const action = (attr(open, 'action') || '').trim();
    if (/^mailto:/i.test(action)) continue;
    let host = '';
    try {
      host = new URL(action).hostname.replace(/^www\./, '');
    } catch {
      host = '';
    }
    if (host && host !== liveHost) continue;
    const post = /^post$/i.test(attr(open, 'method') || '');
    // Only the address proves it: a script may already have replaced the rest.
    if (WP_FORM.test(action)) out.push({ sure: true, what: 'posts to WordPress' });
    else if (WP_FORM.test(open + m[2])) out.push({ sure: false, what: 'a WordPress plugin form' });
    else if (post) out.push({ sure: false, what: 'posts to this same page' });
  }
  return out;
}

/** Footer standard: both links, on this page. */
export function footerLinks(html, repo) {
  const all = anchors(html);
  const ffc = all.some((a) => FFC_LINK.test(a.href) && /free\s*for\s*charity/i.test(a.text));
  const toRepo = (a) =>
    a.href.toLowerCase().startsWith(`https://github.com/${ORG}/${repo}`.toLowerCase());
  // By address first: a translated page translates the label.
  const edit = all.find(toRepo);
  const named = all.find((a) => /^(manage|how to edit) this site$/i.test(a.text));
  return {
    ffc,
    edit: Boolean(edit),
    otherLabel: Boolean(edit) && edit.text.toLowerCase() !== EDIT_LABEL.toLowerCase(),
    wrongTarget: !edit && Boolean(named),
  };
}

/** What a "not found" answer looks like next to the home page. */
export function notFoundFaults({ status, html, homeHtml, repo }) {
  const faults = [];
  if (status !== 404) faults.push(`answers ${status}, not 404`);
  const labels = (h) => [
    ...new Set(
      anchors(h)
        .map((a) => a.text.toLowerCase())
        .filter((t) => t.length > 2 && t.length < 40),
    ),
  ];
  const home = labels(homeHtml).slice(0, 12);
  const here = new Set(labels(html));
  const shared = home.filter((t) => here.has(t)).length;
  if (home.length >= 3 && shared < Math.min(3, Math.ceil(home.length / 3)))
    faults.push("does not carry the site's own menu");
  const foot = footerLinks(html, repo);
  if (!foot.ffc || !foot.edit) faults.push('lacks the footer links');
  return faults;
}

/** Repository settings that produced broken copies which passed CI. */
export function repoFaults({ deployYml = '', packageJson = '', nextConfig = '', cname = '' }) {
  const block = [];
  const look = [];
  const live = deployYml.replace(/^\s*#.*$/gm, '');
  if (/static_site_generator:\s*['"]?next/i.test(live))
    block.push(
      'deploy.yml has `static_site_generator: next`, which overrides next.config and drops trailingSlash',
    );
  if (nextConfig && !/trailingSlash\s*:\s*true/.test(nextConfig))
    look.push('next.config has no `trailingSlash: true`; policy links ending in / may 404');
  let scripts = {};
  try {
    scripts = JSON.parse(packageJson || '{}').scripts || {};
  } catch {
    look.push('package.json could not be read');
  }
  if (Object.values(scripts).some((s) => /\bserve\b[^&|]*\s(-s|--single)\b/.test(s)))
    look.push(
      'package.json serves the build with `serve -s`: every address answers with the home page, so end-to-end tests cannot see a broken inner page',
    );
  return { block, look, cname: (cname || '').trim().split(/\s/)[0].slice(0, 253) };
}

/** Where the default URL ended up, before anything else is read. */
export function classifyStart({ status, location, domain, onPages }) {
  if (status === 200) return { mode: 'default' };
  if ([301, 302, 307, 308].includes(status) && location) {
    let host = '';
    try {
      host = new URL(location).hostname.toLowerCase();
    } catch {
      host = '';
    }
    if ((host === domain || host === `www.${domain}`) && onPages) return { mode: 'live' };
    return {
      mode: 'blocked',
      why: `the default URL redirects to ${host || 'another address'}, which is not this site on GitHub Pages. Before a switch: clear the repo's Pages custom domain (delete a staging record first), or nobody can see the copy. After a switch: do NOT clear it; DNS or the certificate isn't finished`,
    };
  }
  return { mode: 'blocked', why: `the default URL answers ${status || 'nothing'}` };
}

/** Compare one live page with its copy by countable things only. */
export function pageDiff(live, copy) {
  const count = (h, re) => (withoutScripts(h).match(re) || []).length;
  const out = [];
  for (const [name, re] of [
    ['headings', /<h[1-3]\b/gi],
    ['pictures', /<img\b/gi],
    ['videos and embeds', /<(iframe|video)\b/gi],
    ['drop-downs', /<select\b/gi],
  ]) {
    const a = count(live, re);
    const b = count(copy, re);
    if (b < a) out.push(`${name} ${a} live, ${b} on the copy`);
  }
  const words = (h) => textOf(withoutScripts(h)).split(' ').length;
  const a = words(live);
  const b = words(copy);
  if (a > 40 && b < a * 0.85) out.push(`about ${Math.round((1 - b / a) * 100)}% fewer words`);
  return out;
}

const isFile = (p) => /\.[a-z0-9]{2,5}$/i.test(p) && !/\.html?$/i.test(p);

/** One spelling per page: `/a`, `/a/`, `/A/` and a stray % all compare equal or not at all. */
export function norm(p) {
  let d = p;
  try {
    d = decodeURIComponent(p);
  } catch {
    // a literal % in the address: compare it as written
  }
  return d.replace(/\/?$/, '/').toLowerCase();
}

/** Page paths, without files, feeds and WordPress machinery. */
export function pagePath(url, basePath) {
  const u = resolve(url, 'https://x.invalid/');
  if (!u) return null;
  let p = u.pathname;
  if (basePath && basePath !== '/') {
    if (`${p}/` === basePath) return '/';
    if (!p.startsWith(basePath)) return null;
    p = `/${p.slice(basePath.length)}`;
  }
  if (/\/(wp-content|wp-includes|wp-admin|wp-json|_next|feed|cdn-cgi)(\/|$)/i.test(p)) return null;
  if (/\/(xmlrpc|wp-login)\.php$/i.test(p)) return null;
  if (isFile(p)) return null;
  return p.replace(/index\.html?$/i, '');
}

const sample = (list, n = 6) =>
  list.slice(0, n).join(', ') + (list.length > n ? ` and ${list.length - n} more` : '');

// --------------------------------------------------------------------------
// The check.
// --------------------------------------------------------------------------

async function once(url, { redirect = 'follow', method = 'GET', timeout = 12000 } = {}) {
  try {
    const res = await fetch(url, {
      method,
      redirect,
      headers: { 'User-Agent': 'Mozilla/5.0 (compatible; ffc-site-copy-check)' },
      signal: AbortSignal.timeout(timeout),
    });
    const type = res.headers.get('content-type') || '';
    const readable = /text|json|xml|javascript/.test(type);
    const body = method === 'GET' && readable ? await res.text() : '';
    if (!readable) await res.body?.cancel();
    return { status: res.status, headers: res.headers, url: res.url || url, type, body };
  } catch {
    return { status: 0, headers: new Headers(), url, type: '', body: '' };
  }
}

const refusedStatus = (n) => n === 0 || n === 429 || n >= 500;

/** For the copy only: one slow answer from GitHub is not a missing file. */
async function get(url, options) {
  let res = await once(url, options);
  for (let i = 0; i < 2 && refusedStatus(res.status); i += 1) {
    await new Promise((r) => setTimeout(r, 700 * (i + 1)));
    res = await once(url, options);
  }
  return res;
}

async function pool(items, size, fn) {
  const queue = [...items];
  await Promise.all(
    Array.from({ length: Math.min(size, queue.length) }, async () => {
      while (queue.length) await fn(queue.shift());
    }),
  );
}

async function sitemapPaths(root, basePath, fetcher, domain = '', depth = 0) {
  const res = await fetcher(root);
  if (res.status !== 200 || !/<(urlset|sitemapindex)/i.test(res.body)) return [];
  const locs = [...res.body.matchAll(/<loc>\s*(?:<!\[CDATA\[)?\s*([^<\]\s]+)/gi)]
    .map((m) => resolve(decode(m[1]), root))
    .filter((u) => u);
  // A copy's sitemap names the final domain, which has no repo folder in it.
  const final = (u) => domain && sameSite(u, domain);
  const ours = (u) => final(u) || u.host === new URL(root).host;
  if (!/<sitemapindex/i.test(res.body))
    return locs.filter(ours).map((u) => pagePath(u.href, final(u) ? '/' : basePath));
  if (depth > 1) return [];
  const out = [];
  for (const u of locs.filter(ours).slice(0, 15)) {
    const child = final(u) ? new URL(`.${u.pathname}`, new URL('.', root)).href : u.href;
    out.push(...(await sitemapPaths(child, basePath, fetcher, domain, depth + 1)));
  }
  return out;
}

const sameSite = (u, domain) => u.hostname.replace(/^www\./, '') === domain;

/**
 * Does GitHub Pages already serve this name, from whatever repository or account
 * holds it? Asks GitHub's own address for the name, so DNS does not matter.
 * On 2026-12-22 a domain held by a forgotten repo in another account took a site
 * down: DNS moved, GitHub refused the new repo, and 121 had said READY.
 */
export function heldOnPages(domain, host = '185.199.108.153', port = 80) {
  return new Promise((done) => {
    const req = request(
      { host, port, path: '/', method: 'GET', headers: { Host: domain }, timeout: 10000 },
      (res) => {
        let body = '';
        res.setEncoding('utf8');
        // A cut or stalled answer never ends; without this the run would stop, and stop green.
        res.on('close', () => done(null));
        res.on('data', (d) => {
          if (body.length < 20000) body += d;
        });
        res.on('end', () => {
          if (res.statusCode < 400) done(true);
          // A held name whose repo has no home page answers 404 too, in other words.
          else if (res.statusCode === 404)
            done(!/There isn.{1,8}t a GitHub Pages site here/i.test(body));
          else done(null);
        });
      },
    );
    req.on('timeout', () => req.destroy());
    req.on('error', () => done(null));
    req.end();
  });
}

/** Does the domain accept mail at all? null when the lookup itself failed. */
async function acceptsMail(domain) {
  const res = await once(`https://dns.google/resolve?name=${encodeURIComponent(domain)}&type=MX`);
  try {
    const answer = JSON.parse(res.body);
    if (answer.Status !== 0 && answer.Status !== 3) return null;
    return (answer.Answer || []).some((a) => a.type === 15 && !/^0 \.$/.test(a.data));
  } catch {
    return null;
  }
}

export async function checkCopy({
  domain,
  repo = `FFC-EX-${domain}`,
  origin = `https://${PAGES_HOST}/${repo}/`,
  liveBase = `https://${domain}/`,
  live = true,
  readRepoFile,
  mailCheck,
  heldCheck,
  liveDelayMs = 1500,
  maxPages = 400,
  maxLivePages = 40,
  maxLiveRequests = 70,
  budgetMs = 6 * 60 * 1000,
}) {
  const until = Date.now() + budgetMs;
  const late = () => Date.now() > until;
  if (!origin.endsWith('/')) origin += '/';
  const block = [];
  const look = [];
  const notes = [];

  // What could not be read. One is enough to make the run red.
  let unread = 0;
  if (readRepoFile) {
    const [deployYml, packageJson, nextTs, nextJs, cname] = await Promise.all([
      readRepoFile('.github/workflows/deploy.yml'),
      readRepoFile('package.json'),
      readRepoFile('next.config.ts'),
      readRepoFile('next.config.js'),
      readRepoFile('public/CNAME'),
    ]);
    if ([deployYml, packageJson, nextTs, nextJs, cname].includes(null)) {
      unread += 1;
      look.push('some of the repo files could not be read, so its settings were not checked');
    }
    const r = repoFaults({
      deployYml: deployYml || '',
      packageJson: packageJson || '',
      nextConfig: nextTs || nextJs || '',
      cname: cname || '',
    });
    block.push(...r.block);
    look.push(...r.look);
    if (r.cname) notes.push(`public/CNAME on main says ${r.cname}`);
  }

  const first = await get(origin, { redirect: 'manual' });
  const location = resolve(first.headers.get('location') || '', origin)?.href || '';
  let onPages = false;
  let settled = '';
  if (first.status !== 200 && location) {
    const there = await once(location);
    settled = there.url;
    onPages = there.headers.has('x-github-request-id') && sameSite(new URL(settled), domain);
  }
  const start = classifyStart({ status: first.status, location, domain, onPages });
  if (start.mode === 'blocked') {
    block.push(start.why);
    return { domain, mode: start.mode, block, look, notes, pages: 0 };
  }
  // After a switch, read the host where Pages really answered, never the bare name:
  // www can be on Pages while the naked domain is still the old host.
  const root = start.mode === 'live' ? new URL('/', settled).href : origin;
  if (start.mode === 'live') {
    notes.push('already switched: this checked the live domain');
    if (new URL(root).hostname !== domain)
      block.push(`the site settles on ${new URL(root).hostname}, not on the naked domain`);
  }
  if (heldCheck && start.mode === 'default') {
    const bare = await heldCheck(domain);
    const www = bare || (await heldCheck(`www.${domain}`));
    const held = bare || www || (bare === null || www === null ? null : false);
    if (held)
      block.push(
        `GitHub already serves ${domain} from another repository, maybe in another account. Free it before any switch, or the site goes down (if this repo was bound in the last few minutes, wait 10 and run again)`,
      );
    if (held === null) {
      unread += 1;
      look.push(`could not ask GitHub whether another repository holds ${domain}`);
    }
  }
  const basePath = new URL(root).pathname;
  const host = new URL(root).host;
  const inFolder = (u) => u.pathname.startsWith(basePath) || `${u.pathname}/` === basePath;

  // Crawl the copy: home, sitemap, then every internal link.
  const seen = new Map();
  const queued = new Set(['/']);
  const queue = ['/'];
  let truncated = false;
  const add = (p) => {
    if (!p || queued.has(p)) return;
    if (queued.size >= maxPages) {
      truncated = true;
      return;
    }
    queued.add(p);
    queue.push(p);
  };
  const askSitemap = async (u) => {
    const res = await get(u);
    if (refusedStatus(res.status)) {
      unread += 1;
      look.push(
        `the copy's sitemap answered ${res.status || 'nothing'}, so pages may be missing here`,
      );
    }
    return res;
  };
  (await sitemapPaths(new URL('sitemap.xml', root).href, basePath, askSitemap, domain)).forEach(
    add,
  );
  const assets = new Map();
  const wanted = (u) => assets.set(u.origin + u.pathname, true);
  const outside = new Set();
  const mediaHosts = new Set();
  const escaped = new Set();
  const insecure = new Set();
  const fromLive = new Set();
  const leftovers = new Set();
  const deadMail = new Set();
  const forwards = new Set();

  const takeAsset = (u) => {
    if (u.protocol === 'http:' && root.startsWith('https:')) insecure.add(u.host);
    if (u.host === host) {
      if (inFolder(u)) wanted(u);
      else escaped.add(u.pathname);
    } else if (sameSite(u, domain)) {
      // Asked from the live site today, so this review shows the old file.
      fromLive.add(u.pathname);
      wanted(new URL(`.${u.pathname}`, root));
    } else mediaHosts.add(u.host);
  };
  const takeLink = (u, from) => {
    const own = u.host !== host && sameSite(u, domain);
    if (TRAP.test(u.pathname)) return;
    if (u.host !== host && !own) {
      outside.add(u.host);
      return;
    }
    if (!own && !inFolder(u)) {
      escaped.add(u.pathname);
      return;
    }
    if (/[?&](p|page_id|cat|m|s|author|attachment_id|add-to-cart|replytocom)=/i.test(u.search))
      leftovers.add(`${u.pathname.split('/').slice(-2).join('/')}?${u.search.slice(1, 12)}`);
    if (/\/cdn-cgi\/l\/email-protection/i.test(u.pathname)) {
      deadMail.add(from);
      return;
    }
    if (/\/(wp-login|xmlrpc)\.php|\/wp-admin\/|\/feed\/?$/i.test(u.pathname)) {
      leftovers.add(u.pathname);
      return;
    }
    const p = pagePath(u.href, own ? '/' : basePath);
    if (p) add(p);
    else if (isFile(u.pathname)) wanted(own ? new URL(`.${u.pathname}`, root) : u);
  };

  while (queue.length && !late()) {
    const batch = queue.splice(0, 6);
    await pool(batch, 6, async (p) => {
      const res = await get(new URL(`.${p}`, root).href);
      const isPage = /html/i.test(res.type) || /<(html|body|head)\b/i.test(res.body);
      const html = visibleMarkup(res.body);
      seen.set(p, { status: res.status, html, isPage });
      if (res.status !== 200 || !isPage) return;
      const base = baseOf(html, res.url);
      for (const a of anchors(html)) {
        if (!a.href || /^(#|mailto:|tel:|sms:|javascript:)/i.test(a.href)) continue;
        const u = resolve(a.href, base);
        if (u) takeLink(u, p);
      }
      const next = forwardsTo(html);
      if (next) {
        const u = resolve(next, base);
        if (u && u.host !== host && sameSite(u, domain) && start.mode === 'default')
          forwards.add(p);
        else if (u) takeLink(u, p);
      }
      for (const ref of frameRefs(html)) {
        const u = resolve(ref, base);
        if (u && u.host === host) {
          if (inFolder(u)) wanted(u);
          else escaped.add(u.pathname);
        }
      }
      for (const ref of assetRefs(html)) {
        const u = resolve(ref, base);
        if (u) takeAsset(u);
      }
    });
  }
  if (truncated) {
    unread += 1;
    look.push(`read only the first ${maxPages} pages; check the rest of the site by hand`);
  }

  // Files, then whatever the stylesheets ask for in turn.
  const missing = new Set();
  const unsure = new Set();
  const gtmFiles = new Set();
  const checked = new Set();
  for (let round = 0; round < 5; round += 1) {
    const todo = [...assets.keys()].filter((u) => !checked.has(u));
    if (!todo.length) break;
    if (late()) {
      todo.forEach((u) => unsure.add(new URL(u).pathname));
      break;
    }
    todo.forEach((u) => checked.add(u));
    await pool(todo, 8, async (url) => {
      if (late()) {
        unsure.add(new URL(url).pathname);
        return;
      }
      const css = /\.css$/i.test(url);
      const js = /\.js$/i.test(url);
      const res = await get(url, { method: css || js ? 'GET' : 'HEAD' });
      if (js && res.body.includes(FFC_GTM)) gtmFiles.add(new URL(url).pathname);
      if (refusedStatus(res.status)) unsure.add(new URL(url).pathname);
      else if (res.status !== 200) missing.add(new URL(url).pathname);
      else if (css)
        for (const ref of cssRefs(res.body)) {
          const u = resolve(ref, url);
          if (u) takeAsset(u);
        }
    });
  }

  // `/a` and `/a/` are one page.
  const pages = [];
  const names = new Set();
  for (const [p, v] of seen)
    if (v.status === 200 && v.isPage && !names.has(norm(p))) {
      names.add(norm(p));
      pages.push([p, v]);
    }
  if (!pages.length) block.push('no page of the copy could be read');
  const home = seen.get('/')?.html || '';
  const dead = [...seen].filter(([, v]) => v.status !== 200 && !refusedStatus(v.status));
  if (dead.length)
    block.push(`${dead.length} linked pages do not open: ${sample(dead.map(([p]) => p))}`);
  for (const [p, v] of seen) if (refusedStatus(v.status)) unsure.add(p);
  queue.forEach((p) => unsure.add(p));
  const downloads = [...seen].filter(([, v]) => v.status === 200 && !v.isPage).map(([p]) => p);
  if (downloads.length)
    block.push(`${downloads.length} pages arrive as a file, not a page: ${sample(downloads)}`);
  if (forwards.size)
    block.push(`${forwards.size} pages forward to the live site: ${sample([...forwards])}`);
  if (deadMail.size)
    block.push(
      `${deadMail.size} pages have a scrambled email link that can't open: ${sample([...deadMail])}`,
    );
  if (escaped.size)
    block.push(
      `${escaped.size} addresses leave the repo's folder, so they work only at a domain root: ${sample([...escaped])}`,
    );
  if (fromLive.size && start.mode === 'default')
    look.push(
      `${fromLive.size} files are asked from the live site by full address, so this copy still shows the old host's files: ${sample([...fromLive])}`,
    );
  if (insecure.size)
    block.push(`files asked over http://, which browsers block: ${sample([...insecure])}`);
  if (leftovers.size)
    look.push(`${leftovers.size} links still use WordPress addresses: ${sample([...leftovers])}`);

  const on = (test) => pages.filter(([, v]) => test(v.html)).map(([p]) => p);
  const locked = on(isLockout);
  if (locked.length)
    block.push(
      `${locked.length} pages are a saved lockout or "checking your browser" screen: ${sample(locked)}`,
    );
  const saved404 = on((h) =>
    NOT_FOUND_TITLE.test(textOf(/<title[^>]*>([\s\S]*?)<\/title>/i.exec(h)?.[1] || '')),
  );
  if (saved404.length)
    block.push(`${saved404.length} pages are a saved "not found" page: ${sample(saved404)}`);
  const homeText = textOf(withoutScripts(home));
  const clones = on((h) => textOf(withoutScripts(h)) === homeText).filter(
    (p) => !/^\/(home|index|front-page|main)?\/?$/i.test(p),
  );
  if (homeText.length > 200 && clones.length)
    block.push(`${clones.length} pages are the home page again: ${sample(clones)}`);

  // A page that only forwards has no footer to carry the links.
  const foot = pages
    .filter(([, v]) => forwardsTo(v.html) === null)
    .map(([p, v]) => [p, footerLinks(v.html, repo)]);
  const list = (f) => foot.filter(([, v]) => f(v)).map(([p]) => p);
  const noFfc = list((v) => !v.ffc);
  const noEdit = list((v) => !v.edit && !v.wrongTarget);
  const other = list((v) => v.otherLabel);
  const wrong = list((v) => v.wrongTarget);
  if (noFfc.length)
    block.push(`${noFfc.length} pages lack the Free For Charity link: ${sample(noFfc)}`);
  if (noEdit.length)
    block.push(`${noEdit.length} pages lack the "${EDIT_LABEL}" link: ${sample(noEdit)}`);
  if (other.length)
    look.push(
      `${other.length} pages call the edit link something other than "${EDIT_LABEL}" (fine on a translated page): ${sample(other)}`,
    );
  if (wrong.length)
    block.push(`${wrong.length} pages send "${EDIT_LABEL}" somewhere other than this repository`);

  const forms = [];
  const maybe = [];
  for (const [p, v] of pages)
    for (const f of deadForms(v.html, domain)) (f.sure ? forms : maybe).push(`${p} (${f.what})`);
  if (forms.length) block.push(`${forms.length} forms still need the old server: ${sample(forms)}`);
  if (maybe.length)
    look.push(`${maybe.length} forms may do nothing here, press each button: ${sample(maybe)}`);

  const lazy = pages.map(([p, v]) => [p, lazyPlaceholders(v.html)]).filter(([, n]) => n);
  if (lazy.length)
    look.push(
      `${lazy.reduce((t, [, n]) => t + n, 0)} pictures or embeds wait for a lazy-load script on ${lazy.length} pages: ${sample(lazy.map(([p]) => p))}`,
    );
  if (domain !== 'freeforcharity.org') {
    const gtm = on((h) => h.includes(FFC_GTM));
    if (gtm.length || gtmFiles.size)
      block.push(
        `${gtm.length + gtmFiles.size} pages or scripts load Free For Charity's own analytics ID`,
      );
  }
  const codes = on((h) =>
    /\[\/?[a-z][a-z0-9-]*_[a-z0-9_-]+(\s[^\]]*)?\]|\[\/[a-z][a-z0-9-]+\]|\[[a-z][a-z0-9_-]*\s+[a-z_-]+=[^\]]*\]/i.test(
      textOf(withoutScripts(h)),
    ),
  );
  if (codes.length)
    block.push(`${codes.length} pages show a raw [shortcode] to visitors: ${sample(codes)}`);
  const hidden = on((h) =>
    [...h.matchAll(OPEN('meta'))].some(
      ([t]) =>
        /^(robots|googlebot)$/i.test(attr(t, 'name') || '') &&
        /noindex/i.test(attr(t, 'content') || ''),
    ),
  );
  if (hidden.length)
    look.push(
      `${hidden.length} pages ask search engines to stay away (noindex); did the live ones? ${sample(hidden)}`,
    );
  // A shop plugin's cart and checkout ran on the WordPress server.
  const shop = on((h) =>
    [...withoutScripts(h).matchAll(OPEN('body|a|button|form|div|input'))].some(
      ([t]) =>
        /(^|\s)(add_to_cart_button|single_add_to_cart_button|(wp-block-)?woocommerce-(cart|checkout)(-form)?)(\s|$)/i.test(
          attr(t, 'class') || '',
        ) || /[?&]add-to-cart=/i.test(attr(t, 'href') || ''),
    ),
  );
  if (shop.length)
    look.push(
      `${shop.length} pages belong to a WordPress shop, which can't take an order on a copy; hold the switch until it is replaced (we offer a shop in Zeffy) or the owner agrees to close it: ${sample(shop)}`,
    );
  const digits = (t) => t.replace(/\D/g, '').replace(/^1(?=\d{10}$)/, '');
  // Extensions and country codes are not a different number.
  const dialled = (href) => {
    let t = href;
    try {
      t = decodeURIComponent(href);
    } catch {
      // not percent-encoded after all
    }
    return digits(t.slice(4).split(/[,;x]|ext/i)[0]);
  };
  const misdial = on((h) =>
    anchors(h).some((a) => {
      if (!/^tel:/i.test(a.href)) return false;
      const shown = digits(a.text);
      return shown.length === 10 && !dialled(a.href).endsWith(shown.replace(/^0/, ''));
    }),
  );
  if (misdial.length)
    block.push(`${misdial.length} pages dial another number than they show: ${sample(misdial)}`);
  const odd = [...assets.keys()].filter((u) => /\.(heic|heif|mov)$/i.test(new URL(u).pathname));
  if (odd.length)
    look.push(`${odd.length} pictures or films are in a format most browsers can't show`);
  const waiting = on((h) => /awaiting information/i.test(textOf(withoutScripts(h))));
  if (waiting.length)
    look.push(`${waiting.length} pages say "Awaiting information": ${sample(waiting)}`);
  // A shared link shows no picture when its address is not a full one.
  const share = on((h) =>
    [...h.matchAll(OPEN('meta'))].some(
      ([t]) =>
        /^(og:(image|url)|twitter:image)$/i.test(attr(t, 'property') || attr(t, 'name') || '') &&
        !/^https?:\/\//i.test((attr(t, 'content') || 'https://').trim()),
    ),
  );
  if (share.length)
    block.push(
      `${share.length} pages give their share picture or address without https://, so a shared link shows no picture: ${sample(share)}`,
    );
  if (domain !== 'freeforcharity.org') {
    const says = (path, words) =>
      pages
        .filter(([q, v]) => path.test(q) && words.test(textOf(withoutScripts(v.html))))
        .map(([q]) => q);
    const state = says(/terms/i, /State of North Carolina/i);
    if (state.length)
      look.push(
        `the terms follow North Carolina law, the template's own state; is the owner based there? ${sample(state)}`,
      );
    const extras = says(
      /privacy|cookie/i,
      /gravatar|charity application process|edit or publish an article/i,
    );
    if (extras.length)
      look.push(
        `the policy pages describe comments, sign-ins or Free For Charity's own application, which a copied site doesn't have: ${sample(extras)}`,
      );
  }
  const canonical = [...home.matchAll(OPEN('link'))]
    .map(([t]) => (/canonical/i.test(attr(t, 'rel') || '') ? attr(t, 'href') : null))
    .find(Boolean);
  const named = canonical && resolve(canonical, root);
  if (named && !sameSite(named, domain) && (start.mode === 'live' || named.host !== host))
    block.push(`the home page tells search engines its address is ${named.host}, not ${domain}`);
  const searches = on((h) =>
    [...withoutScripts(h).matchAll(/<form\b[^>]*>[\s\S]*?<\/form>/gi)].some(([f]) =>
      [...f.matchAll(OPEN('input'))].some(([t]) => attr(t, 'name') === 's'),
    ),
  );
  if (searches.length)
    look.push(`${searches.length} pages have WordPress's search box; try it: ${sample(searches)}`);

  // A made-up address, one folder deep and three folders deep.
  for (const p of ['ffc-check-no-such-page/', 'ffc-check/no/such-page/']) {
    const res = await get(new URL(p, root).href);
    const html = visibleMarkup(res.body);
    if (refusedStatus(res.status)) {
      unsure.add(`/${p}`);
      continue;
    }
    const faults = notFoundFaults({ status: res.status, html, homeHtml: home, repo });
    const base = baseOf(html, res.url);
    if (/awaiting information/i.test(textOf(withoutScripts(html))))
      look.push(`the "not found" page at /${p} says "Awaiting information"`);
    const refs = assetRefs(html)
      .map((r) => resolve(r, base))
      .filter((u) => u && u.host === host);
    let bad = 0;
    await pool([...new Set(refs.map((u) => u.origin + u.pathname))], 6, async (u) => {
      const { status } = await get(u, { method: 'HEAD' });
      if (status !== 200 && !refusedStatus(status)) bad += 1;
    });
    if (bad) faults.push(`${bad} of its files do not load at that depth`);
    if (faults.length) block.push(`the "not found" page at /${p} ${faults.join('; ')}`);
  }

  // Lists a person has to work through.
  const mail = new Set();
  const tel = new Set();
  const embeds = new Set();
  const scripts = new Set();
  let inline = 0;
  for (const [, v] of pages) {
    for (const a of anchors(v.html)) {
      if (/^mailto:/i.test(a.href))
        for (const one of a.href
          .slice(7)
          .split('?')[0]
          .split(/[,;]|%2C/i)) {
          const m = /(?:@|%(?:25)*40)([a-z0-9.-]+\.[a-z]{2,})\s*$/i.exec(one.trim());
          if (m) mail.add(m[1].toLowerCase());
        }
      if (/^tel:/i.test(a.href)) tel.add(a.href.replace(/\D/g, '').slice(-10));
    }
    for (const [tag] of withoutScripts(v.html).matchAll(/<iframe\b[^>]*>/gi)) {
      const u = resolve(attr(tag, 'src') || attr(tag, 'data-src') || '', root);
      if (u) embeds.add(u.host);
    }
    for (const [tag] of v.html.matchAll(/<script\b[^>]*>/gi)) {
      const type = attr(tag, 'type') || '';
      const src = attr(tag, 'src');
      if (src) {
        const u = resolve(src, root);
        if (u) scripts.add(u.host === host ? u.pathname.split('/').pop() : u.host);
      } else if (!/json/i.test(type)) inline += 1;
    }
  }
  if (tel.size > 1) look.push(`call links dial ${tel.size} different numbers; check they agree`);
  notes.push(
    `read every script (${scripts.size} files, ${inline} inline blocks): ${sample([...scripts], 25)}`,
  );
  if (outside.size)
    notes.push(`open the links to ${outside.size} outside sites: ${sample([...outside], 25)}`);
  if (embeds.size) notes.push(`play or use the embeds from: ${sample([...embeds], 12)}`);
  if (mediaHosts.size)
    notes.push(
      `pictures, fonts or scripts come from other hosts; none may belong to a service that is ending: ${sample([...mediaHosts], 20)}`,
    );
  if (mail.size) notes.push(`confirm a mailbox exists and is read at: ${sample([...mail], 8)}`);
  if (mailCheck)
    for (const d of mail) {
      const accepts = await mailCheck(d);
      if (accepts === null) {
        unread += 1;
        look.push(`could not look up whether ${d} receives mail`);
      }
      if (accepts === false)
        block.push(
          `the pages offer an address at ${d}, which has no MX record: its mail goes wherever the naked domain points, so it stops at the switch`,
        );
    }

  const alsoDead = [];
  // The live site, gently: one page at a time, and stop at the first refusal.
  if (live && start.mode === 'default') {
    let stopped = '';
    let asked = 0;
    const slow = async (u, method = 'GET') => {
      if (!stopped && (asked >= maxLiveRequests || late()))
        stopped = 'enough was asked of it for one run';
      if (stopped) return { status: 0, body: '', headers: new Headers(), url: u, type: '' };
      if (asked) await new Promise((r) => setTimeout(r, liveDelayMs));
      asked += 1;
      let r = await once(u, { method, redirect: 'manual' });
      // Follow by hand, so every hop is paced and counted.
      for (let hop = 0; hop < 3 && r.status >= 300 && r.status < 400; hop += 1) {
        const next = resolve(r.headers.get('location') || '', u);
        if (!next || asked >= maxLiveRequests) break;
        await new Promise((ok) => setTimeout(ok, liveDelayMs));
        asked += 1;
        u = next.href;
        r = await once(u, { method, redirect: 'manual' });
      }
      // An outside site's answer (a payment page that refuses robots) says nothing about this host.
      const at = new URL(u);
      if (!sameSite(at, domain) && at.host !== new URL(liveBase).host) return r;
      if (r.status === 0 || r.status === 202 || [401, 403, 406, 418, 429].includes(r.status))
        stopped = `it answered ${r.status || 'nothing'}`;
      else if (r.status >= 500) stopped = `it answered ${r.status}`;
      else if (isLockout(r.body)) stopped = 'it showed a "checking your browser" or lockout screen';
      return r;
    };
    const liveHome = await slow(liveBase);
    if (stopped || liveHome.status !== 200) {
      unread += 1;
      look.push(
        `NOT compared with the live site: ${stopped || `it answered ${liveHome.status}`}. Missing pages were not looked for`,
      );
    } else {
      const want = new Map([['/', '/']]);
      const wantPage = (p) => p && !want.has(norm(p)) && want.set(norm(p), p);
      let listed = false;
      for (const f of ['wp-sitemap.xml', 'sitemap_index.xml', 'sitemap.xml']) {
        const found = (await sitemapPaths(new URL(f, liveBase).href, '/', slow, domain)).filter(
          Boolean,
        );
        found.forEach(wantPage);
        listed ||= found.length > 0;
        if (listed || stopped) break;
      }
      if (!listed && !stopped)
        look.push(
          'the live site gave no sitemap, so only pages linked from its home page were looked for; list its pages with 705',
        );
      for (const a of anchors(visibleMarkup(liveHome.body))) {
        const u = resolve(a.href, liveBase);
        if (u && sameSite(u, domain) && !u.search && !TRAP.test(u.pathname))
          wantPage(pagePath(u.href, '/'));
      }
      const mine = new Map(pages.map(([p, v]) => [norm(p), v.html]));
      const gone = [];
      const orphans = [];
      const absent = [...want].filter(([k]) => !mine.has(k)).map(([, p]) => p);
      await pool(absent.slice(0, 200), 6, async (p) => {
        if (late()) {
          unsure.add(p);
          return;
        }
        const r = await get(new URL(`.${p}`, root).href);
        if (r.status === 200) orphans.push(p);
        else if (!refusedStatus(r.status)) gone.push(p);
      });
      if (absent.length > 200) look.push(`${absent.length - 200} live pages were not looked for`);
      if (orphans.length && !truncated)
        look.push(
          `${orphans.length} pages open on the copy but nothing links to them: ${sample(orphans)}`,
        );
      const archive = (p) =>
        /\/(author|category|tag|[a-z_-]+[_-](category|cat|tag|type))\/|\/page\/\d+\/?$|^\/\d{4}\/(\d\d\/){0,2}$/i.test(
          p.replace(/\/?$/, '/'),
        );
      const real = [];
      let asks = 0;
      for (const p of gone.filter((g) => !archive(g))) {
        // A live link that is dead, or leaves for another site, is no missing page.
        if (!stopped && asks < 12) {
          asks += 1;
          const r = await slow(new URL(p.replace(/^\//, ''), liveBase).href);
          const left = resolve(r.url, liveBase);
          if (r.status === 404 || r.status === 410) continue;
          if (!stopped && left && !sameSite(left, domain) && left.host !== new URL(liveBase).host) {
            look.push(
              `${p} forwards to ${left.hostname} on the live site; the copy has no such link`,
            );
            continue;
          }
        }
        real.push(p);
      }
      const lists = gone.filter(archive);
      if (real.length)
        block.push(`${real.length} live pages are not on the copy: ${sample(real, 10)}`);
      if (lists.length)
        look.push(
          `${lists.length} archive lists (author, category, tag, date) are not on the copy: ${sample(lists)}`,
        );
      let compared = 0;
      const diffs = new Map();
      const emptied = [];
      for (const [k, p] of want) {
        if (stopped || compared >= maxLivePages) break;
        // A page that only forwards has no words to compare.
        if (!mine.has(k) || forwardsTo(mine.get(k)) !== null) continue;
        const r = k === '/' ? liveHome : await slow(new URL(p.replace(/^\//, ''), liveBase).href);
        if (stopped) break;
        compared += 1;
        if (r.status !== 200) {
          look.push(`${p} answers ${r.status} on the live site`);
          continue;
        }
        for (const d of pageDiff(visibleMarkup(r.body), mine.get(k))) {
          const lost = Number(/about (\d+)% fewer words/.exec(d)?.[1] || 0);
          if (lost >= 60 && !PLUGIN_PAGE.test(p)) emptied.push(p);
          const kind = lost ? 'fewer words' : d.split(' ')[0];
          if (!diffs.has(kind)) diffs.set(kind, []);
          diffs.get(kind).push(`${p} (${d})`);
        }
      }
      if (emptied.length)
        block.push(`${emptied.length} pages lost most of their words: ${sample(emptied)}`);
      for (const [kind, list2] of diffs)
        look.push(
          `${list2.length} pages have fewer ${kind.replace('fewer ', '')}: ${sample(list2, 4)}`,
        );
      // Dead on the live site too is not a fault of the copy.
      for (const p of [...missing]
        .filter((f) => !/\/(_next|_ffc|fonts\.g)/i.test(f))
        .slice(0, 12)) {
        if (stopped) break;
        const r = await slow(new URL(p.slice(basePath.length), liveBase).href, 'HEAD');
        if (r.status === 404 || r.status === 410) {
          missing.delete(p);
          alsoDead.push(p);
        }
      }
      if (stopped) {
        look.push(`stopped reading the live site after ${compared} pages: ${stopped}`);
        // Its own request limit is expected on a large site; a refusal is not.
        if (/^it (answered|showed)/.test(stopped)) unread += 1;
      } else if (compared < mine.size && compared >= maxLivePages)
        look.push(`compared ${compared} of ${want.size} live pages; the rest were not read`);
      notes.push(`compared ${compared} pages with the live site by counting, not by looking`);
    }
  }
  if (missing.size)
    block.push(`${missing.size} files the pages ask for are missing: ${sample([...missing])}`);
  if (alsoDead.length)
    look.push(`${alsoDead.length} files are missing on the live site too: ${sample(alsoDead)}`);
  if (unsure.size)
    look.push(
      `${unsure.size} addresses gave no clear answer or were not reached: ${sample([...unsure])}`,
    );
  unread += unsure.size;
  return { domain, mode: start.mode, block, look, notes, pages: pages.length, unread };
}

/** Page text must not become a log command, a heading or a link in the public summary. */
const plain = (t) =>
  String(t)
    .replace(/[\r\n]+/g, ' ')
    .replace(/\]\(/g, '] (');

export function report(r) {
  const head = r.block.length
    ? `BROKEN: ${r.block.length} fault${r.block.length === 1 ? '' : 's'} a script can see`
    : r.unread
      ? 'NOT FULLY CHECKED: see "Look at", then run it again'
      : 'Nothing a script can find. NOT a match: do the side-by-side';
  const sec = (title, items) =>
    items.length ? `\n**${title}**\n\n${items.map((i) => `- ${plain(i)}`).join('\n')}\n` : '';
  return redact(
    `### ${r.domain}: ${head}\n\n${r.pages} pages of the copy read.\n` +
      sec('Fix', r.block) +
      sec('Look at', r.look) +
      sec('For the side-by-side', r.notes),
  );
}

// --------------------------------------------------------------------------
// Self-test: a small Pages-like server, no network.
// --------------------------------------------------------------------------

async function selfTest() {
  const { strict: assert } = await import('node:assert');
  const { createServer } = await import('node:http');
  const repo = 'FFC-EX-example.org';
  const foot = `<footer><a href="https://freeforcharity.org/">Free For Charity</a> <a href="https://github.com/${ORG}/${repo}#readme">${EDIT_LABEL}</a></footer>`;
  const nav =
    '<nav><a href="./">Home</a><a href="about/">About us</a><a href="give/">Give now</a></nav>';
  const page = (body, { base = '', footer = foot, menu = nav, head = '' } = {}) =>
    `<!doctype html><html><head>${base}${head}</head><body>${menu}${body}${footer}</body></html>`;
  const up = (h) =>
    h.replaceAll('href="./"', 'href="../"').replace(/href="(about|give)\//g, 'href="../$1/');
  const good = {
    '/': page('<h1>Welcome</h1><img src="a.png"><p>Hello</p>', {
      head: '<link rel="stylesheet" href="s.css">',
    }),
    '/about/': up(page('<h1>About</h1><p>Who we are</p>')),
    '/give/': up(
      page('<h1>Give</h1><form action="https://www.paypal.com/donate" method="post"></form>'),
    ),
    '/a.png': 'x',
    '/f.woff2': 'x',
    '/s.css': '@font-face{src:url(f.woff2)}',
    404: page('<h1>Not found</h1>', { base: `<base href="/${repo}/">` }),
  };
  const serve = async (files, { redirect, bare } = {}) => {
    const server = createServer((req, res) => {
      const p = req.url.split('?')[0];
      if (redirect) {
        res.writeHead(301, { location: redirect });
        return res.end();
      }
      const key = bare ? p : p.startsWith(`/${repo}/`) ? p.slice(repo.length + 1) : null;
      const hit = key !== null && files[key] !== undefined;
      if (hit && typeof files[key] === 'number') {
        res.writeHead(files[key]);
        return res.end();
      }
      if (hit && files[key].to) {
        res.writeHead(302, { location: files[key].to });
        return res.end();
      }
      const type = /\.css$/.test(p)
        ? 'text/css'
        : /\.(png|woff2)$/.test(p)
          ? 'image/png'
          : 'text/html';
      res.writeHead(hit ? 200 : files.fallback ? 200 : 404, { 'content-type': type });
      return res.end(req.method === 'HEAD' ? '' : hit ? files[key] : files.fallback || files[404]);
    });
    await new Promise((r) => server.listen(0, '127.0.0.1', r));
    return { server, origin: `http://127.0.0.1:${server.address().port}/${repo}/` };
  };
  let cases = 0;
  const run = async (label, files, expect, opts = {}) => {
    const { server, origin } = await serve(files, opts);
    const r = await checkCopy({
      domain: 'example.org',
      repo,
      origin,
      live: Boolean(opts.liveFiles),
      liveBase: opts.liveBase,
      liveDelayMs: 0,
      readRepoFile: opts.readRepoFile,
      mailCheck: opts.mailCheck,
      heldCheck: opts.heldCheck,
    });
    server.close();
    const text = r.block.join('\n');
    if (expect === null) assert.deepEqual(r.block, [], `${label}: ${text}`);
    else assert.match(text, expect, `${label}: ${text}`);
    if (opts.look) assert.match(r.look.join('\n'), opts.look, `${label}: ${r.look.join('\n')}`);
    console.log(`PASS ${label}`);
    cases += 1;
    return r;
  };

  await run('a sound copy has no blocker', good, null);
  await run('a redirecting default URL is a blocker', good, /redirects to example\.org/, {
    redirect: 'https://example.org/',
  });
  await run(
    'a page only the sitemap names, under the final domain',
    {
      ...good,
      '/sitemap.xml': '<urlset><url><loc>https://example.org/hidden/</loc></url></urlset>',
    },
    /do not open: \/hidden\//,
  );
  await run('a linked page that 404s', { ...good, '/give/': undefined }, /do not open: \/give\//);
  const long = page(`<h1>Welcome</h1><p>${'Words that fill the home page. '.repeat(12)}</p>`);
  await run(
    'serve -s style fallback: every address is the home page',
    { ...good, '/': long, '/about/': undefined, '/give/': undefined, fallback: long },
    /home page again: \/(about|give)\/[\s\S]*answers 200, not 404/,
  );
  await run(
    'a font addressed from the domain root',
    { ...good, '/s.css': '@font-face{src:url(/fonts.gstatic.com/x.woff2)}' },
    /leave the repo's folder.*fonts\.gstatic\.com/,
  );
  await run(
    'a picture that is missing',
    { ...good, '/a.png': undefined },
    /files the pages ask for are missing.*a\.png/,
  );
  await run(
    'a page without the footer links',
    { ...good, '/about/': up(page('<h1>About</h1>', { footer: '' })) },
    /lack the Free For Charity link: \/about\/[\s\S]*lack the "Manage this site" link/,
  );
  await run(
    'another label for the edit link is reported, not blocked',
    Object.fromEntries(
      Object.entries(good).map(([k, v]) => [k, v.replaceAll(EDIT_LABEL, 'How to edit this site')]),
    ),
    null,
    { look: /something other than "Manage this site"/ },
  );
  await run(
    'the edit link points at another repository',
    { ...good, '/about/': good['/about/'].replace(repo, 'FFC-IN-Template') },
    /somewhere other than this repository/,
  );
  await run(
    'a template "not found" page',
    { ...good, 404: page('<p>Awaiting information</p>', { menu: '', footer: '' }) },
    /not found" page.*menu; lacks the footer links/,
    { look: /Awaiting information/ },
  );
  await run(
    'a "not found" page whose files break at depth',
    { ...good, 404: page('<img src="a.png">') },
    /ffc-check\/no\/such-page\/ .*do not load at that depth/,
  );
  await run(
    'a form that posts to WordPress',
    {
      ...good,
      '/about/': up(page('<form method="post" action="/wp-admin/admin-ajax.php"></form>')),
    },
    /forms still need the old server/,
  );
  await run(
    'a saved lockout page',
    { ...good, '/about/': up(page('<h1>You have been locked out</h1>')) },
    /saved lockout/,
  );
  await run(
    'the FFC analytics ID',
    { ...good, '/about/': up(page(`<script>gtm('${FFC_GTM}')</script>`)) },
    /own analytics ID/,
  );
  await run(
    'lazy placeholders are reported',
    {
      ...good,
      '/about/': up(page('<img src="data:image/gif;base64,R0lGODlhAQAB" data-src="a.png">')),
    },
    null,
    { look: /wait for a lazy-load script/ },
  );
  await run('repository settings that broke copies', good, /static_site_generator/, {
    readRepoFile: async (f) =>
      ({
        '.github/workflows/deploy.yml': '      static_site_generator: next\n',
        'package.json': '{"scripts":{"preview":"serve -s out"}}',
        'next.config.ts': 'export default {}',
      })[f] || '',
    look: /trailingSlash[\s\S]*serve -s/,
  });
  assert.deepEqual(
    repoFaults({ deployYml: '# static_site_generator: next is left out on purpose\n' }).block,
    [],
  );

  // Found by an independent review of this script, 2026-12-22.
  await run(
    'bad addresses do not stop the check',
    {
      ...good,
      '/sitemap.xml':
        '<urlset><loc>http://</loc><loc>https://example.org/100%-free/</loc></urlset>',
    },
    /do not open: \/100%/,
  );
  await run(
    'a page without an <html> tag is still read',
    { ...good, '/': '<title>Hi</title><img src="gone.png"><a href="nowhere/">x</a>' },
    /do not open: \/nowhere\/[\s\S]*missing.*gone\.png/,
  );
  await run(
    'a linked file, an import and a tight srcset that are missing',
    {
      ...good,
      '/about/': up(
        page('<a href="../form.pdf">f</a><img src="../a.png" srcset="../a.png 1x,../b.png 2x">'),
      ),
      '/s.css': '@import "deep.css";',
      '/deep.css': 'a{background:url(z.png)}',
    },
    /3 files.*(form\.pdf|b\.png|z\.png)/,
  );
  await run(
    'entities, script strings and a folder link without its slash are not faults',
    {
      ...good,
      '/about/': up(
        page(
          `<div style="background-image:url(&#x27;../a.png&#x27;)"></div><script>document.write('<img src="'+pic+'">')</script><a href="/${repo}">Home</a>`,
        ),
      ),
    },
    null,
  );
  await run(
    'own files asked from the live domain',
    { ...good, '/about/': up(page('<img src="https://www.example.org/old/x.png">')) },
    /missing.*old\/x\.png/,
    { look: /asked from the live site/ },
  );
  await run(
    'a saved "not found" page',
    { ...good, '/about/': up(page('<p>Gone</p>', { head: '<title>404 Not Found</title>' })) },
    /saved "not found" page: \/about\//,
  );
  await run(
    'a page that only forwards needs no footer',
    {
      ...good,
      '/about/': '<html><head><meta http-equiv="refresh" content="0;url=../give/"></head></html>',
    },
    null,
  );
  await run(
    'a mail address on a domain that receives none',
    { ...good, '/about/': up(page('<a href="mailto:a@none.example,b@none.example">Mail</a>')) },
    /at none\.example, which has no MX record/,
    { mailCheck: async () => false },
  );
  await run('a domain that another repository holds', good, /already serves example\.org/, {
    heldCheck: async () => true,
  });
  await run(
    'old font formats beside a working one are not missing files',
    { ...good, '/s.css': '@font-face{src:url(f.eot);src:url(f.woff2),url(f.ttf)}' },
    null,
  );
  for (const n of [
    '/+18145551212',
    'flyer-18145551212.png',
    '/814_555_1212/',
    '814%E2%80%93555%E2%80%931212',
    '/814/555/1212',
    '+44 20 7946 0958',
    '/447911123456/',
    '/555-1212/',
    '/call8145551212/',
  ])
    assert.doesNotMatch(redact(n), /\d{3}/, `redact left ${n}`);
  for (const n of ['/2018/03/19/winter/', 'jquery-3.7.1.min.js', '51136955149px', '/2019-01-14/'])
    assert.equal(redact(n), n);
  {
    const server = createServer((req, res) => {
      const host = req.headers.host;
      if (host === 'cut.example') {
        res.writeHead(200, { 'content-length': 100 });
        res.write('half');
        return setTimeout(() => res.destroy(), 20);
      }
      res.writeHead(host === 'held.example' ? 301 : 404);
      res.end(
        host === 'free.example'
          ? "<p><strong>There isn't a GitHub Pages site here.</strong></p>"
          : '<p>The site configured at this address does not contain the requested file.</p>',
      );
    });
    await new Promise((r) => server.listen(0, '127.0.0.1', r));
    const { port } = server.address();
    assert.equal(await heldOnPages('held.example', '127.0.0.1', port), true);
    assert.equal(await heldOnPages('cut.example', '127.0.0.1', port), null);
    assert.equal(await heldOnPages('empty.example', '127.0.0.1', port), true);
    assert.equal(await heldOnPages('free.example', '127.0.0.1', port), false);
    server.close();
    assert.equal(await heldOnPages('x.example', '127.0.0.1', 1), null);
  }
  await run(
    'every kind of dead address in one page',
    {
      ...good,
      '/about/': up(
        page(
          '<a href="/cdn-cgi/l/email-protection#ab">[email]</a><iframe src="../tour.html5"></iframe><img src="http://old.example/x.png">'.replace(
            '/cdn',
            `/${repo}/cdn`,
          ),
        ),
      ),
    },
    /scrambled email link[\s\S]*tour\.html5/,
  );
  await run(
    'a page that forwards to the live site',
    {
      ...good,
      '/about/':
        '<html><head><meta http-equiv="refresh" content="0; url=https://example.org/"></head></html>',
    },
    /forward to the live site: \/about\//,
  );
  await run(
    'a raw shortcode, a wrong number behind a call link, and a hidden page',
    {
      ...good,
      '/about/': up(
        page(
          '<p>[give_form id="7"]</p><a href="tel:+18145550000">(814) 555-1212</a><p>[1] a note [see below]</p>',
          { head: '<meta name="robots" content="noindex, follow">' },
        ),
      ),
    },
    /raw \[shortcode\].*\/about\/[\s\S]*dial another number.*\/about\//,
    { look: /noindex/ },
  );
  await run(
    'a shop whose cart needs WordPress',
    {
      ...good,
      '/about/': up(page('<button class="single_add_to_cart_button button">Add to cart</button>')),
    },
    null,
    { look: /WordPress shop.*\/about\// },
  );
  await run(
    'a block checkout, and an empty cart page',
    {
      ...good,
      '/about/': up(page('<div class="wp-block-woocommerce-checkout alignwide"></div>')),
      '/give/': good['/give/'].replace('<body>', '<body class="page woocommerce-cart">'),
    },
    null,
    { look: /2 pages belong to a WordPress shop/ },
  );
  await run(
    'bracketed words and matching numbers are fine',
    {
      ...good,
      '/about/': up(
        page(
          '<p>[1] [see below] [a-b] [sic]</p><a href="tel:8145551212">+1 814-555-1212</a><a href="tel:(814)%20555-1212,9">814 555 1212</a><a href="tel:+33142685300">01 42 68 53 00</a>',
        ),
      ),
    },
    null,
  );
  await run(
    'a share picture with a relative address',
    {
      ...good,
      '/about/': up(page('<h1>A</h1>', { head: '<meta property="og:image" content="../a.png">' })),
    },
    /share picture.*\/about\//,
  );
  await run(
    'policy pages left as the template wrote them',
    {
      ...good,
      '/': good['/'].replace('</body>', '<a href="terms/">T</a><a href="privacy/">P</a></body>'),
      '/terms/': up(page('<p>the laws of the State of North Carolina</p>')),
      '/privacy/': up(page('<p>An anonymized string goes to the Gravatar service</p>')),
    },
    null,
    { look: /North Carolina[\s\S]*comments, sign-ins/ },
  );
  await run(
    'a home page that names another site as its address',
    {
      ...good,
      '/': page('<h1>Hi</h1>', { head: '<link rel="canonical" href="https://other.example/">' }),
    },
    /search engines its address is other\.example/,
  );
  await run(
    'words about lockouts and a 404 Day are ordinary pages, and a logo link counts',
    {
      ...good,
      '/about/': up(
        page('<p>If you are locked out of your home, call us.</p><script>var a="<!--"</script>', {
          head: '<title>404 Day in Atlanta</title>',
          footer: foot.replace(
            '>Free For Charity<',
            '><img src="../a.png" alt="Free For Charity"><',
          ),
        }),
      ),
    },
    null,
  );
  await run(
    'a comment form',
    { ...good, '/about/': up(page('<form action="/wp-comments-post.php"></form>')) },
    /forms still need the old server/,
  );
  for (const [kind, form] of Object.entries({
    'a plugin form': '<form class="wpforms-form"></form>',
    'a plain post form': '<form method="post" action=""></form>',
  }))
    await run(kind, { ...good, '/about/': up(page(form)) }, null, { look: /press each button/ });
  await run(
    'a "one moment" screen saved as a page',
    { ...good, '/about/': up(page('<p>One moment, please...</p>')) },
    /saved lockout/,
  );
  {
    const r = await run(
      'a page that never answers is not a clean result',
      { ...good, '/give/': 503 },
      null,
      {
        look: /no clear answer/,
      },
    );
    assert.equal(r.unread, 1);
    assert.match(report(r), /NOT FULLY CHECKED/);
  }
  assert.equal(
    report({
      domain: 'x.org',
      pages: 1,
      block: ['/about/(814)%20555-1212 /8145551212 a@b.org'],
      look: [],
      notes: [],
    }).match(/814|a@b/),
    null,
  );
  assert.equal(
    redact('/jane@example.org|/814-555-1212|tel%3A8145551212|info%40x.org'),
    '[address]|/[number]|[number]|[address]',
  );
  assert.equal(anchors('<a data-x="a>b" href="q/">t</a>')[0].href, 'q/');
  assert.equal(anchors('<a name="x"><a href="r/">t</a>')[0].href, 'r/');
  assert.equal(attr('<img alt="x src=foo" src="real.png">', 'src'), 'real.png');

  // A live site that refuses is asked once, not a hundred times.
  for (const [status, body] of [
    [202, 'wait'],
    [403, 'no'],
    [406, 'mod_security'],
    [429, 'slow down'],
    [200, '<html><p>You have been locked out</p></html>'],
  ]) {
    let hits = 0;
    const wall = createServer((_, res) => {
      hits += 1;
      res.writeHead(status, { 'content-type': 'text/html' });
      res.end(body);
    });
    await new Promise((r) => wall.listen(0, '127.0.0.1', r));
    const open = await serve(good);
    const walled = await checkCopy({
      domain: 'example.org',
      repo,
      origin: open.origin,
      liveBase: `http://127.0.0.1:${wall.address().port}/`,
      liveDelayMs: 0,
    });
    wall.close();
    open.server.close();
    assert.equal(hits, 1, `a live site answering ${status} was asked ${hits} times`);
    assert.match(walled.look.join('\n'), /NOT compared with the live site/);
    assert.match(report(walled), /NOT FULLY CHECKED/);
    console.log(`PASS a live site that answers ${status} "${body.slice(0, 9)}" is asked once`);
    cases += 1;
  }

  // Against a "live" site: a missing page, and a page that lost its video.
  const pay = createServer((_, res) => {
    res.writeHead(403);
    res.end('no robots');
  });
  await new Promise((r) => pay.listen(0, '127.0.0.1', r));
  const liveSite = await serve(
    {
      '/pay/': { to: `http://localhost:${pay.address().port}/` },
      '/about/': page(`<p>${'words '.repeat(80)}</p>`),
      '/': page('<h1>Welcome</h1><iframe src="https://www.youtube.com/embed/x"></iframe>'),
      '/wp-sitemap.xml':
        '<urlset><url><loc>/gala/</loc></url><url><loc>/dead/</loc></url><url><loc>/pay/</loc></url><url><loc>/author/admin/</loc></url></urlset>',
      '/gala/': page('<h1>Gala</h1>'),
      404: 'no',
    },
    { bare: true },
  );
  const liveBase = new URL('/', liveSite.origin).href;
  const site = await serve({
    ...good,
    '/about/':
      '<html><head><meta http-equiv="refresh" content="0;url=../give/"></head><body>Moved</body></html>',
  });
  const r = await checkCopy({
    domain: '127.0.0.1',
    repo,
    origin: site.origin,
    liveBase,
    liveDelayMs: 0,
  });
  liveSite.server.close();
  pay.close();
  assert.match(r.look.join('\n'), /\/pay\/ forwards to localhost/);
  assert.doesNotMatch(r.block.join('\n'), /lost most of their words/);
  assert.equal(r.unread, 0);
  site.server.close();
  assert.match(r.look.join('\n'), /videos and embeds 1 live, 0 on the copy/);
  assert.match(r.block.join('\n'), /1 live pages are not on the copy: \/gala\//);
  assert.match(r.look.join('\n'), /1 archive lists/);
  console.log('PASS a video that is gone from the copy is reported');
  cases += 1;

  // Anything the check could not read keeps the run red.
  {
    const half = await serve(good);
    const at = { domain: 'example.org', repo, origin: half.origin, live: false };
    for (const [why, more] of [
      ['GitHub did not say who holds the domain', { heldCheck: async () => null }],
      ['a repo file did not load', { readRepoFile: async () => null }],
      ['the page limit was reached', { maxPages: 1 }],
      ['time ran out', { budgetMs: 0 }],
    ]) {
      const res = await checkCopy({ ...at, ...more });
      assert.doesNotMatch(report(res), /Nothing a script can find/, why);
    }
    half.server.close();
  }
  {
    const only = async (u) => ({
      status: /wp-sitemap/.test(u) ? 200 : 404,
      body: '<urlset><url><loc>https://www.example.org/gala/</loc></url></urlset>',
    });
    assert.deepEqual(
      await sitemapPaths('https://example.org/wp-sitemap.xml', '/', only, 'example.org'),
      ['/gala/'],
    );
  }
  const out = report({ domain: 'x.org', pages: 1, block: [], look: [], notes: [] });
  assert.match(out, /NOT a match/);
  assert.doesNotMatch(
    report({
      domain: 'x',
      pages: 1,
      block: ['a\n::error::b [c](https://e.example)'],
      look: [],
      notes: [],
    }),
    /^::|\]\(/m,
  );
  assert.equal(repoFaults({ cname: 'example.org\n::error::x' }).cname, 'example.org');
  assert.equal(
    classifyStart({ status: 301, location: 'https://x.org/', domain: 'x.org', onPages: true }).mode,
    'live',
  );
  assert.equal(
    classifyStart({ status: 301, location: 'https://x.org/', domain: 'x.org', onPages: false })
      .mode,
    'blocked',
  );
  assert.equal(
    classifyStart({
      status: 301,
      location: 'https://staging.x.org/',
      domain: 'x.org',
      onPages: true,
    }).mode,
    'blocked',
  );
  assert.equal(classifyStart({ status: 0, domain: 'x.org' }).mode, 'blocked');
  assert.equal(deadForms('<form action="mailto:a@b.c" method="post"></form>', 'x.org').length, 0);
  assert.equal(lazyPlaceholders('<img src="a.jpg" data-src="a.jpg">'), 0);
  assert.equal(pagePath('https://h/R/wp-content/x/', '/R/'), null);
  assert.equal(pagePath('https://h/R/a/index.html', '/R/'), '/a/');
  console.log(`self-test OK (${cases} cases)`);
}

// --------------------------------------------------------------------------

function arg(name) {
  const hit = process.argv.find((a) => a.startsWith(`--${name}=`));
  return hit ? hit.slice(name.length + 3) : '';
}

async function main() {
  if (process.argv.includes('--self-test')) return selfTest();
  // Red until the end is reached: Node leaves with 0 when an await never settles.
  process.exitCode = 1;
  const domains = parseDomains(arg('domain'));
  const bad = domains.filter((d) => !/^[a-z0-9.-]+\.[a-z]{2,}$/.test(d));
  if (!domains.length || bad.length) {
    console.error('Usage: --domain=<domain>[,<domain>] [--origin=url] [--repo=name] [--no-live]');
    process.exit(2);
  }
  if (domains.length > 1 && (arg('origin') || arg('repo'))) {
    console.error('--origin and --repo need a single domain');
    process.exit(2);
  }
  const origin = arg('origin');
  if (
    origin &&
    (URL.parse?.(origin) ?? resolve(origin, 'https://x.invalid/'))?.host !== PAGES_HOST
  ) {
    console.error(`--origin must be an address on https://${PAGES_HOST}/`);
    process.exit(2);
  }
  let failed = false;
  for (const domain of domains) {
    // The repository's real name: some hold capitals, and Pages paths are case-sensitive.
    let repo = arg('repo');
    let noRepo = false;
    if (!repo) {
      const token = process.env.GITHUB_TOKEN || process.env.GH_TOKEN;
      const res = await fetch(`https://api.github.com/repos/${ORG}/FFC-EX-${domain}`, {
        headers: {
          'User-Agent': 'ffc-site-copy-check',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        signal: AbortSignal.timeout(15000),
      }).catch(() => null);
      const info = res?.ok ? await res.json().catch(() => null) : null;
      repo = info?.name || `FFC-EX-${domain}`;
      // 120 finds the repo by this exact name, and only warns after DNS has moved.
      if (res?.status === 404) noRepo = true;
    }
    const readRepoFile = async (file) => {
      const res = await get(`https://raw.githubusercontent.com/${ORG}/${repo}/HEAD/${file}`);
      // Not there is an answer; no answer is not.
      return res.status === 200 ? res.body : res.status === 404 ? '' : null;
    };
    const result = await checkCopy({
      mailCheck: acceptsMail,
      heldCheck: heldOnPages,
      domain,
      repo,
      origin: origin || undefined,
      live: !process.argv.includes('--no-live'),
      readRepoFile,
    }).catch((err) => ({
      domain,
      block: [`the check itself failed (${err?.name || 'error'}), so this copy was NOT checked`],
      look: [],
      notes: [],
      pages: 0,
    }));
    if (noRepo)
      result.block.unshift(
        `there is no public repository called exactly FFC-EX-${domain}, the only name 120 looks for`,
      );
    const text = report(result);
    console.log(text);
    if (process.env.GITHUB_STEP_SUMMARY)
      appendFileSync(process.env.GITHUB_STEP_SUMMARY, `${text}\n`);
    failed ||= result.block.length > 0 || result.unread > 0;
  }
  process.exit(failed ? 1 : 0);
}

if (import.meta.url === pathToFileURL(process.argv[1] || '').href)
  main().catch((err) => {
    console.error(redact(err?.stack || err));
    process.exit(2);
  });
