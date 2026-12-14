'use strict';
/*
 * Fleet SEO audit (workflow 758). Read-only: fetches each site's public pages the way a search
 * engine does and reports on-page and crawlability problems. No API, no credential.
 *
 * Checks per site:
 *   - the home page answers 200 over https, and http redirects to https
 *   - robots.txt does not block the whole site, and names (or the site serves) a sitemap
 *   - each sampled page (home + up to N same-host sitemap URLs): title, meta description,
 *     exactly one h1, canonical, no noindex, <html lang>, viewport, image alt text,
 *     structured data (JSON-LD), og:image
 *   - duplicate titles across the sampled pages
 *
 * A site that could not be fetched is reported as UNREACHABLE, never as clean: an audit that could
 * not look must not read as an audit that found nothing.
 *
 * CLI:
 *   node scripts/fleet-seo-audit-lib.js audit <domain> [maxPages]   -> one JSON line on stdout
 *   node scripts/fleet-seo-audit-lib.js report <entries.jsonl> [runUrl] -> markdown on stdout
 */

const USER_AGENT =
  'FFC-SEO-Audit/1.0 (+https://github.com/FreeForCharity/FFC-Cloudflare-Automation)';
const DOMAIN_RE = /^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/;

const SEVERITY_ORDER = { error: 0, warning: 1, notice: 2 };

// Thresholds follow the common guidance search engines publish: titles are cut at ~60 characters
// and descriptions at ~160 in results; very short ones rarely describe the page.
const LIMITS = { titleMin: 10, titleMax: 60, descMin: 50, descMax: 160 };

function isValidDomain(d) {
  return typeof d === 'string' && DOMAIN_RE.test(d);
}

/** FFC-EX-<domain> -> <domain>, lower-cased; null when the name carries no usable domain. */
function domainFromRepo(name) {
  const m = /^FFC-EX-(.+)$/i.exec(String(name || ''));
  if (!m) return null;
  const d = m[1].toLowerCase();
  return isValidDomain(d) ? d : null;
}

function decodeEntities(s) {
  return String(s)
    .replace(/&amp;/g, '&')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#39;|&apos;/g, "'")
    .replace(/&nbsp;/g, ' ')
    .replace(/&#(\d+);/g, (_, n) => String.fromCodePoint(Number(n)));
}

function clean(s) {
  return decodeEntities(String(s).replace(/<[^>]*>/g, ''))
    .replace(/\s+/g, ' ')
    .trim();
}

/** Attributes of one tag as a lower-cased-key map. */
function attrs(tag) {
  const out = {};
  const re = /([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*(?:=\s*("([^"]*)"|'([^']*)'|([^\s"'>]+)))?/g;
  const inner = tag.replace(/^<\s*[a-zA-Z0-9-]+/, '').replace(/\/?>$/, '');
  let m;
  while ((m = re.exec(inner))) {
    const v = m[3] !== undefined ? m[3] : m[4] !== undefined ? m[4] : m[5];
    out[m[1].toLowerCase()] = v === undefined ? '' : decodeEntities(v);
  }
  return out;
}

function tags(html, name) {
  const re = new RegExp(`<${name}\\b[^>]*>`, 'gi');
  return html.match(re) || [];
}

function metaContent(html, key, value) {
  for (const t of tags(html, 'meta')) {
    const a = attrs(t);
    if ((a[key] || '').toLowerCase() === value) return a.content === undefined ? '' : a.content;
  }
  return null;
}

/** On-page signals for one HTML document. Pure. */
function checkPage(html, url) {
  // Comments and scripts can carry tags that are not part of the page.
  const body = String(html || '').replace(/<!--[\s\S]*?-->/g, '');
  const noScript = body.replace(/<script\b[\s\S]*?<\/script>/gi, '');

  const titleM = /<title\b[^>]*>([\s\S]*?)<\/title>/i.exec(noScript);
  const title = titleM ? clean(titleM[1]) : null;
  const description = metaContent(noScript, 'name', 'description');
  const robots = (metaContent(noScript, 'name', 'robots') || '').toLowerCase();
  const viewport = metaContent(noScript, 'name', 'viewport');
  const ogImage = metaContent(noScript, 'property', 'og:image');

  let canonical = null;
  for (const t of tags(noScript, 'link')) {
    const a = attrs(t);
    if ((a.rel || '').toLowerCase().split(/\s+/).includes('canonical')) {
      canonical = a.href || '';
      break;
    }
  }

  const htmlTag = tags(noScript, 'html')[0];
  const lang = htmlTag ? attrs(htmlTag).lang || null : null;
  const h1Count = (noScript.match(/<h1\b/gi) || []).length;

  const imgs = tags(noScript, 'img');
  let imgMissingAlt = 0;
  for (const t of imgs) {
    const a = attrs(t);
    // alt="" is correct for decorative images; only a missing attribute is a finding.
    if (a.alt === undefined && (a.role || '').toLowerCase() !== 'presentation') imgMissingAlt++;
  }

  const jsonLdTypes = [];
  const ldRe = /<script\b[^>]*type\s*=\s*["']application\/ld\+json["'][^>]*>([\s\S]*?)<\/script>/gi;
  let ld;
  let jsonLdInvalid = 0;
  while ((ld = ldRe.exec(body))) {
    try {
      const data = JSON.parse(ld[1]);
      const items = Array.isArray(data) ? data : data['@graph'] ? data['@graph'] : [data];
      for (const it of items) {
        const t = it && it['@type'];
        if (t) jsonLdTypes.push(...(Array.isArray(t) ? t : [t]));
      }
    } catch {
      jsonLdInvalid++;
    }
  }

  const signals = {
    url,
    title,
    titleLength: title ? title.length : 0,
    description,
    descriptionLength: description ? description.trim().length : 0,
    h1Count,
    canonical,
    noindex: /\bnoindex\b/.test(robots),
    lang,
    viewport: viewport !== null,
    ogImage: !!ogImage,
    images: imgs.length,
    imgMissingAlt,
    jsonLdTypes: [...new Set(jsonLdTypes)],
    jsonLdInvalid,
  };
  return { signals, findings: pageFindings(signals) };
}

function f(severity, code, message, url) {
  return url ? { severity, code, message, url } : { severity, code, message };
}

function pageFindings(s) {
  const out = [];
  const u = s.url;
  if (s.noindex)
    out.push(
      f('error', 'noindex', 'Page tells search engines not to index it (meta robots noindex)', u),
    );
  if (!s.title) out.push(f('error', 'title-missing', 'No <title>', u));
  else if (s.titleLength < LIMITS.titleMin)
    out.push(
      f(
        'warning',
        'title-short',
        `Title is ${s.titleLength} characters (aim for ${LIMITS.titleMin}-${LIMITS.titleMax})`,
        u,
      ),
    );
  else if (s.titleLength > LIMITS.titleMax)
    out.push(
      f(
        'warning',
        'title-long',
        `Title is ${s.titleLength} characters and will be cut off in results (aim for at most ${LIMITS.titleMax})`,
        u,
      ),
    );
  if (s.description === null || s.descriptionLength === 0)
    out.push(f('warning', 'description-missing', 'No meta description', u));
  else if (s.descriptionLength < LIMITS.descMin)
    out.push(
      f(
        'notice',
        'description-short',
        `Meta description is ${s.descriptionLength} characters (aim for ${LIMITS.descMin}-${LIMITS.descMax})`,
        u,
      ),
    );
  else if (s.descriptionLength > LIMITS.descMax)
    out.push(
      f(
        'notice',
        'description-long',
        `Meta description is ${s.descriptionLength} characters (aim for at most ${LIMITS.descMax})`,
        u,
      ),
    );
  if (s.h1Count === 0) out.push(f('warning', 'h1-missing', 'No <h1> heading', u));
  else if (s.h1Count > 1)
    out.push(f('notice', 'h1-multiple', `${s.h1Count} <h1> headings (one is clearer)`, u));
  if (s.canonical === null || s.canonical === '')
    out.push(f('warning', 'canonical-missing', 'No canonical link', u));
  if (!s.lang) out.push(f('warning', 'lang-missing', 'No lang attribute on <html>', u));
  if (!s.viewport)
    out.push(
      f('warning', 'viewport-missing', 'No viewport meta tag (page may not be mobile-friendly)', u),
    );
  if (s.imgMissingAlt > 0)
    out.push(
      f(
        'warning',
        'img-alt-missing',
        `${s.imgMissingAlt} of ${s.images} images have no alt attribute`,
        u,
      ),
    );
  if (s.jsonLdInvalid > 0)
    out.push(f('warning', 'jsonld-invalid', `${s.jsonLdInvalid} JSON-LD block(s) do not parse`, u));
  if (s.jsonLdTypes.length === 0)
    out.push(
      f('notice', 'jsonld-missing', 'No structured data (JSON-LD), e.g. Organization or NGO', u),
    );
  if (!s.ogImage)
    out.push(
      f('notice', 'og-image-missing', 'No og:image (link previews will have no picture)', u),
    );
  return out;
}

/** robots.txt -> { blocksAll, sitemaps }. blocksAll = a `User-agent: *` group with `Disallow: /`. */
function checkRobots(text) {
  const lines = String(text || '')
    .split(/\r?\n/)
    .map((l) => l.replace(/#.*/, '').trim());
  const sitemaps = [];
  let groupAgents = [];
  let inRules = false;
  let blocksAll = false;
  for (const line of lines) {
    if (!line) continue;
    const m = /^([a-zA-Z-]+)\s*:\s*(.*)$/.exec(line);
    if (!m) continue;
    const key = m[1].toLowerCase();
    const val = m[2].trim();
    if (key === 'sitemap') {
      if (val) sitemaps.push(val);
      continue;
    }
    if (key === 'user-agent') {
      if (inRules) groupAgents = [];
      inRules = false;
      groupAgents.push(val.toLowerCase());
      continue;
    }
    inRules = true;
    if (key === 'disallow' && val === '/' && groupAgents.includes('*')) blocksAll = true;
  }
  return { blocksAll, sitemaps };
}

/** Sitemap XML -> { kind: 'urlset'|'index'|'unknown', locs }. */
function parseSitemap(xml) {
  const s = String(xml || '');
  const locs = [];
  const re = /<loc>\s*([\s\S]*?)\s*<\/loc>/gi;
  let m;
  while ((m = re.exec(s))) locs.push(decodeEntities(m[1].trim()));
  const kind = /<sitemapindex\b/i.test(s) ? 'index' : /<urlset\b/i.test(s) ? 'urlset' : 'unknown';
  return { kind, locs };
}

function hostOf(u) {
  try {
    return new URL(u).hostname.toLowerCase().replace(/^www\./, '');
  } catch {
    return null;
  }
}

async function fetchText(fetchFn, url, opts = {}) {
  try {
    const res = await fetchFn(url, {
      redirect: opts.redirect || 'follow',
      headers: { 'user-agent': USER_AGENT, accept: opts.accept || 'text/html,*/*' },
      signal: AbortSignal.timeout(opts.timeoutMs || 20000),
    });
    const text = opts.noBody ? '' : await res.text();
    return {
      ok: res.ok,
      status: res.status,
      url: res.url || url,
      location: res.headers && res.headers.get ? res.headers.get('location') : null,
      contentType: res.headers && res.headers.get ? res.headers.get('content-type') || '' : '',
      text,
    };
  } catch (e) {
    return { ok: false, status: 0, url, error: String((e && e.message) || e) };
  }
}

/**
 * Audit one site. `fetchFn` is injected so tests can run without a network.
 * Returns { domain, reachable, pagesChecked, findings, pages, error? }.
 */
async function auditSite(domain, fetchFn = globalThis.fetch, { maxPages = 10 } = {}) {
  const findings = [];
  const pages = [];
  const base = `https://${domain}`;

  const home = await fetchText(fetchFn, `${base}/`);
  if (!home.ok) {
    return {
      domain,
      reachable: false,
      pagesChecked: 0,
      error: home.error || `HTTP ${home.status}`,
      findings: [
        f(
          'error',
          'unreachable',
          `Home page did not load over https (${home.error || `HTTP ${home.status}`})`,
          `${base}/`,
        ),
      ],
      pages,
    };
  }

  const http = await fetchText(fetchFn, `http://${domain}/`, { redirect: 'manual', noBody: true });
  if (http.status >= 300 && http.status < 400) {
    if (!/^https:/i.test(http.location || ''))
      findings.push(
        f(
          'warning',
          'http-no-https-redirect',
          `http:// redirects to ${http.location || '(no location)'} instead of https`,
        ),
      );
  } else if (http.status === 200) {
    findings.push(
      f(
        'warning',
        'http-no-https-redirect',
        'http:// serves the page instead of redirecting to https',
      ),
    );
  }

  const robots = await fetchText(fetchFn, `${base}/robots.txt`, { accept: 'text/plain,*/*' });
  let robotsInfo = { blocksAll: false, sitemaps: [] };
  if (robots.ok && !/text\/html/i.test(robots.contentType)) {
    robotsInfo = checkRobots(robots.text);
    if (robotsInfo.blocksAll)
      findings.push(
        f(
          'error',
          'robots-blocks-all',
          'robots.txt blocks all crawlers from the whole site (Disallow: /)',
        ),
      );
  } else {
    findings.push(f('notice', 'robots-missing', 'No robots.txt'));
  }

  // Sitemap: what robots.txt names first, then the conventional path. Follow one index level.
  const candidates = [...robotsInfo.sitemaps, `${base}/sitemap.xml`];
  let sitemapUrls = [];
  let sitemapFound = null;
  for (const c of candidates) {
    const r = await fetchText(fetchFn, c, { accept: 'application/xml,text/xml,*/*' });
    if (!r.ok) continue;
    const p = parseSitemap(r.text);
    if (p.kind === 'unknown') continue;
    sitemapFound = c;
    if (p.kind === 'index') {
      for (const child of p.locs.slice(0, 5)) {
        const cr = await fetchText(fetchFn, child, { accept: 'application/xml,text/xml,*/*' });
        if (cr.ok) sitemapUrls.push(...parseSitemap(cr.text).locs);
      }
    } else {
      sitemapUrls = p.locs;
    }
    break;
  }
  if (!sitemapFound)
    findings.push(
      f(
        'error',
        'sitemap-missing',
        'No sitemap found (robots.txt names none and /sitemap.xml is missing)',
      ),
    );
  else if (sitemapUrls.length === 0)
    findings.push(f('warning', 'sitemap-empty', `Sitemap ${sitemapFound} lists no pages`));
  else {
    const foreign = sitemapUrls.filter((u) => hostOf(u) !== domain.replace(/^www\./, ''));
    if (foreign.length)
      findings.push(
        f(
          'warning',
          'sitemap-foreign-host',
          `${foreign.length} sitemap URL(s) point at another host, e.g. ${foreign[0]}`,
        ),
      );
  }

  const homeCheck = checkPage(home.text, home.url);
  pages.push(homeCheck.signals);
  findings.push(...homeCheck.findings);

  const seen = new Set([normalizeUrl(home.url), normalizeUrl(`${base}/`)]);
  const sample = [];
  for (const u of sitemapUrls) {
    if (sample.length >= maxPages) break;
    if (hostOf(u) !== domain.replace(/^www\./, '')) continue;
    const n = normalizeUrl(u);
    if (seen.has(n)) continue;
    seen.add(n);
    sample.push(u);
  }
  for (const u of sample) {
    const r = await fetchText(fetchFn, u);
    if (!r.ok) {
      findings.push(
        f(
          'error',
          'sitemap-url-broken',
          `Sitemap lists a page that does not load (${r.error || `HTTP ${r.status}`})`,
          u,
        ),
      );
      continue;
    }
    const c = checkPage(r.text, r.url);
    pages.push(c.signals);
    findings.push(...c.findings);
  }

  const byTitle = new Map();
  for (const p of pages) {
    if (!p.title) continue;
    byTitle.set(p.title, (byTitle.get(p.title) || 0) + 1);
  }
  for (const [title, n] of byTitle) {
    if (n > 1)
      findings.push(f('warning', 'title-duplicate', `${n} pages share the title "${title}"`));
  }

  return {
    domain,
    reachable: true,
    pagesChecked: pages.length,
    sitemap: sitemapFound,
    sitemapUrlCount: sitemapUrls.length,
    findings: sortFindings(findings),
    pages,
  };
}

function normalizeUrl(u) {
  try {
    const x = new URL(u);
    x.hash = '';
    let p = x.pathname.replace(/\/index\.html?$/i, '/');
    if (p.length > 1) p = p.replace(/\/$/, '');
    return `${x.hostname.toLowerCase().replace(/^www\./, '')}${p}${x.search}`;
  } catch {
    return u;
  }
}

function sortFindings(list) {
  return [...list].sort(
    (a, b) =>
      SEVERITY_ORDER[a.severity] - SEVERITY_ORDER[b.severity] || a.code.localeCompare(b.code),
  );
}

function counts(findings) {
  const c = { error: 0, warning: 0, notice: 0 };
  for (const x of findings) c[x.severity]++;
  return c;
}

/** Ranks sites worst first and tallies the fleet. Pure. */
function summarize(results) {
  const sites = results.map((r) => ({ ...r, counts: counts(r.findings || []) }));
  sites.sort(
    (a, b) =>
      b.counts.error - a.counts.error ||
      b.counts.warning - a.counts.warning ||
      a.domain.localeCompare(b.domain),
  );
  const byCode = {};
  for (const s of sites) {
    for (const code of new Set((s.findings || []).map((x) => x.code)))
      byCode[code] = (byCode[code] || 0) + 1;
  }
  return {
    total: sites.length,
    unreachable: sites.filter((s) => !s.reachable).map((s) => s.domain),
    withErrors: sites.filter((s) => s.reachable && s.counts.error > 0).length,
    clean: sites.filter((s) => s.reachable && s.counts.error === 0 && s.counts.warning === 0)
      .length,
    sitesByCode: Object.entries(byCode).sort((a, b) => b[1] - a[1]),
    sites,
  };
}

function renderMarkdown(results, runUrl, nowIso) {
  const s = summarize(results);
  const lines = [];
  lines.push('# Fleet SEO audit');
  lines.push('');
  lines.push(
    `${s.total} sites checked${nowIso ? ` on ${nowIso.slice(0, 10)}` : ''}${runUrl ? ` ([run](${runUrl}))` : ''}. ` +
      `${s.withErrors} have errors, ${s.clean} are clean, ${s.unreachable.length} could not be reached.`,
  );
  lines.push('');
  if (s.unreachable.length) {
    lines.push(
      `**Not checked (unreachable, so not counted as clean):** ${s.unreachable.join(', ')}`,
    );
    lines.push('');
  }
  lines.push('## Most common problems');
  lines.push('');
  lines.push('| Problem | Sites |');
  lines.push('| --- | --- |');
  for (const [code, n] of s.sitesByCode.slice(0, 15)) lines.push(`| \`${code}\` | ${n} |`);
  lines.push('');
  lines.push('## Sites, worst first');
  lines.push('');
  lines.push('| Site | Errors | Warnings | Notices | Pages checked | Top issues |');
  lines.push('| --- | --- | --- | --- | --- | --- |');
  for (const site of s.sites) {
    const top = [
      ...new Set((site.findings || []).filter((x) => x.severity !== 'notice').map((x) => x.code)),
    ]
      .slice(0, 4)
      .join(', ');
    lines.push(
      `| ${site.domain} | ${site.counts.error} | ${site.counts.warning} | ${site.counts.notice} | ${site.pagesChecked || 0} | ${top || (site.reachable ? '—' : 'unreachable')} |`,
    );
  }
  lines.push('');
  lines.push('Per-page detail is in the `fleet-seo-audit` artifact (`entries.jsonl`).');
  return lines.join('\n') + '\n';
}

module.exports = {
  USER_AGENT,
  LIMITS,
  isValidDomain,
  domainFromRepo,
  checkPage,
  checkRobots,
  parseSitemap,
  auditSite,
  summarize,
  renderMarkdown,
  normalizeUrl,
};

if (require.main === module) {
  const [cmd, a1, a2] = process.argv.slice(2);
  if (cmd === 'audit') {
    if (!isValidDomain(a1)) {
      console.error(`Invalid domain: ${a1}`);
      process.exit(2);
    }
    const max = Math.max(0, Math.min(50, parseInt(a2 || '10', 10) || 0));
    auditSite(a1, globalThis.fetch, { maxPages: max }).then(
      (r) => process.stdout.write(JSON.stringify(r) + '\n'),
      (e) => {
        process.stdout.write(
          JSON.stringify({
            domain: a1,
            reachable: false,
            pagesChecked: 0,
            error: String(e),
            findings: [f('error', 'unreachable', `Audit crashed: ${e}`)],
            pages: [],
          }) + '\n',
        );
      },
    );
  } else if (cmd === 'report') {
    const fs = require('fs');
    const entries = fs
      .readFileSync(a1, 'utf8')
      .split('\n')
      .filter((l) => l.trim())
      .map((l) => JSON.parse(l));
    process.stdout.write(renderMarkdown(entries, a2 || '', new Date().toISOString()));
  } else {
    console.error(
      'usage: fleet-seo-audit-lib.js audit <domain> [maxPages] | report <entries.jsonl> [runUrl]',
    );
    process.exit(2);
  }
}
