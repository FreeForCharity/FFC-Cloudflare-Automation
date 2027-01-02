#!/usr/bin/env node
/**
 * Write the IRS EIN status of each site into the Sites List (703).
 *
 * Reads 237's PII-free report (application-ein-check.json) and sets two
 * columns on sites-list/sites_list.{csv,json}:
 *
 *   EIN Status   one short public label (below)
 *   EIN Checked  the date 237 ran (YYYY-MM-DD)
 *
 * Labels (Clarke 2026-12-14, "add the EIN status checks to the sites list"):
 *   Valid (Pub 78)       EIN is in IRS Publication 78
 *   Revoked YYYY-MM-DD   on the IRS automatic revocation list, not reinstated
 *                        and not in Pub 78 (a reinstated org kept on that list
 *                        with a blank date is in Pub 78, so it reads Valid)
 *   Not in Pub 78        known EIN, not in Pub 78 (other subsection, new ruling)
 *   Not found at IRS     in no IRS list and not on ProPublica
 *   No EIN on file       the application gives none and the site shows none
 *   (blank)              no application and no EIN on the site, or not checked
 *
 * The EIN itself is never written: this repo and ffcadmin.org are public and
 * 237 deliberately prints no EINs. Only the application's EIN and the EIN the
 * charity's own site shows are used; EINs found by name search or on the web
 * are not, because they are unconfirmed.
 *
 * With no report (237 failed or did not run) the files are left as they are,
 * and update-sites-data.mjs has already carried last week's values over.
 *
 * Usage: node scripts/sites-list-ein-status.mjs --report <application-ein-check.json>
 *          [--csv sites-list/sites_list.csv] [--json sites-list/sites_list.json]
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const MONTHS = {
  JAN: '01',
  FEB: '02',
  MAR: '03',
  APR: '04',
  MAY: '05',
  JUN: '06',
  JUL: '07',
  AUG: '08',
  SEP: '09',
  OCT: '10',
  NOV: '11',
  DEC: '12',
};

/** IRS "15-MAY-2026" (or an ISO date) to YYYY-MM-DD; '' when unreadable. */
export function isoDate(value) {
  const v = String(value || '').trim();
  let m = /^(\d{1,2})-([A-Za-z]{3})-(\d{4})$/.exec(v);
  if (m && MONTHS[m[2].toUpperCase()]) {
    return `${m[3]}-${MONTHS[m[2].toUpperCase()]}-${m[1].padStart(2, '0')}`;
  }
  m = /^(\d{4})-(\d{2})-(\d{2})/.exec(v);
  if (m) return `${m[1]}-${m[2]}-${m[3]}`;
  m = /^(\d{1,2})\/(\d{1,2})\/(\d{4})$/.exec(v);
  if (m) return `${m[3]}-${m[1].padStart(2, '0')}-${m[2].padStart(2, '0')}`;
  return '';
}

/** Public label for one IRS result; '' when it was not checked. */
export function irsLabel(irs, revokedOn, finding) {
  switch (irs) {
    case 'pub78':
      return 'Valid (Pub 78)';
    case 'revoked': {
      const d = isoDate(revokedOn);
      return d ? `Revoked ${d}` : 'Revoked';
    }
    case 'not listed':
      return finding === 'in no IRS list or ProPublica' ? 'Not found at IRS' : 'Not in Pub 78';
    default:
      return '';
  }
}

// Which of a domain's applications speaks for it: the live service first.
const SERVICE_RANK = { active: 0, completed: 1, pending: 2, suspended: 3 };
const rankOf = (a) => SERVICE_RANK[String(a.status || '').toLowerCase()] ?? 9;

/** Pick the application that speaks for a domain. Pure. */
export function pickApplication(apps) {
  return [...apps].sort(
    (a, b) => rankOf(a) - rankOf(b) || Number(b.order_id || 0) - Number(a.order_id || 0),
  )[0];
}

/**
 * domain -> label from a 237 report. Applications win; the site's own EIN is
 * used when the application has none or there is no application.
 */
export function statusByDomain(report) {
  const apps = new Map();
  for (const a of report.applications || []) {
    const d = String(a.domain || '').toLowerCase();
    if (!d) continue;
    if (!apps.has(d)) apps.set(d, []);
    apps.get(d).push(a);
  }
  const sites = new Map(
    (report.site_checks || []).map((s) => [String(s.domain || '').toLowerCase(), s]),
  );
  const out = new Map();
  for (const [d, list] of apps) {
    const a = pickApplication(list);
    let label = a.has_ein ? irsLabel(a.irs, a.irs_revoked_on, a.finding) : '';
    if (!a.has_ein) {
      const s = sites.get(d);
      label = s?.site_shows_ein ? irsLabel(s.irs, s.irs_revoked_on, '') : 'No EIN on file';
    }
    if (label) out.set(d, label);
  }
  for (const [d, s] of sites) {
    if (out.has(d) || !s.site_shows_ein) continue;
    const label = irsLabel(s.irs, s.irs_revoked_on, '');
    if (label) out.set(d, label);
  }
  return out;
}

function parseArgs(argv) {
  const args = { csv: 'sites-list/sites_list.csv', json: 'sites-list/sites_list.json' };
  for (let i = 0; i < argv.length; i += 2) args[argv[i].replace(/^--/, '')] = argv[i + 1];
  return args;
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  if (!args.report || !fs.existsSync(args.report) || fs.statSync(args.report).size === 0) {
    console.log('::warning::No 237 EIN report this run; EIN Status left as last week.');
    return;
  }
  const report = JSON.parse(fs.readFileSync(args.report, 'utf8').replace(/^﻿/, ''));
  if (report.irs_lists_loaded === false) {
    console.log(
      '::warning::237 could not load the IRS lists this run; EIN Status left as last week.',
    );
    return;
  }
  const checked = isoDate(report.generated_at);
  const labels = statusByDomain(report);

  const { parse } = await import('csv-parse/sync');
  const { stringify } = await import('csv-stringify/sync');
  const rows = parse(fs.readFileSync(args.csv, 'utf8'), {
    columns: true,
    skip_empty_lines: true,
  });

  // A .com that pairs with an .org on the list reads its lead's status.
  const domains = new Set(rows.map((r) => String(r.Domain || '').toLowerCase()));
  const leadOf = (d) => {
    const m = /^(.*)\.com$/.exec(d);
    return m && domains.has(`${m[1]}.org`) ? `${m[1]}.org` : '';
  };

  let set = 0;
  for (const r of rows) {
    const d = String(r.Domain || '').toLowerCase();
    const label = labels.get(d) || labels.get(leadOf(d)) || '';
    r['EIN Status'] = label;
    r['EIN Checked'] = label ? checked : '';
    if (label) set++;
  }
  fs.writeFileSync(args.csv, stringify(rows, { header: true }));
  fs.writeFileSync(args.json, JSON.stringify(rows, null, 2) + '\n');
  const counts = {};
  for (const r of rows)
    if (r['EIN Status'])
      counts[r['EIN Status'].split(' ')[0]] = (counts[r['EIN Status'].split(' ')[0]] || 0) + 1;
  console.log(`EIN Status set on ${set} of ${rows.length} sites: ${JSON.stringify(counts)}`);
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main().catch((e) => {
    console.error(`::error::sites-list-ein-status failed: ${e.message}`);
    process.exit(1);
  });
}
