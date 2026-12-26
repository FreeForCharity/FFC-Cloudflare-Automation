#!/usr/bin/env node
/**
 * live-domain-warning.mjs: say, before anybody approves, whether a domain is in use today.
 *
 * Workflow 701 points a domain at GitHub Pages as its first step, and workflow 102 moves a
 * domain's nameservers to a new zone that holds none of the old records. On an unused domain
 * both are right. On a live one the website, and with 102 the email, stop.
 *
 * Clarke, 2026-12-26: "Define the fix we want to know if it is doing it but not necessarily to
 * block it." So this WARNS and never blocks: it always exits 0, and a lookup that fails is
 * reported as "could not check", never as "not in use". 120 has the refusing version of these
 * checks (scripts/cutover-guard.mjs), because there the site is known to be live.
 *
 * It writes three things a person sees while the approval is still waiting:
 *   - a table on the run's page (GITHUB_STEP_SUMMARY)
 *   - a yellow note on the run (::warning::)
 *   - `headline` in GITHUB_OUTPUT, a fixed phrase the workflow puts in the name of the job
 *     that waits for the approval
 *
 * It reads public DNS and the public website only, and needs no secret. What it can't see: the
 * zone itself (126 lists it), and whether a page that answers is a real site or a parking page.
 *
 *   node scripts/live-domain-warning.mjs --workflow=701 --domain=x.org --changes-dns=true [--dry-run=true]
 *   node scripts/live-domain-warning.mjs --workflow=102 --domain=x.org --moves-nameservers=true
 *        [--records-preview-only=true] [--jump-start=true]
 *   node scripts/live-domain-warning.mjs --self-test
 */

import { appendFileSync, readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

import { followsAny } from './cutover-guard.mjs';
import { GH_PAGES_IPV4, GH_PAGES_IPV6, doh } from './preflight-cutover.mjs';

const DOMAIN = /^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}$/;
const NOT_CHECKED = 'COULD NOT CHECK if the domain is in use';

/** A page's title is a stranger's text on our public page: words only, and not many. */
export const clean = (text) =>
  text
    .replace(/&[#\w]+;/g, ' ')
    .replace(/[^\p{L}\p{N} .,'-]/gu, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, 60);

export function mailService(hosts) {
  if (hosts.some((h) => /(^|\.)google(mail)?\.com$/.test(h))) return 'Google';
  if (hosts.some((h) => /\.mail\.protection\.outlook\.com$|\.mx\.microsoft$/.test(h)))
    return 'Microsoft 365';
  return DOMAIN.test(hosts[0]) ? hosts[0] : 'another mail server';
}

/**
 * What the run does to a domain in this state.
 *   site: { state: used | github | none | unsure, detail }
 *   mail: { state: used | none | refused | unsure, service, follows }
 *   ns:   ffc | cloudflare | other | none | unsure
 */
export function judge(f) {
  const { workflow, site, mail, ns } = f;
  let siteStops = false;
  let mailStops = false;
  let reaches; // does anything visitors or mail use change in this run?
  let when = '';

  if (workflow === '701') {
    reaches = f.changesDns && ns !== 'other';
    siteStops = reaches && site.state === 'used';
    mailStops = reaches && mail.state === 'used' && mail.follows;
    when =
      'when the job "Point the domain at GitHub Pages" is approved (`cloudflare-prod-write`). It is the first approval, and the new website is only built after it';
  } else {
    // Records written into a zone people already read take effect at once. In any other zone they
    // wait for the nameservers.
    const atOnce = !f.recordsPreviewOnly && ['ffc', 'cloudflare', 'unsure'].includes(ns);
    // Cloudflare's own nameserver names don't say whose account the zone is in.
    const maybeOurs = atOnce && ns !== 'ffc';
    const byMove = f.movesNameservers && ns !== 'ffc';
    reaches = atOnce || byMove;
    // An empty new zone takes down a site that is already on GitHub too.
    const emptied = byMove && f.recordsPreviewOnly;
    siteStops = (reaches && site.state === 'used') || (emptied && site.state === 'github');
    mailStops = mail.state === 'used' && (byMove || (atOnce && mail.follows));
    when = !byMove
      ? 'when the job "Set the standard DNS records" is approved (`cloudflare-prod-write`), because the domain already uses this zone'
      : maybeOurs
        ? 'when the job "Set the standard DNS records" is approved (`cloudflare-prod-write`) if the domain already uses a zone in FFC\'s Cloudflare, and otherwise when the last job, "Move the nameservers", is approved (`whmcs-prod`). A move can take a day for everyone to see, and as long to undo'
        : 'when the last job, "Move the nameservers", is approved (`whmcs-prod`). It can take a day for everyone to see it, and as long to undo';
  }

  const stops = [siteStops && 'website', mailStops && 'email'].filter(Boolean);
  const used = [
    ['used', 'github'].includes(site.state) && 'website',
    mail.state === 'used' && 'email',
  ].filter(Boolean);
  const blind =
    site.state === 'unsure' || mail.state === 'unsure' || (ns === 'unsure' && used.length > 0);
  const level = stops.length ? 'warn' : blind && reaches ? 'unsure' : 'clear';
  const headline =
    level === 'warn'
      ? `WARNING: ${stops.join(' and ')} in use`
      : level === 'unsure'
        ? NOT_CHECKED
        : used.length
          ? `${used.join(' and ')} in use, not stopped by this run`
          : blind
            ? NOT_CHECKED
            : 'no website or email in use found';
  return { level, headline, stops, reaches, when, siteStops, mailStops };
}

function siteToday(site) {
  if (site.state === 'used') return `**In use.** ${site.detail}`;
  if (site.state === 'github') return `Already on GitHub Pages. ${site.detail}`;
  if (site.state === 'none') return 'Not in use: the domain has no website address';
  return `**Could not tell.** ${site.detail}`;
}

function mailToday(mail) {
  if (mail.state === 'used') return `**In use.** Mail goes to ${mail.service}`;
  if (mail.state === 'refused') return 'Not in use: the domain says it takes no mail';
  if (mail.state === 'none') return 'No mail record found';
  return '**Could not tell.** The mail records could not be read';
}

function siteEffect(f, v) {
  if (!v.reaches) return 'Nothing in this run';
  if (f.workflow === '701') {
    if (v.siteStops)
      return "Visitors stop seeing it. They get GitHub's 404 page, then the new starter site";
    if (f.site.state === 'github')
      return 'It stays on GitHub. Check that the site has no repository yet, or this makes a second one';
    return 'The domain is pointed at GitHub, where the new website goes';
  }
  if (v.siteStops)
    return f.recordsPreviewOnly
      ? 'Visitors stop seeing it: the standard records are only previewed, so the new zone can be empty'
      : "Visitors stop seeing it. They get GitHub's 404 page, unless a copy is already there";
  if (f.site.state === 'github') return 'It stays on GitHub';
  return 'The domain is pointed at GitHub';
}

function mailEffect(f, v) {
  if (!v.reaches) return 'Nothing in this run';
  if (v.mailStops && f.mail.follows)
    return 'Mail stops arriving: it is delivered to the website address, and that moves';
  if (v.mailStops) {
    const partly = f.listed
      ? `Only the standard ${f.listed} mail records are added`
      : 'No mail record is added';
    const jump = f.jumpStart ? ', and `jump_start` may copy some of the old ones' : '';
    return `Mail can stop arriving: the old records are not copied. ${partly}${jump}`;
  }
  if (f.mail.state === 'none' && f.site.state !== 'none')
    return 'With no mail record, any mail goes to the website address, and that moves. Ask the owner if anyone gets mail here';
  if (f.mail.state === 'unsure') return 'Mail can stop arriving, if there is any';
  return 'Nothing';
}

export function render(f, v) {
  const { domain } = f;
  const first =
    v.level === 'warn'
      ? `**WARNING: the ${v.stops.join(' and ')} of ${domain} ${v.stops.length > 1 ? 'are' : 'is'} in use today, and ${f.dryRun ? 'a live run would stop' : 'this run stops'} ${v.stops.length > 1 ? 'both' : 'it'}.**`
      : v.level === 'unsure'
        ? `**COULD NOT CHECK everything about ${domain}. Treat it as in use until somebody has looked.**`
        : v.reaches
          ? `Nothing found at ${domain} that this run would stop.`
          : `This run doesn't change what visitors or mail to ${domain} use today.`;
  const out = [
    `## Is ${domain} in use today?`,
    '',
    first,
    '',
    '| | Today | What a live run does to it |',
    '| --- | --- | --- |',
    `| Website | ${siteToday(f.site)} | ${siteEffect(f, v)} |`,
    `| Email | ${mailToday(f.mail)} | ${mailEffect(f, v)} |`,
    '',
  ];
  if (v.level !== 'clear') {
    out.push(
      `- **When it happens:** ${v.when}. Decline that approval and visitors and mail stay where they are.`,
    );
    out.push(
      f.workflow === '701'
        ? '- **To build the new site and leave the live one alone:** start 701 again with `skip_dns` ticked. Workflow 120 switches the domain later.'
        : "- **To keep everything working:** copy the old DNS records into FFC's Cloudflare first (110, then 128), compare them with 126, and move the nameservers after that.",
    );
    if (v.siteStops)
      out.push(
        "- **If the page that answers is only a registrar's parking page,** there is no website to lose.",
      );
  }
  if (f.workflow === '102' && v.mailStops && !f.mail.follows)
    out.push(
      "- This check can't see whether somebody has already copied the mail records. 126 lists what the zone holds.",
    );
  if (f.workflow === '701' && f.changesDns && f.ns === 'other')
    out.push(
      "- The domain's nameservers are not Cloudflare's, so the records 701 writes are not read by anyone yet.",
    );
  if (f.ns === 'unsure') out.push('- The nameservers could not be read.');
  if (f.ns === 'none')
    out.push('- The domain has no nameservers, so it may not be registered yet.');
  out.push('', 'This is a warning only. It never stops the run.');
  return out.join('\n');
}

/** Fetch one address, following it only while it stays on this domain. */
async function visit(url, domain) {
  const ours = new Set([domain, `www.${domain}`]);
  let at = url;
  for (let hop = 0; hop < 5; hop += 1) {
    const res = await fetch(at, {
      redirect: 'manual',
      signal: AbortSignal.timeout(12000),
      headers: { 'user-agent': 'Mozilla/5.0 (compatible; site-in-use-check)' },
    });
    const github = res.headers.has('x-github-request-id');
    const to = res.headers.get('location');
    if (res.status >= 300 && res.status < 400 && to) {
      await res.body?.cancel();
      const next = new URL(to, at);
      if (!ours.has(next.hostname)) return { status: res.status, github, forward: next.hostname };
      at = next.href;
      continue;
    }
    const html = (await res.text()).slice(0, 200000);
    return { status: res.status, github, title: /<title[^>]*>([^<]*)/i.exec(html)?.[1] || '' };
  }
  return { status: 310, github: false };
}

/** Turn what the four addresses answered into one state. */
export function siteState({ ips, dnsError, answers }) {
  if (dnsError) return { state: 'unsure', detail: 'Public DNS could not be read' };
  if (!ips.length) return { state: 'none', detail: '' };
  const say = (a) =>
    a.forward
      ? `It forwards visitors to ${clean(a.forward)}`
      : clean(a.title || '')
        ? `The page is called "${clean(a.title)}"`
        : 'A page answers, with no title';
  // A page that wants a password, or turns robots away, is still a website.
  const works = (a) => a.status < 400 || [401, 403, 405, 429].includes(a.status);
  const used = answers.find((a) => works(a) && !a.github);
  if (used) return { state: 'used', detail: say(used) };
  const github =
    answers.find((a) => a.github && works(a)) ||
    answers.find((a) => a.github) ||
    (ips.every((ip) => GH_PAGES_IPV4.has(ip) || GH_PAGES_IPV6.has(ip)) && { status: 0 });
  if (github)
    return {
      state: 'github',
      detail: works(github) && github.status ? say(github) : 'It shows an error page now',
    };
  const status = answers.find((a) => a.status)?.status;
  return {
    state: 'unsure',
    detail: status
      ? `It has a website address, but that answers with an error (${status})`
      : 'It has a website address, but nothing answers there',
  };
}

async function readSite(domain) {
  const names = [domain, `www.${domain}`];
  const ips = [];
  try {
    for (const name of names)
      for (const [type, number] of [
        ['A', 1],
        ['AAAA', 28],
      ])
        for (const r of await doh(name, type))
          if (r.type === number) ips.push(r.data.toLowerCase());
  } catch {
    return siteState({ ips, dnsError: true, answers: [] });
  }
  if (!ips.length) return siteState({ ips, answers: [] });
  const answers = await Promise.all(
    ['https', 'http'].flatMap((scheme) =>
      names.map((name) =>
        visit(`${scheme}://${name}/`, domain).catch(() => ({ status: 0, github: false })),
      ),
    ),
  );
  return siteState({ ips, answers: answers.map((a) => (a.status ? a : { ...a, status: 599 })) });
}

async function readMail(domain) {
  try {
    const hosts = (await doh(domain, 'MX'))
      .filter((r) => r.type === 15)
      .map((r) => (r.data.toLowerCase().split(/\s+/)[1] || '').replace(/\.$/, ''));
    if (!hosts.length) return { state: 'none' };
    if (hosts.every((h) => !h)) return { state: 'refused' };
    const real = hosts.filter(Boolean);
    const site = new Set([domain, `www.${domain}`]);
    let follows = false;
    for (const host of real) follows ||= await followsAny(host, site);
    return { state: 'used', service: mailService(real), follows };
  } catch {
    return { state: 'unsure' };
  }
}

export function nameservers(names) {
  if (!names.length) return 'none';
  if (names.every((n) => /^ns[12]\.freeforcharity\.org$/i.test(n))) return 'ffc';
  return names.some((n) => /\.ns\.cloudflare\.com$|^ns[12]\.freeforcharity\.org$/i.test(n))
    ? 'cloudflare'
    : 'other';
}

async function readNameservers(domain) {
  try {
    return nameservers((await doh(domain, 'NS')).filter((r) => r.type === 2).map((r) => r.data));
  } catch {
    return 'unsure';
  }
}

/** The provider 102 writes mail records for: only a domain on this list gets any. */
function listedProvider(domain) {
  const list = JSON.parse(readFileSync('data/mail-providers.json', 'utf8')).domains || {};
  return { google: 'Google', microsoft365: 'Microsoft 365' }[list[domain]] || '';
}

async function selfTest() {
  const { default: assert } = await import('node:assert/strict');
  const live = {
    domain: 'x.org',
    site: { state: 'used', detail: 'The page is called "X"' },
    mail: { state: 'used', service: 'Google', follows: false },
    ns: 'other',
    listed: '',
  };
  const on102 = { ...live, workflow: '102', movesNameservers: true };
  const on701 = { ...live, workflow: '701', changesDns: true, ns: 'ffc' };
  const none = { site: { state: 'none' }, mail: { state: 'none' } };
  const github = { state: 'github', detail: 'It shows an error page now' };
  const cases = [
    ['102 on a live domain', on102, 'warn', 'WARNING: website and email in use'],
    ['102 on an unused domain', { ...on102, ...none }, 'clear', 'no website or email in use found'],
    ['102 with email only', { ...on102, site: none.site }, 'warn', 'WARNING: email in use'],
    [
      '102 that leaves the nameservers alone',
      { ...on102, movesNameservers: false },
      'clear',
      'website and email in use, not stopped by this run',
    ],
    [
      '102 on a zone FFC already runs changes the website at once',
      { ...on102, ns: 'ffc', movesNameservers: false },
      'warn',
      'WARNING: website in use',
    ],
    [
      '102 with its records only previewed moves to an empty zone',
      { ...on102, site: github, mail: none.mail, recordsPreviewOnly: true },
      'warn',
      'WARNING: website in use',
    ],
    ['102 on a site already on GitHub', { ...on102, site: github, mail: none.mail }, 'clear', null],
    [
      '102 when the site does not answer',
      { ...on102, ...none, site: { state: 'unsure', detail: '' } },
      'unsure',
      NOT_CHECKED,
    ],
    [
      '102 when mail could not be read',
      { ...on102, ...none, mail: { state: 'unsure' } },
      'unsure',
      NOT_CHECKED,
    ],
    ['701 on a live domain keeps mail', on701, 'warn', 'WARNING: website in use'],
    [
      '701 where mail follows the website',
      { ...on701, mail: { ...live.mail, follows: true } },
      'warn',
      'WARNING: website and email in use',
    ],
    [
      '701 with skip_dns',
      { ...on701, changesDns: false },
      'clear',
      'website and email in use, not stopped by this run',
    ],
    ['701 with nameservers elsewhere', { ...on701, ns: 'other' }, 'clear', null],
    ['701 with nameservers unread', { ...on701, ns: 'unsure' }, 'warn', 'WARNING: website in use'],
    ['701 on an unused domain', { ...on701, ...none }, 'clear', 'no website or email in use found'],
  ];
  for (const [name, f, level, headline] of cases) {
    const v = judge(f);
    assert.equal(v.level, level, name);
    if (headline) assert.equal(v.headline, headline, name);
    const text = render(f, v);
    assert.match(text, /never stops the run/, name);
    assert.equal(/WARNING/.test(text), level === 'warn', name);
    assert.doesNotMatch(text, /undefined|null|\bfalse\b/, name);
    // The headline goes into a job name: fixed words, nothing read from the domain.
    assert.match(v.headline, /^[A-Za-z ,:]+$/, name);
  }
  const said = (f) => render(f, judge(f));
  assert.match(said(on102), /No mail record is added/);
  assert.match(said({ ...on102, listed: 'Google' }), /Only the standard Google mail records/);
  assert.match(said(on102), /last job, "Move the nameservers"/);
  assert.match(said({ ...on102, ns: 'cloudflare' }), /if the domain already uses a zone in FFC's/);
  assert.match(said({ ...on102, ns: 'ffc' }), /because the domain already uses this zone/);
  assert.match(said({ ...on102, ...none, ns: 'none' }), /may not be registered/);
  assert.match(said(on701), /first approval/);
  assert.match(said({ ...on701, dryRun: true }), /a live run would stop it/);

  const at = (answers, ips = ['203.0.113.9']) => siteState({ ips, answers }).state;
  assert.equal(at([{ status: 200, title: 'Hi' }]), 'used');
  assert.equal(at([{ status: 403 }]), 'used', 'a site that turns robots away');
  assert.equal(at([{ status: 599 }, { status: 301, forward: 'y.org' }]), 'used');
  assert.equal(at([{ status: 599 }]), 'unsure', 'no answer is not "not in use"');
  assert.equal(at([{ status: 522 }]), 'unsure');
  assert.equal(at([{ status: 200, github: true }]), 'github');
  assert.equal(at([{ status: 599 }], [...GH_PAGES_IPV4]), 'github');
  assert.equal(at([{ status: 200, github: true }, { status: 200 }]), 'used', 'www is elsewhere');
  assert.equal(at([], []), 'none');
  assert.equal(siteState({ ips: [], dnsError: true, answers: [] }).state, 'unsure');
  assert.equal(clean('A | B</td> [x](http://e.vil) `c`\n::error::'), 'A B td x http e.vil c error');
  assert.equal(mailService(['aspmx.l.google.com']), 'Google');
  assert.equal(mailService(['x-org.mail.protection.outlook.com']), 'Microsoft 365');
  assert.equal(mailService(['a|b']), 'another mail server');
  assert.equal(nameservers(['ns1.freeforcharity.org', 'ns2.freeforcharity.org']), 'ffc');
  assert.equal(nameservers(['ada.ns.cloudflare.com']), 'cloudflare');
  assert.equal(nameservers(['ns1.oldhost.com']), 'other');
  assert.equal(nameservers([]), 'none');
  console.log(`self-test OK (${cases.length} cases)`);
}

async function main() {
  const arg = (name) =>
    process.argv.find((a) => a.startsWith(`--${name}=`))?.slice(name.length + 3) || '';
  if (process.argv.includes('--self-test')) return selfTest();

  const publish = (text, headline, note) => {
    console.log(text);
    if (process.env.GITHUB_STEP_SUMMARY)
      appendFileSync(process.env.GITHUB_STEP_SUMMARY, `${text}\n`);
    if (process.env.GITHUB_OUTPUT)
      appendFileSync(process.env.GITHUB_OUTPUT, `headline=${headline}\n`);
    if (note) console.log(`::warning title=Is this domain in use?::${note}`);
  };

  const domain = arg('domain')
    .trim()
    .toLowerCase()
    .replace(/^\.+|\.+$/g, '');
  try {
    if (!DOMAIN.test(domain)) throw new Error('that is not a domain name');
    const [site, mail, ns] = await Promise.all([
      readSite(domain),
      readMail(domain),
      readNameservers(domain),
    ]);
    const f = {
      workflow: arg('workflow'),
      domain,
      site,
      mail,
      ns,
      dryRun: arg('dry-run') === 'true',
      changesDns: arg('changes-dns') === 'true',
      movesNameservers: arg('moves-nameservers') === 'true',
      recordsPreviewOnly: arg('records-preview-only') === 'true',
      jumpStart: arg('jump-start') === 'true',
      listed: listedProvider(domain),
    };
    const v = judge(f);
    const note =
      v.level === 'warn'
        ? `The ${v.stops.join(' and ')} of ${domain} ${v.stops.length > 1 ? 'are' : 'is'} in use today, and a live run stops ${v.stops.length > 1 ? 'both' : 'it'}. See the table on the run's page before you approve.`
        : v.level === 'unsure'
          ? `Could not check whether ${domain} is in use. See the run's page before you approve.`
          : '';
    publish(render(f, v), v.headline, note);
  } catch (err) {
    // The value is not repeated: anything can be typed into the form or an issue.
    console.error(err?.message || err);
    publish(
      '## Is the domain in use today?\n\n**COULD NOT CHECK. Treat it as in use until somebody has looked.** This is a warning only. It never stops the run.',
      NOT_CHECKED,
      "Could not check whether the domain is in use. See the run's page before you approve.",
    );
  }
}

if (import.meta.url === pathToFileURL(process.argv[1] || '').href)
  main().catch((err) => {
    console.error(err?.message || err);
    process.exitCode = process.argv.includes('--self-test') ? 1 : 0;
  });
