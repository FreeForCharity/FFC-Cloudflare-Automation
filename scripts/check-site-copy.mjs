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
 * Exit codes: 0 no blocker found, 1 at least one blocker, 2 usage or crash.
 */

import { appendFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

const ORG = 'FreeForCharity';
const PAGES_HOST = 'freeforcharity.github.io';
const FFC_LINK = /^https?:\/\/(www\.)?freeforcharity\.org\/?(\?|#|$)/i;
const FFC_GTM = 'GTM-TQ5H8HPR';
const EDIT_LABEL = 'How to edit this site';
const OLD_EDIT_LABEL = 'Manage this site';
const LOCKOUT =
  /you (have been|are) (temporarily )?(locked out|blocked)|one moment, please|just a moment\.\.\.|checking your browser|access (from your area|to this site) has been/i;
const WP_FORM =
  /admin-ajax\.php|wp-comments-post\.php|wp-login\.php|forminator|wpforms|wpcf7|mc4wp|gform_|give-form|et_pb_contact_form|ninja-forms|fluentform|elementor-form/i;
const PLACEHOLDER_SRC =
  /^data:image\/(gif;base64,R0lGOD|svg\+xml|png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAAB)/i;

// --------------------------------------------------------------------------
// Pure helpers.
// --------------------------------------------------------------------------

const decode = (s) =>
  String(s ?? '')
    .replace(/&#0?38;|&amp;/g, '&')
    .replace(/&quot;|&#0?34;/g, '"')
    .replace(/&#0?39;|&#8217;|&rsquo;/g, "'")
    .replace(/&nbsp;|&#160;/g, ' ');

const textOf = (html) =>
  decode(String(html).replace(/<[^>]+>/g, ' '))
    .replace(/\s+/g, ' ')
    .trim();

/** Drop what a browser never renders, so commented-out markup is not counted. */
export function visibleMarkup(html) {
  return String(html || '')
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/<noscript\b[\s\S]*?<\/noscript>/gi, '');
}

const withoutScripts = (html) =>
  html
    .replace(/<script\b[\s\S]*?<\/script>/gi, '')
    .replace(/<style\b[\s\S]*?<\/style>/gi, '')
    .replace(/<template\b[\s\S]*?<\/template>/gi, '');

export function attr(tag, name) {
  const m = new RegExp(`\\s${name}\\s*=\\s*(?:"([^"]*)"|'([^']*)'|([^\\s>]+))`, 'i').exec(tag);
  return m ? decode(m[1] ?? m[2] ?? m[3] ?? '') : null;
}

export function anchors(html) {
  const out = [];
  for (const m of withoutScripts(html).matchAll(/<a\b([^>]*)>([\s\S]*?)<\/a>/gi)) {
    const href = attr(`<a${m[1]}>`, 'href');
    if (href !== null) out.push({ href: href.trim(), text: textOf(m[2]) });
  }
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
  const body = html.replace(/<style\b([^>]*)>([\s\S]*?)<\/style>/gi, (_, a, css) => {
    refs.push(...cssRefs(css));
    return `<style${a}></style>`;
  });
  for (const [tag, name] of body.matchAll(
    /<(img|script|source|video|audio|link|input)\b(?:[^>"']|"[^"]*"|'[^']*')*>/gi,
  )) {
    if (/^link$/i.test(name)) {
      if (!/\b(stylesheet|icon|manifest|preload|apple-touch-icon)\b/i.test(attr(tag, 'rel') || ''))
        continue;
      refs.push(attr(tag, 'href'));
    } else {
      refs.push(attr(tag, 'src'), attr(tag, 'poster'));
    }
    for (const part of (attr(tag, 'srcset') || '').split(/,\s+/)) refs.push(part.split(/\s/)[0]);
  }
  for (const m of body.matchAll(/\sstyle\s*=\s*(?:"([^"]*)"|'([^']*)')/gi))
    refs.push(...cssRefs(decode(m[1] ?? m[2])));
  return refs.filter((r) => r && !/^(data:|blob:|about:|#|javascript:)/i.test(r));
}

export function cssRefs(css) {
  return [
    ...String(css)
      .replace(/\/\*[\s\S]*?\*\//g, '')
      .matchAll(/url\(\s*(?:"([^"]*)"|'([^']*)'|([^)\s]*))\s*\)/gi),
  ]
    .map((m) => m[1] ?? m[2] ?? m[3])
    .filter((r) => r && !/^(data:|blob:|about:|#)/i.test(r));
}

/** Pictures whose real file waits in a data- attribute for a script that may be gone. */
export function lazyPlaceholders(html) {
  let n = 0;
  for (const [tag] of withoutScripts(html).matchAll(/<(?:img|iframe)\b[^>]*>/gi)) {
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
    if (WP_FORM.test(action)) out.push('posts to WordPress');
    else if (WP_FORM.test(open + m[2])) out.push('a WordPress plugin form');
    else if (post) out.push('posts to a page that can not answer');
  }
  return out;
}

/** Footer standard: both links, on this page. */
export function footerLinks(html, repo) {
  const all = anchors(html);
  const ffc = all.some((a) => FFC_LINK.test(a.href) && /free\s*for\s*charity/i.test(a.text));
  const toRepo = (a) =>
    a.href.toLowerCase().startsWith(`https://github.com/${ORG}/${repo}`.toLowerCase());
  const edit = all.find((a) => a.text.toLowerCase() === EDIT_LABEL.toLowerCase());
  const old = all.find((a) => a.text.toLowerCase() === OLD_EDIT_LABEL.toLowerCase());
  return {
    ffc,
    edit: Boolean(edit),
    oldLabel: !edit && Boolean(old),
    wrongTarget: Boolean((edit || old) && !toRepo(edit || old)),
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
  if (/awaiting information/i.test(textOf(withoutScripts(html))))
    faults.push('shows template placeholder text');
  const foot = footerLinks(html, repo);
  if (!foot.ffc || !(foot.edit || foot.oldLabel)) faults.push('lacks the footer links');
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
  return { block, look, cname: cname.trim() };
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
      why: `the default URL redirects to ${host || 'another address'}, so nobody can see the copy there. Clear the repo's Pages custom domain and public/CNAME (delete a staging record first)`,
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

/** Page paths, without files, feeds and WordPress machinery. */
export function pagePath(url, basePath) {
  const u = resolve(url, 'https://x.invalid/');
  if (!u) return null;
  let p = u.pathname;
  if (basePath && basePath !== '/') {
    if (!p.startsWith(basePath)) return null;
    p = `/${p.slice(basePath.length)}`;
  }
  if (/\/(wp-content|wp-includes|wp-admin|wp-json|_next|feed|cdn-cgi)(\/|$)/i.test(p)) return null;
  if (/\/(xmlrpc|wp-login)\.php$/i.test(p)) return null;
  if (/\.[a-z0-9]{2,5}$/i.test(p) && !/\.html?$/i.test(p)) return null;
  return p.replace(/index\.html?$/i, '');
}

const sample = (list, n = 6) =>
  list.slice(0, n).join(', ') + (list.length > n ? ` and ${list.length - n} more` : '');

// --------------------------------------------------------------------------
// The check.
// --------------------------------------------------------------------------

async function get(url, { redirect = 'follow', method = 'GET', timeout = 20000 } = {}) {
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
    return { status: res.status, headers: res.headers, url: res.url, type, body };
  } catch (err) {
    return { status: 0, headers: new Headers(), url, type: '', body: '', error: String(err) };
  }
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
  const locs = [...res.body.matchAll(/<loc>\s*(?:<!\[CDATA\[)?\s*([^<\]\s]+)/gi)].map((m) =>
    decode(m[1]),
  );
  if (!/<sitemapindex/i.test(res.body))
    return locs.map((l) => {
      const u = new URL(l, root);
      // A copy's sitemap names the final domain, which has no repo folder in it.
      const final = domain && u.hostname.replace(/^www\./, '') === domain;
      return pagePath(u.href, final ? '/' : basePath);
    });
  if (depth > 1) return [];
  const out = [];
  for (const l of locs.slice(0, 15))
    out.push(...(await sitemapPaths(new URL(l, root).href, basePath, fetcher, domain, depth + 1)));
  return out;
}

export async function checkCopy({
  domain,
  repo = `FFC-EX-${domain}`,
  origin = `https://${PAGES_HOST}/${repo}/`,
  liveBase = `https://${domain}/`,
  live = true,
  readRepoFile,
  liveDelayMs = 1500,
  maxPages = 150,
  maxLivePages = 40,
}) {
  const block = [];
  const look = [];
  const notes = [];

  if (readRepoFile) {
    const [deployYml, packageJson, nextTs, nextJs, cname] = await Promise.all([
      readRepoFile('.github/workflows/deploy.yml'),
      readRepoFile('package.json'),
      readRepoFile('next.config.ts'),
      readRepoFile('next.config.js'),
      readRepoFile('public/CNAME'),
    ]);
    const r = repoFaults({ deployYml, packageJson, nextConfig: nextTs || nextJs, cname });
    block.push(...r.block);
    look.push(...r.look);
    if (r.cname) notes.push(`public/CNAME on main says ${r.cname}`);
  }

  const first = await get(origin, { redirect: 'manual' });
  const location = first.headers.get('location') || '';
  let onPages = false;
  if (location) {
    const there = await get(location);
    onPages = there.headers.has('x-github-request-id');
  }
  const start = classifyStart({ status: first.status, location, domain, onPages });
  if (start.mode === 'blocked') {
    block.push(start.why);
    return { domain, mode: start.mode, block, look, notes, pages: 0 };
  }
  const root = start.mode === 'live' ? `https://${domain}/` : origin;
  const basePath = new URL(root).pathname;
  const host = new URL(root).host;
  if (start.mode === 'live') notes.push('already switched: this checked the live domain');

  // Crawl the copy: home, sitemap, then every internal link.
  const seen = new Map();
  const queued = new Set(['/']);
  const queue = ['/'];
  const add = (p) => {
    if (p && !queued.has(p) && queued.size < maxPages) {
      queued.add(p);
      queue.push(p);
    }
  };
  (await sitemapPaths(new URL('sitemap.xml', root).href, basePath, get, domain)).forEach(add);
  const assets = new Map();
  const outside = new Set();
  const escaped = new Map();
  while (queue.length) {
    const batch = queue.splice(0, 6);
    await pool(batch, 6, async (p) => {
      const url = new URL(`.${p}`, root).href;
      const res = await get(url);
      const html = visibleMarkup(res.body);
      seen.set(p, { status: res.status, html });
      if (res.status !== 200 || !/<html/i.test(html)) return;
      const base = baseOf(html, res.url);
      for (const a of anchors(html)) {
        if (!a.href || /^(#|mailto:|tel:|sms:|javascript:)/i.test(a.href)) continue;
        const u = resolve(a.href, base);
        if (!u) continue;
        if (u.host !== host) {
          if (u.hostname.replace(/^www\./, '') !== domain) outside.add(u.host);
          continue;
        }
        if (!u.pathname.startsWith(basePath)) escaped.set(u.pathname, p);
        else add(pagePath(u.href, basePath));
      }
      for (const ref of assetRefs(html)) {
        const u = resolve(ref, base);
        if (!u || u.host !== host) continue;
        if (!u.pathname.startsWith(basePath)) escaped.set(u.pathname, p);
        else if (!assets.has(u.origin + u.pathname)) assets.set(u.origin + u.pathname, p);
      }
    });
  }
  if (queued.size >= maxPages) look.push(`stopped at ${maxPages} pages; the rest were not read`);

  // Assets, then what the stylesheets themselves ask for.
  const missing = [];
  await pool([...assets.keys()], 8, async (url) => {
    const css = /\.css$/i.test(url);
    const res = await get(url, { method: css ? 'GET' : 'HEAD' });
    if (res.status !== 200) {
      missing.push(new URL(url).pathname);
      return;
    }
    if (!css) return;
    const inner = [];
    for (const ref of cssRefs(res.body)) {
      const u = resolve(ref, url);
      if (!u || u.host !== host) continue;
      if (!u.pathname.startsWith(basePath)) escaped.set(u.pathname, new URL(url).pathname);
      else if (!assets.has(u.origin + u.pathname)) {
        assets.set(u.origin + u.pathname, url);
        inner.push(u.origin + u.pathname);
      }
    }
    await pool(inner, 4, async (i) => {
      if ((await get(i, { method: 'HEAD' })).status !== 200) missing.push(new URL(i).pathname);
    });
  });

  const pages = [...seen].filter(([, v]) => v.status === 200 && /<html/i.test(v.html));
  const home = seen.get('/')?.html || '';
  const dead = [...seen].filter(([, v]) => v.status !== 200).map(([p]) => p);
  if (dead.length) block.push(`${dead.length} linked pages do not open: ${sample(dead)}`);
  if (missing.length)
    block.push(
      `${missing.length} files the pages ask for are missing: ${sample([...new Set(missing)])}`,
    );
  if (escaped.size)
    block.push(
      `${escaped.size} addresses leave the repo's folder, so they work only at a domain root: ${sample([...escaped.keys()])}`,
    );

  const on = (test) => pages.filter(([, v]) => test(v.html)).map(([p]) => p);
  const locked = on((h) => LOCKOUT.test(textOf(withoutScripts(h)).slice(0, 1500)));
  if (locked.length)
    block.push(
      `${locked.length} pages are a saved lockout or "checking your browser" screen: ${sample(locked)}`,
    );
  const homeText = textOf(withoutScripts(home));
  const clones = on((h) => textOf(withoutScripts(h)) === homeText).filter((p) => p !== '/');
  if (homeText.length > 200 && clones.length)
    block.push(`${clones.length} pages are the home page again: ${sample(clones)}`);

  const foot = pages.map(([p, v]) => [p, footerLinks(v.html, repo)]);
  const list = (f) => foot.filter(([, v]) => f(v)).map(([p]) => p);
  const noFfc = list((v) => !v.ffc);
  const noEdit = list((v) => !v.edit && !v.oldLabel);
  const old = list((v) => v.oldLabel);
  const wrong = list((v) => v.wrongTarget);
  if (noFfc.length)
    block.push(`${noFfc.length} pages lack the Free For Charity link: ${sample(noFfc)}`);
  if (noEdit.length)
    block.push(`${noEdit.length} pages lack the "${EDIT_LABEL}" link: ${sample(noEdit)}`);
  if (old.length)
    look.push(`${old.length} pages use the old label "${OLD_EDIT_LABEL}": ${sample(old)}`);
  if (wrong.length)
    block.push(`${wrong.length} pages send the edit link to a different repository`);

  const forms = [];
  for (const [p, v] of pages) for (const f of deadForms(v.html, domain)) forms.push(`${p} (${f})`);
  if (forms.length) block.push(`${forms.length} forms still need the old server: ${sample(forms)}`);

  const lazy = pages.map(([p, v]) => [p, lazyPlaceholders(v.html)]).filter(([, n]) => n);
  if (lazy.length)
    look.push(
      `${lazy.reduce((s, [, n]) => s + n, 0)} pictures or embeds wait for a lazy-load script on ${lazy.length} pages: ${sample(lazy.map(([p]) => p))}`,
    );
  if (domain !== 'freeforcharity.org') {
    const gtm = on((h) => h.includes(FFC_GTM));
    if (gtm.length) block.push(`${gtm.length} pages load Free For Charity's own analytics ID`);
  }
  const waiting = on((h) => /awaiting information/i.test(textOf(withoutScripts(h))));
  if (waiting.length)
    look.push(`${waiting.length} pages say "Awaiting information": ${sample(waiting)}`);

  // A made-up address, one folder deep and three folders deep.
  for (const p of ['ffc-check-no-such-page/', 'ffc-check/no/such-page/']) {
    const res = await get(new URL(p, root).href);
    const html = visibleMarkup(res.body);
    const faults = notFoundFaults({ status: res.status, html, homeHtml: home, repo });
    const base = baseOf(html, res.url);
    const refs = assetRefs(html)
      .map((r) => resolve(r, base))
      .filter((u) => u && u.host === host);
    let bad = 0;
    await pool([...new Set(refs.map((u) => u.origin + u.pathname))], 6, async (u) => {
      if ((await get(u, { method: 'HEAD' })).status !== 200) bad += 1;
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
      const m = /^mailto:[^@?]*@([^?&]+)/i.exec(a.href);
      if (m) mail.add(m[1].trim().toLowerCase());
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
  if (mail.size) notes.push(`confirm a mailbox exists and is read at: ${sample([...mail], 8)}`);

  // The live site, gently: one page at a time, and stop at the first refusal.
  if (live && start.mode === 'default') {
    const pause = () => new Promise((r) => setTimeout(r, liveDelayMs));
    const slow = async (u) => {
      const r = await get(u);
      await pause();
      return r;
    };
    const liveHome = await slow(liveBase);
    if (liveHome.status !== 200 || LOCKOUT.test(textOf(liveHome.body).slice(0, 1500))) {
      look.push(
        `the live site did not open for this check (${liveHome.status || 'no answer'}); pages were not compared`,
      );
    } else {
      const want = new Set(['/']);
      for (const s of ['wp-sitemap.xml', 'sitemap_index.xml', 'sitemap.xml']) {
        const found = (await sitemapPaths(new URL(s, liveBase).href, '/', slow)).filter(Boolean);
        found.forEach((p) => want.add(p));
        if (found.length) break;
      }
      for (const a of anchors(visibleMarkup(liveHome.body))) {
        const u = resolve(a.href, liveBase);
        if (u && u.hostname.replace(/^www\./, '') === domain && !u.search) {
          const p = pagePath(u.href, '/');
          if (p) want.add(p);
        }
      }
      const norm = (p) => decodeURIComponent(p).replace(/\/?$/, '/').toLowerCase();
      const have = new Set(pages.map(([p]) => norm(p)));
      const gone = [];
      for (const p of want) {
        if (have.has(norm(p))) continue;
        const r = await get(new URL(`.${p}`, root).href);
        if (r.status === 200) {
          have.add(norm(p));
          look.push(`${p} opens on the copy but nothing links to it`);
        } else gone.push(p);
      }
      if (gone.length)
        block.push(`${gone.length} live pages are not on the copy: ${sample(gone, 10)}`);
      let compared = 0;
      for (const p of want) {
        if (compared >= maxLivePages) {
          look.push(`compared ${maxLivePages} of ${want.size} live pages; the rest were not read`);
          break;
        }
        const mine = pages.find(([q]) => norm(q) === norm(p));
        if (!mine) continue;
        const r = p === '/' ? liveHome : await slow(new URL(p.replace(/^\//, ''), liveBase).href);
        if ([403, 429, 503].includes(r.status)) {
          look.push(`the live site began refusing after ${compared} pages; stopped reading it`);
          break;
        }
        if (r.status !== 200) {
          look.push(`${p} answers ${r.status} on the live site`);
          continue;
        }
        compared += 1;
        const diff = pageDiff(visibleMarkup(r.body), mine[1].html);
        if (diff.length) look.push(`${p}: ${diff.join('; ')}`);
      }
      notes.push(`compared ${compared} pages with the live site by counting, not by looking`);
    }
  }
  return { domain, mode: start.mode, block, look, notes, pages: pages.length };
}

export function report(r) {
  const head = r.block.length
    ? `BROKEN: ${r.block.length} fault${r.block.length === 1 ? '' : 's'} a script can see`
    : 'Nothing a script can find. NOT a match: do the side-by-side';
  const sec = (title, items) =>
    items.length ? `\n**${title}**\n\n${items.map((i) => `- ${i}`).join('\n')}\n` : '';
  return (
    `### ${r.domain}: ${head}\n\n${r.pages} pages of the copy read.\n` +
    sec('Fix', r.block) +
    sec('Look at', r.look) +
    sec('For the side-by-side', r.notes)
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
  const serve = async (files, { redirect } = {}) => {
    const server = createServer((req, res) => {
      const p = req.url.split('?')[0];
      if (redirect) {
        res.writeHead(301, { location: redirect });
        return res.end();
      }
      const key = p.startsWith(`/${repo}/`) ? p.slice(repo.length + 1) : null;
      const hit = key !== null && files[key] !== undefined;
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
  await run(
    'serve -s style fallback: every address is the home page',
    { ...good, '/about/': undefined, '/give/': undefined, fallback: good['/'] },
    /home page again|answers 200, not 404/,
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
    /lack the Free For Charity link: \/about\/[\s\S]*lack the "How to edit this site" link/,
  );
  await run(
    'the old footer label is reported, not blocked',
    Object.fromEntries(
      Object.entries(good).map(([k, v]) => [k, v.replaceAll(EDIT_LABEL, OLD_EDIT_LABEL)]),
    ),
    null,
    { look: /old label/ },
  );
  await run(
    'the edit link points at another repository',
    { ...good, '/about/': good['/about/'].replace(repo, 'FFC-IN-Template') },
    /different repository/,
  );
  await run(
    'a template "not found" page',
    { ...good, 404: page('<p>Awaiting information</p>', { menu: '', footer: '' }) },
    /not found" page.*menu; shows template placeholder text; lacks the footer links/,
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

  // Against a "live" site: a missing page, and a page that lost its video.
  const liveSite = await serve({
    '/': page('<h1>Welcome</h1><iframe src="https://www.youtube.com/embed/x"></iframe>'),
    '/wp-sitemap.xml': '',
    404: 'no',
  });
  const liveBase = liveSite.origin;
  const site = await serve(good);
  const r = await checkCopy({
    domain: '127.0.0.1',
    repo,
    origin: site.origin,
    liveBase,
    liveDelayMs: 0,
  });
  liveSite.server.close();
  site.server.close();
  assert.match(r.look.join('\n'), /videos and embeds 1 live, 0 on the copy/);
  console.log('PASS a video that is gone from the copy is reported');
  cases += 1;

  const out = report({ domain: 'x.org', pages: 1, block: [], look: [], notes: [] });
  assert.match(out, /NOT a match/);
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
  const domains = arg('domain')
    .split(',')
    .map((d) => d.trim().toLowerCase())
    .filter(Boolean);
  if (!domains.length || domains.some((d) => !/^[a-z0-9.-]+\.[a-z]{2,}$/.test(d))) {
    console.error('Usage: --domain=<domain>[,<domain>] [--origin=url] [--repo=name] [--no-live]');
    process.exit(2);
  }
  if (domains.length > 1 && (arg('origin') || arg('repo'))) {
    console.error('--origin and --repo need a single domain');
    process.exit(2);
  }
  let failed = false;
  for (const domain of domains) {
    // The repository's real name: some hold capitals, and Pages paths are case-sensitive.
    let repo = arg('repo');
    if (!repo) {
      const token = process.env.GITHUB_TOKEN || process.env.GH_TOKEN;
      const res = await fetch(`https://api.github.com/repos/${ORG}/FFC-EX-${domain}`, {
        headers: {
          'User-Agent': 'ffc-site-copy-check',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
      }).catch(() => null);
      repo = (res?.ok && (await res.json()).name) || `FFC-EX-${domain}`;
    }
    const readRepoFile = async (file) => {
      const res = await get(`https://raw.githubusercontent.com/${ORG}/${repo}/HEAD/${file}`);
      return res.status === 200 ? res.body : '';
    };
    const result = await checkCopy({
      domain,
      repo,
      origin: arg('origin') || undefined,
      live: !process.argv.includes('--no-live'),
      readRepoFile,
    });
    const text = report(result);
    console.log(text);
    if (process.env.GITHUB_STEP_SUMMARY)
      appendFileSync(process.env.GITHUB_STEP_SUMMARY, `${text}\n`);
    failed ||= result.block.length > 0;
  }
  process.exit(failed ? 1 : 0);
}

if (import.meta.url === pathToFileURL(process.argv[1] || '').href)
  main().catch((err) => {
    console.error(err);
    process.exit(2);
  });
