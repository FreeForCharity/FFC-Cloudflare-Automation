#!/usr/bin/env node
/**
 * cutover-guard.mjs: refuse a cutover that would take a site or its email down.
 *
 * Workflow 120 runs this before its first approval. Every refusal here is a fault
 * that reached a live charity site while the rule against it was only written down
 * (ledger L407, L465, L473, L483, L493, L532): the domain file missing, the repo
 * under another name, the domain held by a forgotten repo, a second address left
 * beside GitHub's, DNS changed in a zone nobody uses, mail that follows the website.
 *
 * It reads public DNS and public repositories only. It changes nothing and needs no
 * secret; GITHUB_TOKEN only raises GitHub's rate limit.
 *
 * What it can NOT see: the zone itself. A record behind Cloudflare's proxy shows
 * Cloudflare's address, and only common names are tried as subdomains. 126 lists
 * the zone. It also never says that a copy looks right: that is 121's Copy check
 * and the side-by-side in .claude/skills/ffc-cutover/SKILL.md.
 *
 *   node scripts/cutover-guard.mjs --domains=a.org,b.org [--legacy-ip=1.2.3.4]
 *        [--skip-dns] [--skip-cname] [--no-mail] [--report-only]
 *        (--legacy-ip=ask names the old address instead of refusing it)
 *   node scripts/cutover-guard.mjs --self-test
 *
 * Exit codes: 0 nothing refused (or --report-only), 1 refused, 2 usage.
 */

import { appendFileSync, readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

import { heldOnPages } from './check-site-copy.mjs';
import {
  GH_PAGES_IPV4,
  GH_PAGES_IPV6,
  defaultOrigin,
  doh,
  githubJson,
  parseDomains,
} from './preflight-cutover.mjs';

const ORG = 'FreeForCharity';
// The value the cutover script removes when no address is given (HostPapa).
const DEFAULT_LEGACY_IP = '216.222.200.253';
// Names people type into a mail or file program. Each stops if it follows the domain.
const SERVICE_NAMES = ['mail', 'webmail', 'smtp', 'imap', 'pop', 'cpanel', 'ftp', 'shop'];

// Cloudflare's published proxy ranges (cloudflare.com/ips). preflight-cutover.mjs knows only the two
// common ones, enough to label a host; here an unknown one would refuse a good switch.
const CLOUDFLARE_V4 = [
  ['103.21.244.0', 22],
  ['103.22.200.0', 22],
  ['103.31.4.0', 22],
  ['104.16.0.0', 13],
  ['104.24.0.0', 14],
  ['108.162.192.0', 18],
  ['131.0.72.0', 22],
  ['141.101.64.0', 18],
  ['162.158.0.0', 15],
  ['172.64.0.0', 13],
  ['173.245.48.0', 20],
  ['188.114.96.0', 20],
  ['190.93.240.0', 20],
  ['197.234.240.0', 22],
  ['198.41.128.0', 17],
];
const number = (ip) => ip.split('.').reduce((n, part) => n * 256 + Number(part), 0);
const isCloudflare = (ip) =>
  CLOUDFLARE_V4.some(([base, bits]) => {
    const size = 2 ** (32 - bits);
    return Math.floor(number(ip) / size) === number(base) / size;
  });
const isCloudflareV6 = (ip) =>
  /^(2400:cb00|2405:8100|2405:b500|2606:4700|2803:f800|2a06:98c[0-7]|2c0f:f248):/i.test(ip);
const ourZone = (ns) => /\.ns\.cloudflare\.com$|^ns[12]\.freeforcharity\.org$/i.test(ns);

/** Everything known about one domain in, what to refuse and what to mention out. */
export function judge(f) {
  const refuse = [];
  const note = [];
  const { domain } = f;
  const www = `www.${domain}`;

  // --- The repository: the same whether or not DNS moves in this run.
  if (f.repoStatus === 404)
    refuse.push(
      `there is no public repository called exactly FFC-EX-${domain}, the only name 120 looks for`,
    );
  else if (f.repoStatus !== 200) refuse.push('GitHub did not answer about the repository');
  else {
    if (!f.hasPages)
      refuse.push('GitHub Pages is off in the repository, so the domain would show a 404');
    const switchStyle = /custom_domain/.test(f.deployYml || '');
    const willWrite = !f.skipCname && (switchStyle || f.cname === `staging.${domain}`);
    if (f.cname === null) refuse.push('public/CNAME could not be read');
    else if (f.cname !== domain && !willWrite)
      refuse.push(
        f.cname
          ? `public/CNAME names ${f.cname}, not ${domain}`
          : 'public/CNAME is missing on the default branch. 120 does not create it here, and the next deploy drops the domain',
      );
    if (f.held === true && !f.ours)
      refuse.push(
        'GitHub Pages already serves this domain (or its www) from another repository, and will refuse this one',
      );
    else if (f.held === null) refuse.push('GitHub did not say whether another repository holds it');
  }

  if (f.skipDns) return { refuse, note };

  // --- DNS and mail.
  if (f.dnsError) {
    refuse.push(`public DNS could not be read (${f.dnsError})`);
    return { refuse, note };
  }
  // A site already on GitHub is a re-run, often to repair one that is down. Holding it back would
  // keep it down, so from here on it only mentions what it finds.
  const already = f.a.some((ip) => GH_PAGES_IPV4.has(ip));
  const stop = already ? note : refuse;

  if (!f.ns.some(ourZone))
    stop.push(
      `visitors do not use a Cloudflare zone: the nameservers are ${f.ns.join(', ') || 'unknown'}. 120 would change records nobody reads`,
    );

  const old = f.a.filter((ip) => !GH_PAGES_IPV4.has(ip) && !isCloudflare(ip));
  // 121 runs this before anyone has typed the old address, so there it says which one to give.
  const ask = f.legacyIp === 'ask' && old.length === 1;
  const legacy = ask ? old[0] : f.legacyIp && f.legacyIp !== 'ask' ? f.legacyIp : DEFAULT_LEGACY_IP;
  const strayA = old.filter((ip) => ip !== legacy);
  if (ask && !already) note.push(`give 120 legacy_apex_ip=${legacy}`);
  if (strayA.length)
    stop.push(
      `${strayA.join(', ')} would stay beside GitHub's addresses, because 120 removes only ${legacy}. Give the site's own address as legacy_apex_ip, or remove a second one first`,
    );
  const strayAaaa = f.aaaa.filter(
    (ip) => !GH_PAGES_IPV6.has(ip.toLowerCase()) && !isCloudflareV6(ip),
  );
  if (strayAaaa.length)
    stop.push(
      `the IPv6 (AAAA) address ${strayAaaa.join(', ')} would stay, and 120 never removes one. Remove it in the Cloudflare dashboard right before 120`,
    );
  if (f.a.some(isCloudflare))
    note.push(
      'the domain is behind the Cloudflare proxy, so its real address is not visible here. Read it in 126 and compare it with legacy_apex_ip',
    );

  const nullMx = f.mx.some((m) => m.host === '' || m.host === '.');
  const follows = f.mx.filter((m) => m.host === domain || m.host === www || m.followsSite);
  if (!f.mx.length) {
    if (f.noMail) note.push('no mail record, and the run says this domain receives no mail');
    else
      stop.push(
        'there is no mail (MX) record, so mail follows the website address and stops at the switch. Move the mail first, or set no_mail if the owner says nobody gets mail here',
      );
  } else if (!nullMx && follows.length)
    stop.push(
      `mail goes to ${follows.map((m) => m.host).join(', ')}, which follows the website address, so it stops at the switch. Move the mail first`,
    );
  for (const name of f.following)
    note.push(
      `${name} follows the website address and moves to GitHub with it. If anyone uses it, give it its own record first`,
    );
  return { refuse, note };
}

const cnameOf = async (name) =>
  (await doh(name, 'CNAME')).find((r) => r.type === 5)?.data.toLowerCase() || '';
const values = async (name, type, number) =>
  (await doh(name, type)).filter((r) => r.type === number).map((r) => r.data.toLowerCase());

async function readRepoFile(repo, file) {
  try {
    const res = await fetch(`https://raw.githubusercontent.com/${ORG}/${repo}/HEAD/${file}`, {
      signal: AbortSignal.timeout(15000),
    });
    if (res.status === 200) return await res.text();
    return res.status === 404 ? '' : null;
  } catch {
    return null;
  }
}

/** One yes is a yes; without one, a missing answer must not read as a no. */
export const anyHeld = (answers) =>
  answers.includes(true) ? true : answers.includes(null) ? null : false;

/** Our own repository holds the domain when its default address already forwards there. */
async function heldByUs(domain) {
  try {
    const res = await fetch(defaultOrigin(domain), {
      redirect: 'manual',
      signal: AbortSignal.timeout(15000),
    });
    const to = new URL(res.headers.get('location') || 'http://none.invalid').hostname;
    return to === domain || to === `www.${domain}`;
  } catch {
    return false;
  }
}

async function gather(domain, opts) {
  const f = { domain, ...opts, ns: [], a: [], aaaa: [], mx: [], following: [] };
  const token = process.env.GITHUB_TOKEN || process.env.GH_TOKEN || '';
  const repo = await githubJson(
    `https://api.github.com/repos/${ORG}/${encodeURIComponent(`FFC-EX-${domain}`)}`,
    token,
  );
  f.repoStatus = repo.status || 0;
  if (repo.json) {
    f.hasPages = repo.json.has_pages === true;
    const cname = await readRepoFile(repo.json.name, 'public/CNAME');
    f.cname = cname === null ? null : cname.trim().toLowerCase();
    f.deployYml = await readRepoFile(repo.json.name, '.github/workflows/deploy.yml');
    f.held = anyHeld([await heldOnPages(domain), await heldOnPages(`www.${domain}`)]);
    f.ours = f.held === true && (await heldByUs(domain));
  }
  if (opts.skipDns) return f;
  try {
    f.ns = await values(domain, 'NS', 2);
    f.a = await values(domain, 'A', 1);
    f.aaaa = await values(domain, 'AAAA', 28);
    const site = new Set([domain, `www.${domain}`]);
    for (const data of await values(domain, 'MX', 15)) {
      const host = data.split(/\s+/)[1] || '';
      f.mx.push({ host, followsSite: host ? site.has(await cnameOf(host)) : false });
    }
    for (const name of SERVICE_NAMES)
      if (site.has(await cnameOf(`${name}.${domain}`))) f.following.push(`${name}.${domain}`);
  } catch (err) {
    f.dnsError = err?.message || 'no answer';
  }
  return f;
}

export function render(rows, reportOnly) {
  const out = ['## Is this switch safe to start?', ''];
  for (const { domain, refuse, note } of rows) {
    out.push(
      `### ${domain}: ${refuse.length ? (reportOnly ? 'would be REFUSED' : 'REFUSED') : 'nothing refused'}`,
      '',
      ...refuse.map((t) => `- **Stop:** ${t}`),
      ...note.map((t) => `- Look: ${t}`),
      '',
    );
  }
  out.push('This reads DNS, mail records and the repository. It does not look at the copy.');
  return out.join('\n');
}

async function selfTest() {
  const { default: assert } = await import('node:assert/strict');
  const ok = {
    domain: 'x.org',
    repoStatus: 200,
    hasPages: true,
    cname: 'x.org',
    deployYml: '',
    held: false,
    ours: false,
    skipCname: true,
    legacyIp: '203.0.113.9',
    ns: ['ada.ns.cloudflare.com'],
    a: ['203.0.113.9'],
    aaaa: [],
    mx: [{ host: 'aspmx.l.google.com' }],
    following: [],
  };
  const live = [...GH_PAGES_IPV4];
  const cases = [
    ['a prepared site passes', {}, null],
    ['repo under another name', { repoStatus: 404 }, /exactly FFC-EX-x\.org/],
    ['GitHub not answering is not a pass', { repoStatus: 0 }, /did not answer/],
    ['Pages off', { hasPages: false }, /Pages is off/],
    ['no domain file', { cname: '' }, /public\/CNAME is missing/],
    ['no domain file, and 120 left to write it', { cname: '', skipCname: false }, /is missing/],
    [
      'no file but a switch-style repo: 120 writes it',
      { cname: '', skipCname: false, deployYml: 'custom_domain:' },
      null,
    ],
    ['staging file with skip_cname', { cname: 'staging.x.org' }, /names staging\.x\.org/],
    ['staging file that 120 flips', { cname: 'staging.x.org', skipCname: false }, null],
    ['domain file unread', { cname: null }, /could not be read/],
    ['another repo holds it', { held: true }, /from another repository/],
    ['our own repo holds it', { held: true, ours: true }, null],
    ['GitHub would not say who holds it', { held: null }, /did not say/],
    ['old host still runs the DNS', { ns: ['ns1.oldhost.com'] }, /do not use a Cloudflare zone/],
    ['our own nameserver names count', { ns: ['ns1.freeforcharity.org'] }, null],
    [
      'a second address stays',
      { a: ['203.0.113.9', '198.51.100.7'] },
      /198\.51\.100\.7 would stay/,
    ],
    ['no old address given', { legacyIp: '' }, /removes only 216\.222\.200\.253/],
    ['old address asked for, one found', { legacyIp: 'ask' }, null],
    [
      'old address asked for, two found',
      { legacyIp: 'ask', a: ['203.0.113.9', '198.51.100.7'] },
      /would stay/,
    ],
    ['IPv6 stays', { aaaa: ['2001:db8::1'] }, /IPv6/],
    ['proxied address is not a stray', { a: ['104.21.3.4'], aaaa: ['2606:4700::1'] }, null],
    ['a less common proxy address', { a: ['188.114.97.3'], aaaa: ['2a06:98c1:3121::3'] }, null],
    ['next to a proxy range is not in it', { a: ['104.28.0.1'] }, /would stay/],
    ['no mail record', { mx: [] }, /no mail \(MX\) record/],
    ['no mail record, owner agrees', { mx: [], noMail: true }, null],
    ['mail to the domain itself', { mx: [{ host: 'x.org' }] }, /stops at the switch/],
    [
      'mail host that is an alias of the site',
      { mx: [{ host: 'mail.x.org', followsSite: true }] },
      /mail\.x\.org/,
    ],
    ['a domain that says it takes no mail', { mx: [{ host: '' }] }, null],
    ['DNS unread is not a pass', { dnsError: 'timeout' }, /could not be read/],
    [
      'a site already on GitHub is not held back from repair',
      { a: live, mx: [], ns: ['ns1.oldhost.com'], aaaa: ['2001:db8::1'] },
      null,
    ],
    ['repair still needs the domain file', { a: live, cname: '' }, /is missing/],
    ['skip_dns looks at the repository only', { skipDns: true, mx: [], ns: [] }, null],
  ];
  for (const [name, change, want] of cases) {
    const { refuse } = judge({ ...ok, ...change });
    if (want) assert.match(refuse.join('\n'), want, name);
    else assert.deepEqual(refuse, [], name);
    console.log(`PASS ${name}`);
  }
  const look = judge({ ...ok, following: ['mail.x.org'], a: ['104.21.3.4'] }).note.join('\n');
  assert.match(look, /mail\.x\.org follows/);
  assert.match(look, /behind the Cloudflare proxy/);
  assert.equal(anyHeld([null, true]), true);
  assert.equal(anyHeld([null, false]), null);
  assert.equal(anyHeld([false, false]), false);
  const row = [{ domain: 'x.org', refuse: ['a'], note: [] }];
  assert.match(render(row, true), /would be REFUSED/);
  assert.match(render(row, false), /x\.org: REFUSED/);
  console.log(`self-test OK (${cases.length + 2} cases)`);
}

async function main() {
  const flag = (name) => process.argv.includes(`--${name}`);
  const arg = (name) =>
    process.argv.find((a) => a.startsWith(`--${name}=`))?.slice(name.length + 3) || '';
  if (flag('self-test')) return selfTest();
  let domains = parseDomains(arg('domains').replace(/\s+/g, ','));
  if (!domains.length && flag('fleet-default'))
    domains = JSON.parse(readFileSync('config/ffc-ex-cutover-domains.json', 'utf8')).domains;
  const bad = domains.filter((d) => !/^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}$/.test(d));
  if (!domains.length || bad.length) {
    console.error(bad.length ? `${bad.length} name(s) are not a domain` : 'name a domain');
    process.exit(2);
  }
  const opts = {
    skipDns: flag('skip-dns'),
    skipCname: flag('skip-cname'),
    noMail: flag('no-mail'),
    legacyIp: arg('legacy-ip').trim(),
  };
  const rows = [];
  for (const domain of domains) rows.push({ domain, ...judge(await gather(domain, opts)) });
  const text = render(rows, flag('report-only'));
  console.log(text);
  if (process.env.GITHUB_STEP_SUMMARY) appendFileSync(process.env.GITHUB_STEP_SUMMARY, `${text}\n`);
  const refused = rows.filter((r) => r.refuse.length).length;
  if (refused)
    console.log(
      `::${flag('report-only') ? 'warning' : 'error'}::${refused} of ${rows.length} domain(s) refused. Nothing was changed.`,
    );
  if (refused && !flag('report-only')) process.exit(1);
}

if (import.meta.url === pathToFileURL(process.argv[1] || '').href)
  main().catch((err) => {
    console.error(err?.message || err);
    process.exit(2);
  });
