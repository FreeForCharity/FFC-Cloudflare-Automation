'use strict';
/*
 * Search Console performance report (workflow 507). Read-only.
 *
 * For every Search Console property the FFC admin can see (or the domains asked for), reports
 * clicks, impressions, CTR and average position over the window, the top queries and pages, and
 * each submitted sitemap's status. With a fleet domain list it also names the FFC sites that have
 * NO Search Console property, which is the first SEO gap to close: without one, Google's view of
 * the site is invisible to us.
 *
 * Auth: domain-wide delegation. The ffc-workspace-admin service account (key from Key Vault)
 * impersonates a Workspace admin with the `webmasters` scope, as 501's gsc-smoke and 506 do. Only
 * GET calls and searchAnalytics.query (a POST that reads) are made; nothing is added, submitted
 * or deleted.
 *
 * A property whose reads failed is reported as an error, never as a site with zero clicks.
 *
 * CLI:
 *   node scripts/google-search-console-report.js --key <sa.json> --subject <admin@...>
 *        [--domains a.org,b.org] [--fleet <domains.txt>] [--days 28]
 *        [--include-queries true] [--out report.json] [--md report.md]
 */

const API = 'https://searchconsole.googleapis.com/webmasters/v3';
const SCOPE = 'https://www.googleapis.com/auth/webmasters';

function b64url(buf) {
  return Buffer.from(buf)
    .toString('base64')
    .replace(/=+$/, '')
    .replace(/\+/g, '-')
    .replace(/\//g, '_');
}

/** Signed JWT assertion for the DWD token exchange. Pure apart from crypto. */
function buildAssertion(key, subject, scope, nowSec) {
  const crypto = require('crypto');
  const header = { alg: 'RS256', typ: 'JWT', kid: key.private_key_id };
  const claims = {
    iss: key.client_email,
    sub: subject,
    scope,
    aud: key.token_uri,
    iat: nowSec,
    exp: nowSec + 3600,
  };
  const input = `${b64url(JSON.stringify(header))}.${b64url(JSON.stringify(claims))}`;
  const sig = crypto.createSign('RSA-SHA256').update(input).sign(key.private_key);
  return `${input}.${b64url(sig)}`;
}

async function getToken(fetchFn, key, subject, nowSec = Math.floor(Date.now() / 1000)) {
  const assertion = buildAssertion(key, subject, SCOPE, nowSec);
  const res = await fetchFn(key.token_uri, {
    method: 'POST',
    headers: { 'content-type': 'application/x-www-form-urlencoded' },
    body: new URLSearchParams({
      grant_type: 'urn:ietf:params:oauth:grant-type:jwt-bearer',
      assertion,
    }).toString(),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok || !data.access_token)
    throw new Error(
      `DWD token exchange failed (HTTP ${res.status}): ${data.error || 'no access_token'}`,
    );
  if (process.env.GITHUB_ACTIONS === 'true') console.log(`::add-mask::${data.access_token}`);
  return data.access_token;
}

async function api(fetchFn, token, path, body) {
  const res = await fetchFn(`${API}${path}`, {
    method: body ? 'POST' : 'GET',
    headers: {
      authorization: `Bearer ${token}`,
      ...(body ? { 'content-type': 'application/json' } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  const text = await res.text();
  if (!res.ok) throw new Error(`HTTP ${res.status} on ${path}: ${text.slice(0, 200)}`);
  return text ? JSON.parse(text) : {};
}

/** 'sc-domain:a.org' or 'https://www.a.org/' -> 'a.org'. */
function domainOfProperty(siteUrl) {
  const s = String(siteUrl || '');
  if (s.startsWith('sc-domain:')) return s.slice('sc-domain:'.length).toLowerCase();
  try {
    return new URL(s).hostname.toLowerCase().replace(/^www\./, '');
  } catch {
    return null;
  }
}

/** Search Console data lags ~2-3 days; end the window 3 days back so the totals are settled. */
function dateWindow(days, now = new Date()) {
  const end = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() - 3));
  const start = new Date(end.getTime() - (days - 1) * 86400000);
  const iso = (d) => d.toISOString().slice(0, 10);
  return { startDate: iso(start), endDate: iso(end) };
}

function round(n, places) {
  const p = 10 ** places;
  return Math.round(n * p) / p;
}

function rowsOf(resp) {
  return Array.isArray(resp && resp.rows) ? resp.rows : [];
}

async function reportProperty(fetchFn, token, siteUrl, win, includeQueries = false) {
  const enc = encodeURIComponent(siteUrl);
  const out = { siteUrl, domain: domainOfProperty(siteUrl), errors: [] };
  try {
    const total = rowsOf(
      await api(fetchFn, token, `/sites/${enc}/searchAnalytics/query`, { ...win, dimensions: [] }),
    );
    const t = total[0] || { clicks: 0, impressions: 0, ctr: 0, position: 0 };
    out.totals = {
      clicks: t.clicks,
      impressions: t.impressions,
      ctr: round(t.ctr * 100, 2),
      position: round(t.position, 1),
    };
    // Search queries can carry people's names, so they are left out unless asked for: this repo
    // is public and so are its run summaries and artifacts.
    if (includeQueries) {
      const q = rowsOf(
        await api(fetchFn, token, `/sites/${enc}/searchAnalytics/query`, {
          ...win,
          dimensions: ['query'],
          rowLimit: 10,
        }),
      );
      out.topQueries = q.map((r) => ({
        query: r.keys[0],
        clicks: r.clicks,
        impressions: r.impressions,
        position: round(r.position, 1),
      }));
    }
    const p = rowsOf(
      await api(fetchFn, token, `/sites/${enc}/searchAnalytics/query`, {
        ...win,
        dimensions: ['page'],
        rowLimit: 10,
      }),
    );
    out.topPages = p.map((r) => ({
      page: r.keys[0],
      clicks: r.clicks,
      impressions: r.impressions,
      position: round(r.position, 1),
    }));
  } catch (e) {
    out.errors.push(`search analytics: ${e.message}`);
  }
  try {
    const sm = await api(fetchFn, token, `/sites/${enc}/sitemaps`);
    out.sitemaps = (sm.sitemap || []).map((s) => ({
      path: s.path,
      lastDownloaded: s.lastDownloaded || null,
      isPending: !!s.isPending,
      errors: Number(s.errors || 0),
      warnings: Number(s.warnings || 0),
    }));
  } catch (e) {
    out.errors.push(`sitemaps: ${e.message}`);
  }
  return out;
}

/**
 * Whole report. `opts.domains` limits it to those domains; `opts.fleet` (list of domains) adds
 * the "no Search Console property" section. fetchFn is injected for tests.
 */
async function buildReport(fetchFn, key, subject, opts = {}) {
  const days = opts.days || 28;
  const win = dateWindow(days, opts.now || new Date());
  const token = await getToken(fetchFn, key, subject);
  const listing = await api(fetchFn, token, '/sites');
  const entries = (listing.siteEntry || []).filter(
    (e) => e.permissionLevel !== 'siteUnverifiedUser',
  );

  const wanted =
    opts.domains && opts.domains.length ? new Set(opts.domains.map((d) => d.toLowerCase())) : null;
  const selected = entries.filter((e) => !wanted || wanted.has(domainOfProperty(e.siteUrl)));

  const properties = [];
  for (const e of selected)
    properties.push(await reportProperty(fetchFn, token, e.siteUrl, win, !!opts.includeQueries));
  properties.sort(
    (a, b) =>
      ((b.totals && b.totals.clicks) || 0) - ((a.totals && a.totals.clicks) || 0) ||
      a.siteUrl.localeCompare(b.siteUrl),
  );

  const covered = new Set(entries.map((e) => domainOfProperty(e.siteUrl)));
  const fleet = opts.fleet ? [...new Set(opts.fleet.map((d) => d.toLowerCase()))].sort() : null;
  const missing = fleet ? fleet.filter((d) => !covered.has(d)) : null;
  const notFound = wanted ? [...wanted].filter((d) => !covered.has(d)).sort() : [];

  return {
    generatedAt: (opts.now || new Date()).toISOString(),
    window: { days, ...win },
    propertiesVisible: entries.length,
    properties,
    notFound,
    fleetSize: fleet ? fleet.length : null,
    fleetMissing: missing,
  };
}

function renderMarkdown(r, runUrl) {
  const L = [];
  L.push('# Search Console performance report');
  L.push('');
  L.push(
    `Window ${r.window.startDate} to ${r.window.endDate} (${r.window.days} days)${runUrl ? `, [run](${runUrl})` : ''}. ${r.propertiesVisible} properties visible.`,
  );
  L.push('');
  if (r.fleetMissing) {
    L.push(
      `## FFC sites with no Search Console property (${r.fleetMissing.length} of ${r.fleetSize})`,
    );
    L.push('');
    L.push(
      r.fleetMissing.length ? r.fleetMissing.join(', ') : 'None. Every fleet site has a property.',
    );
    L.push('');
  }
  if (r.notFound.length) {
    L.push(`**Asked for but not in Search Console:** ${r.notFound.join(', ')}`);
    L.push('');
  }
  L.push('## Properties, most clicks first');
  L.push('');
  L.push('| Property | Clicks | Impressions | CTR % | Avg position | Sitemaps | Top page |');
  L.push('| --- | --- | --- | --- | --- | --- | --- |');
  for (const p of r.properties) {
    if (!p.totals) {
      L.push(`| ${p.siteUrl} | error | | | | | ${p.errors.join('; ').slice(0, 120)} |`);
      continue;
    }
    const sm = p.sitemaps
      ? p.sitemaps.length
        ? p.sitemaps.map((s) => (s.errors ? `${s.errors} errors` : 'ok')).join(', ')
        : 'none submitted'
      : 'unread';
    const tp = p.topPages && p.topPages[0] ? p.topPages[0].page.replace(/\|/g, '/') : '';
    L.push(
      `| ${p.siteUrl} | ${p.totals.clicks} | ${p.totals.impressions} | ${p.totals.ctr} | ${p.totals.position || '—'} | ${sm} | ${tp} |`,
    );
  }
  L.push('');
  L.push(
    'Top pages per property (and top queries, when the run asked for them) are in the `search-console-report` artifact.',
  );
  return L.join('\n') + '\n';
}

function parseArgs(argv) {
  const a = {};
  for (let i = 0; i < argv.length; i++) {
    if (argv[i].startsWith('--')) ((a[argv[i].slice(2)] = argv[i + 1]), i++);
  }
  return a;
}

module.exports = {
  buildAssertion,
  getToken,
  domainOfProperty,
  dateWindow,
  reportProperty,
  buildReport,
  renderMarkdown,
};

if (require.main === module) {
  const fs = require('fs');
  const a = parseArgs(process.argv.slice(2));
  if (!a.key || !a.subject) {
    console.error(
      'usage: --key <sa.json> --subject <admin> [--domains a,b] [--fleet file] [--days N] [--out f] [--md f]',
    );
    process.exit(2);
  }
  const days = parseInt(a.days || '28', 10);
  if (!(days >= 1 && days <= 480)) {
    console.error(`--days must be 1-480, got ${a.days}`);
    process.exit(2);
  }
  const key = JSON.parse(fs.readFileSync(a.key, 'utf8'));
  const domains = a.domains
    ? a.domains
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean)
    : null;
  const fleet = a.fleet
    ? fs
        .readFileSync(a.fleet, 'utf8')
        .split('\n')
        .map((s) => s.trim())
        .filter(Boolean)
    : null;
  const includeQueries = a['include-queries'] === 'true';
  buildReport(globalThis.fetch, key, a.subject, { days, domains, fleet, includeQueries }).then(
    (r) => {
      if (a.out) fs.writeFileSync(a.out, JSON.stringify(r, null, 2) + '\n', { encoding: 'utf8' });
      const md = renderMarkdown(r, process.env.RUN_URL || '');
      if (a.md) fs.writeFileSync(a.md, md, { encoding: 'utf8' });
      else process.stdout.write(md);
      const failed = r.properties.filter((p) => p.errors.length);
      for (const p of failed) console.log(`::warning::${p.siteUrl}: ${p.errors.join('; ')}`);
      console.log(
        `properties=${r.properties.length} failed=${failed.length}${r.fleetMissing ? ` fleetMissing=${r.fleetMissing.length}` : ''}`,
      );
      // Some reads failed: the report is written, but the run must not look healthy.
      process.exit(failed.length ? 1 : 0);
    },
    (e) => {
      console.error(`::error::${e.message}`);
      process.exit(1);
    },
  );
}
