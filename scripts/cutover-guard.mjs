#!/usr/bin/env node
/**
 * cutover-guard.mjs: refuse a cutover that would take a site or its email down.
 *
 * Workflow 120 runs this before its first approval, with --plan, so that the run's page says what
 * will happen while the first approval is still waiting. Every refusal here is a fault
 * that reached a live charity site while the rule against it was only written down
 * (ledger L407, L465, L473, L483, L493, L532): the domain file missing, the repo
 * under another name, the domain held by a forgotten repo, a second address left
 * beside GitHub's, DNS changed in a zone nobody uses, mail that follows the website.
 *
 * It reads public DNS and public repositories only. It changes nothing and needs no
 * secret; GITHUB_TOKEN only raises GitHub's rate limit.
 *
 * It also reads what the site's own test said about its preview (Post-Deploy Smoke Test), and
 * mentions what that test would fail on once the domain moves. That never refuses a switch
 * (Clarke, 2026-12-26: show it as a warning).
 *
 * What it can NOT see: the zone itself. A record behind Cloudflare's proxy shows
 * Cloudflare's address, and only common names are tried as subdomains. 126 lists
 * the zone. It also never says that a copy looks right: that is 121's Copy check
 * and the side-by-side in .claude/skills/ffc-cutover/SKILL.md.
 *
 *   node scripts/cutover-guard.mjs --domains=a.org,b.org [--legacy-ip=1.2.3.4]
 *        [--skip-dns] [--skip-cname] [--no-mail] [--report-only] [--plan [--purpose=text]]
 *        (--legacy-ip=ask names the old address instead of refusing it, and
 *        --legacy-ip=zone leaves it to the run, which reads the zone and keeps it out of the log)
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

// The words a current copy of the site's test puts before each finding on a preview.
const BEFORE = 'Before the switch: ';

/** What the site's own test says will happen to it after the switch. Never a refusal. */
export function siteTestNotes(t) {
  if (!t) return [];
  if (t.yml === null) return ["GitHub did not answer about the site's own test"];
  if (!t.yml)
    return ['the repository has no Post-Deploy Smoke Test, so job 4 ends red with nothing tested'];
  if (!t.yml.includes(BEFORE))
    return [
      `the site's own test is an older copy, so its preview can't say what it will fail on after the switch${
        /querySelector\('footer/.test(t.yml)
          ? '. It also reads only the first footer, which fails healthy sites'
          : ''
      }. Bring post-deploy-smoke.yml and scripts/classify-donation-response.cjs over from FFC-IN-FFC_Single_Page_Template first`,
    ];
  if (!t.run) return ["the site's own test has not run on the preview yet, so run it first"];
  const said = (t.warnings || []).filter((m) => m.startsWith(BEFORE));
  return [
    ...(t.run.conclusion === 'success'
      ? []
      : [`the site's own test did not pass on its last run: ${t.run.html_url}`]),
    ...(t.warnings === null
      ? [`GitHub did not say what the site's own test warned about. Read it: ${t.run.html_url}`]
      : []),
    ...said.map(
      (m) =>
        `after the switch the site's own test would fail on this: ${m.slice(BEFORE.length).replace(/\s+/g, ' ').slice(0, 300)}`,
    ),
  ];
}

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
    const switchStyle = /custom_domain/i.test(f.deployYml || '');
    const willWrite = !f.skipCname && (switchStyle || f.cname === `staging.${domain}`);
    if (f.cname === null || f.deployYml === null)
      refuse.push('GitHub did not answer about public/CNAME or deploy.yml');
    else if (f.cname !== domain && !willWrite)
      refuse.push(
        f.cname
          ? `public/CNAME names ${f.cname}, not ${domain}`
          : 'public/CNAME is missing on the default branch. 120 does not create it here, and the next deploy drops the domain',
      );
    if (f.held === null || (f.held === true && f.ours === null))
      refuse.push('GitHub did not say whether another repository holds the domain');
    else if (f.held === true && !f.ours)
      refuse.push(
        'GitHub Pages already serves this domain (or its www) from another repository, and will refuse this one',
      );
  }

  if (f.skipDns) return { refuse, note };
  note.push(...siteTestNotes(f.siteTest));

  // --- DNS and mail.
  if (f.dnsError) {
    refuse.push(`public DNS could not be read (${f.dnsError})`);
    return { refuse, note };
  }
  // A site already on GitHub, or with no address at all, is a re-run to repair one that is down.
  // Holding it back would keep it down, so from here on it only mentions what it finds.
  const already =
    f.a.some((ip) => GH_PAGES_IPV4.has(ip)) ||
    f.aaaa.some((ip) => GH_PAGES_IPV6.has(ip)) ||
    f.onPages === true ||
    (!f.a.length && !f.aaaa.length);
  const stop = already ? note : refuse;
  const now = !f.a.length && !f.aaaa.length ? 'nowhere' : already ? 'GitHub Pages' : 'its old host';

  if (!f.ns.length || !f.ns.every(ourZone))
    stop.push(
      `the nameservers are ${f.ns.join(', ') || 'unknown'}, so some or all visitors do not use a Cloudflare zone. 120 would change records they never read`,
    );
  else if (!f.ns.some((ns) => /freeforcharity\.org$/i.test(ns)))
    note.push(
      'Cloudflare runs the DNS, but this can\'t tell whose account. Read the DNS job\'s result line: "CF zone not found" is green and moves nothing',
    );

  const old = f.a.filter((ip) => !GH_PAGES_IPV4.has(ip) && !isCloudflare(ip));
  // 121 runs this before anyone has typed the old address, so there it says which one to give.
  const ask = f.legacyIp === 'ask' && old.length === 1;
  const fromZone = f.legacyIp === 'zone';
  const legacy =
    ask || (fromZone && old.length === 1)
      ? old[0]
      : f.legacyIp && f.legacyIp !== 'ask'
        ? f.legacyIp
        : DEFAULT_LEGACY_IP;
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
  const proxied = f.a.some(isCloudflare) || f.aaaa.some(isCloudflareV6);
  if (proxied && !f.legacyIp)
    stop.push(
      'the domain is behind the Cloudflare proxy, so its real address is hidden, and no legacy_apex_ip was given. Read it in 126 and give it, or it stays beside GitHub',
    );
  else if (proxied && fromZone)
    note.push(
      'the domain is behind the Cloudflare proxy. The run reads the old address from the zone, does not show it, and changes nothing there if it finds more than one. In 126, check that there is no AAAA',
    );
  else if (proxied)
    note.push(
      'the domain is behind the Cloudflare proxy, so its real addresses are hidden. In 126, check that legacy_apex_ip is the only A record and that there is no AAAA',
    );

  const nullMx = f.mx.length === 1 && ['', '.'].includes(f.mx[0].host);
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
  return { refuse, note, now };
}

/** Does this name end at the site through its aliases, however many there are? */
export async function followsAny(name, site, lookup = doh) {
  let at = name;
  for (let hops = 0; hops < 8; hops += 1) {
    if (site.has(at)) return true;
    // A mail host outside the domain (Google, Microsoft) is not ours to follow, and Microsoft's
    // answers this question with an error.
    if (![...site].some((name) => at.endsWith(`.${name}`))) return false;
    at = (await lookup(at, 'CNAME')).find((r) => r.type === 5)?.data.toLowerCase() || '';
    if (!at) return false;
  }
  return true;
}
const values = async (name, type, number) =>
  (await doh(name, type)).filter((r) => r.type === number).map((r) => r.data.toLowerCase());

/** Through the API, not raw.githubusercontent.com: that one repeats "missing" for five minutes. */
async function readRepoFile(repo, file, token) {
  const res = await githubJson(
    `https://api.github.com/repos/${ORG}/${encodeURIComponent(repo)}/contents/${file}`,
    token,
  );
  if (res.status === 404) return '';
  return typeof res.json?.content === 'string'
    ? Buffer.from(res.json.content, 'base64').toString('utf8')
    : null;
}

/** GitHub names itself in the answer even through a proxy. null when nothing answered. */
async function servedByPages(domain) {
  try {
    const res = await fetch(`https://${domain}/`, {
      method: 'HEAD',
      redirect: 'manual',
      signal: AbortSignal.timeout(15000),
    });
    return res.headers.has('x-github-request-id');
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
    return null;
  }
}

/** The site's own test: the copy it has, its last finished run, and that run's warnings. */
async function readSiteTest(repo, token) {
  const api = `https://api.github.com/repos/${ORG}/${encodeURIComponent(repo)}`;
  const yml = await readRepoFile(repo, '.github/workflows/post-deploy-smoke.yml', token);
  if (!yml || !yml.includes(BEFORE)) return { yml };
  const runs = await githubJson(
    `${api}/actions/workflows/post-deploy-smoke.yml/runs?branch=main&status=completed&per_page=1`,
    token,
  );
  const run = runs.json?.workflow_runs?.[0];
  if (!run) return { yml, run: null };
  const jobs = await githubJson(`${api}/actions/runs/${run.id}/jobs`, token);
  const job = jobs.json?.jobs?.[0]?.id;
  const said = job
    ? await githubJson(`${api}/check-runs/${job}/annotations?per_page=100`, token)
    : {};
  return {
    yml,
    run,
    warnings: Array.isArray(said.json) ? said.json.map((a) => String(a.message || '')) : null,
  };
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
    const cname = await readRepoFile(repo.json.name, 'public/CNAME', token);
    f.cname = cname === null ? null : cname.trim().toLowerCase();
    f.deployYml = await readRepoFile(repo.json.name, '.github/workflows/deploy.yml', token);
    f.held = anyHeld([await heldOnPages(domain), await heldOnPages(`www.${domain}`)]);
    f.ours = f.held === true ? await heldByUs(domain) : false;
    if (!opts.skipDns) f.siteTest = await readSiteTest(repo.json.name, token);
  }
  if (opts.skipDns) return f;
  try {
    f.ns = await values(domain, 'NS', 2);
    f.a = await values(domain, 'A', 1);
    f.aaaa = await values(domain, 'AAAA', 28);
    const site = new Set([domain, `www.${domain}`]);
    for (const data of await values(domain, 'MX', 15)) {
      const host = data.split(/\s+/)[1] || '';
      f.mx.push({ host, followsSite: host ? await followsAny(host, site) : false });
    }
    for (const name of SERVICE_NAMES)
      if (await followsAny(`${name}.${domain}`, site)) f.following.push(`${name}.${domain}`);
    if (f.a.some(isCloudflare)) f.onPages = await servedByPages(domain);
  } catch (err) {
    f.dnsError = err?.message || 'no answer';
  }
  return f;
}

/** What this run will do, in words for somebody who has never seen workflow 120. */
export function plan(domains, opts) {
  const { dryRun, skipDns, skipCname, wholeFleet, purpose } = opts;
  const many = domains.length > 1;
  // The numbers are the ones in the job names of workflow 120.
  const steps = [];
  if (!skipCname || (!dryRun && !skipDns))
    steps.push([
      2,
      dryRun
        ? `Preview putting the domain name in ${many ? "each site's" : "the site's"} repository`
        : `Remove and verify absence of the pre-deployment volunteer team's repository access${skipCname ? ' (CNAME already prepared)' : ', then set the domain name if needed'}`,
      'github-prod',
      'The run stops and nothing has changed',
    ]);
  if (!skipDns)
    steps.push([
      3,
      `Switch the DNS in Cloudflare: the old website address goes, GitHub's addresses come in, for ${many ? 'each domain' : 'the domain'} and its www`,
      'cloudflare-prod-write',
      'The run stops before DNS changes; any earlier team access removal stays removed',
    ]);
  if (!skipDns && !dryRun)
    steps.push([
      4,
      `Connect the domain to the site on GitHub, ask for its HTTPS certificate, turn HTTPS on and test the live site`,
      'github-prod',
      'DNS has already moved, so after a first switch visitors see a GitHub 404 until this step runs',
    ]);
  return [
    dryRun
      ? '# PREVIEW: this run changes nothing'
      : `# LIVE: this run changes ${many ? `${domains.length} websites` : domains[0]}`,
    '',
    wholeFleet
      ? `- **Domains:** all ${domains.length} on the fleet list, because no domain was named: ${domains.join(', ')}`
      : `- **${many ? `${domains.length} domains` : 'Domain'}:** ${domains.join(', ')}`,
    `- **What for:** ${purpose || 'reason not stated'}`,
    `- **In short:** ${
      !steps.length
        ? 'nothing. Both halves are switched off, so it only runs the safety check'
        : skipDns
          ? 'team access is removed on a live run and the domain name in the repository is set. DNS stays as it is'
          : `the domain is pointed at the site's copy on GitHub Pages. Running it again on a site that is already there repairs its DNS, connection and HTTPS`
    }`,
    '',
    ...(steps.length
      ? [
          '## What happens, in this order',
          '',
          '| Job | What it does | Approval it waits for | If you decline |',
          '| --- | --- | --- | --- |',
          ...steps.map(([job, what, gate, no]) => `| ${job} | ${what} | \`${gate}\` | ${no} |`),
          '',
        ]
      : []),
    ...(dryRun && steps.length
      ? ['In a preview the approvals only let it look. No team access is removed.', '']
      : []),
  ].join('\n');
}

export function render(rows, reportOnly) {
  const out = ['## Is this switch safe to start?', ''];
  for (const { domain, refuse, note, now } of rows) {
    out.push(
      `### ${domain}: ${refuse.length ? (reportOnly ? 'would be REFUSED' : 'REFUSED') : 'nothing refused'}`,
      '',
      ...(now ? [`- Points today at: ${now}`] : []),
      ...refuse.map((t) => `- **Stop:** ${t}`),
      ...note.map((t) => `- Look: ${t}`),
      '',
    );
  }
  if (rows.some((r) => r.refuse.length))
    out.push(
      'Fixed a DNS record a moment ago? Public DNS repeats the old answer until it expires, up to an hour. Wait, then run this again.',
      '',
    );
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
    ['domain file unread', { cname: null }, /did not answer/],
    ['another repo holds it', { held: true }, /from another repository/],
    ['our own repo holds it', { held: true, ours: true }, null],
    ['GitHub would not say who holds it', { held: null }, /did not say/],
    ['old host still runs the DNS', { ns: ['ns1.oldhost.com'] }, /some or all visitors/],
    [
      "one of ours among another provider's",
      { ns: ['ada.ns.cloudflare.com', 'ns1.oldhost.com'] },
      /some or all visitors/,
    ],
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
    ['old address left to the zone', { legacyIp: 'zone' }, null],
    [
      'old address left to the zone, behind the proxy',
      { legacyIp: 'zone', a: ['104.21.3.4'] },
      null,
    ],
    [
      'old address left to the zone, two seen',
      { legacyIp: 'zone', a: ['203.0.113.9', '198.51.100.7'] },
      /would stay/,
    ],
    ['IPv6 stays', { aaaa: ['2001:db8::1'] }, /IPv6/],
    ['proxied address is not a stray', { a: ['104.21.3.4'], aaaa: ['2606:4700::1'] }, null],
    ['a less common proxy address', { a: ['188.114.97.3'], aaaa: ['2a06:98c1:3121::3'] }, null],
    ['next to a proxy range is not in it', { a: ['104.28.0.1'] }, /would stay/],
    ['no mail record', { mx: [] }, /no mail \(MX\) record/],
    ['no mail record, owner agrees', { mx: [], noMail: true }, null],
    ['behind the proxy with no old address given', { a: ['104.21.3.4'], legacyIp: '' }, /hidden/],
    [
      'repair of a site on GitHub by IPv6 only',
      { a: [], aaaa: ['2606:50c0:8000::153'], mx: [] },
      null,
    ],
    ['repair of a domain with no address left', { a: [], mx: [] }, null],
    [
      'repair of a proxied site on GitHub',
      { a: ['104.21.3.4'], legacyIp: '', onPages: true, mx: [] },
      null,
    ],
    ['GitHub would not say if we hold it', { held: true, ours: null }, /did not say/],
    ['deploy.yml unread', { deployYml: null }, /did not answer/],
    ['a null MX beside a real one', { mx: [{ host: '' }, { host: 'x.org' }] }, /stops at/],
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
  const run = { conclusion: 'success', html_url: 'https://github.com/r/1' };
  const current = 'console.warn(`::warning::Before the switch: ${f}`)';
  const tests = [
    ['no test at all', { yml: '' }, /no Post-Deploy Smoke Test/],
    ['test unread', { yml: null }, /did not answer/],
    ['an older copy', { yml: "document.querySelectorAll('footer')" }, /an older copy[^.]*\. Bring/],
    ['an older copy, first footer', { yml: "document.querySelector('footer, x')" }, /first footer/],
    ['current, never run', { yml: current, run: null }, /has not run/],
    [
      'current, red',
      { yml: current, run: { ...run, conclusion: 'failure' }, warnings: [] },
      /pass on its last run: https/,
    ],
    ['current, warnings unread', { yml: current, run, warnings: null }, /did not say/],
    [
      'current, one finding among others',
      { yml: current, run, warnings: ['Node 20 is old', 'Before the switch: No\nfooter'] },
      /^after the switch .* fail on this: No footer$/,
    ],
    ['current and clean', { yml: current, run, warnings: ['Node 20 is old'] }, null],
  ];
  for (const [name, siteTest, want] of tests) {
    const { refuse, note } = judge({ ...ok, siteTest });
    assert.deepEqual(refuse, [], `${name}: a site test never refuses`);
    const base = judge(ok).note;
    const said = note.filter((n) => !base.includes(n)).join('\n');
    if (want) assert.match(said, want, name);
    else assert.equal(said, '', name);
    assert.deepEqual(
      judge({ ...ok, siteTest, skipDns: true }).note,
      [],
      `${name}: no DNS, no word`,
    );
    console.log(`PASS site test: ${name}`);
  }
  const look = judge({ ...ok, following: ['mail.x.org'], a: ['104.21.3.4'] }).note.join('\n');
  assert.match(look, /mail\.x\.org follows/);
  assert.match(look, /behind the Cloudflare proxy/);
  const alias = { 'mail.x.org': 'mx1.x.org', 'mx1.x.org': 'x.org' };
  const lookup = async (n) => (alias[n] ? [{ type: 5, data: alias[n] }] : []);
  assert.equal(await followsAny('mail.x.org', new Set(['x.org']), lookup), true);
  const refuses = async () => assert.fail('a host outside the domain must not be looked up');
  assert.equal(await followsAny('x-org.mail.example.net', new Set(['x.org']), refuses), false);
  assert.equal(await followsAny('mx2.x.org', new Set(['x.org']), lookup), false);
  assert.equal(anyHeld([null, true]), true);
  assert.equal(anyHeld([null, false]), null);
  assert.equal(anyHeld([false, false]), false);
  const row = [{ domain: 'x.org', refuse: ['a'], note: [] }];
  assert.match(render(row, true), /would be REFUSED/);
  assert.match(render(row, false), /x\.org: REFUSED/);
  assert.equal(judge(ok).now, 'its old host');
  assert.equal(judge({ ...ok, a: live }).now, 'GitHub Pages');
  assert.match(
    render([{ ...row[0], now: 'GitHub Pages' }], false),
    /Points today at: GitHub Pages/,
  );
  const said = plan(['x.org'], { purpose: 'repair after go-live' });
  assert.match(said, /^# LIVE: this run changes x\.org/);
  assert.match(said, /What for:\*\* repair after go-live/);
  assert.deepEqual(said.match(/`[a-z-]+`/g), [
    '`github-prod`',
    '`cloudflare-prod-write`',
    '`github-prod`',
  ]);
  const look2 = plan(['x.org', 'y.org'], { dryRun: true, wholeFleet: true, skipCname: true });
  assert.match(look2, /^# PREVIEW: this run changes nothing/);
  assert.match(look2, /all 2 on the fleet list, because no domain was named: x\.org, y\.org/);
  assert.deepEqual(look2.match(/`[a-z-]+`/g), ['`cloudflare-prod-write`']);
  assert.match(plan(['x.org'], { skipDns: true }), /DNS stays as it is/);
  const dnsOnly = plan(['x.org'], { skipCname: true });
  assert.match(dnsOnly, /Remove and verify absence of the pre-deployment volunteer team/);
  assert.deepEqual(dnsOnly.match(/`[a-z-]+`/g), [
    '`github-prod`',
    '`cloudflare-prod-write`',
    '`github-prod`',
  ]);
  assert.match(plan(['x.org'], { skipDns: true, skipCname: true }), /Both halves are switched off/);
  console.log(`self-test OK (${cases.length + tests.length + 2} cases)`);
}

async function main() {
  const flag = (name) => process.argv.includes(`--${name}`);
  const arg = (name) =>
    process.argv.find((a) => a.startsWith(`--${name}=`))?.slice(name.length + 3) || '';
  if (flag('self-test')) return selfTest();
  let domains = parseDomains(arg('domains').replace(/\s+/g, ','));
  // 120 reads a value of spaces as "no domain named", which means every domain on the list.
  if (!domains.length && arg('domains')) {
    console.error('domains holds no name: type one, or leave it empty for the whole fleet list');
    process.exit(2);
  }
  const wholeFleet = !domains.length && flag('fleet-default');
  if (wholeFleet)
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
  if (opts.noMail && domains.length > 1) {
    console.error('no_mail is one owner speaking for one domain: run that domain by itself');
    process.exit(2);
  }
  const say = (text) => {
    console.log(text);
    if (process.env.GITHUB_STEP_SUMMARY)
      appendFileSync(process.env.GITHUB_STEP_SUMMARY, `${text}\n`);
  };
  // First, so that a lookup that hangs or fails still leaves the plan on the run's page.
  if (flag('plan'))
    say(
      plan(domains, { ...opts, dryRun: flag('report-only'), wholeFleet, purpose: arg('purpose') }),
    );
  const rows = [];
  for (const domain of domains) rows.push({ domain, ...judge(await gather(domain, opts)) });
  say(render(rows, flag('report-only')));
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
