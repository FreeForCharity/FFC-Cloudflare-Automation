#!/usr/bin/env node
/**
 * integrate-clone-into-nextjs.mjs — wire a static site clone (produced by
 * clone-site-static.mjs) into an FFC-EX Next.js repo so that `next build`
 * (output: 'export') serves the exact cloned WordPress visuals.
 *
 * The FFC-EX repos are Next.js apps with `output: 'export'`: at build time Next
 * renders the routes under src/app AND copies everything in public/ verbatim
 * into out/. We exploit the second half: drop the clone into public/ so the
 * export ships the faithful clone. Next refuses to build when a public/ file and
 * an app route resolve to the same path (e.g. public/contact/index.html vs
 * src/app/contact/page.tsx), so we move the template's page routes aside into a
 * backup folder (nothing is deleted; it stays in git history and the backup).
 *
 * The end state is a repo with **zero app routes**, which is correct and
 * supported: the site is public/, and any surviving route would both risk
 * colliding with a cloned path and export a stray page into the published site.
 *
 * Read-only against the network; only touches the given repo working tree.
 *
 * Usage:
 *   node scripts/integrate-clone-into-nextjs.mjs \
 *     --clone <cloneSiteRoot> --repo <nextRepoDir> --domain <apexDomain>
 *   node scripts/integrate-clone-into-nextjs.mjs --self-test
 */
import { injectFfcFooter } from './ffc-footer-lib.mjs';
import { defaultRepoName, ensureManageThisSiteReadme } from './manage-this-site-lib.mjs';
import {
  applyCloneCleanup,
  readRoutablePages,
  relativizeStaticLinks,
  uniformPagesFinding,
} from './clone-cleanup-lib.mjs';
import {
  cpSync,
  rmSync,
  mkdirSync,
  mkdtempSync,
  existsSync,
  readdirSync,
  statSync,
  renameSync,
  writeFileSync,
  readFileSync,
} from 'node:fs';
import { join, relative, dirname, sep, resolve } from 'node:path';
import { tmpdir } from 'node:os';
import { fileURLToPath } from 'node:url';
import { spawnSync } from 'node:child_process';

function arg(name, def) {
  const i = process.argv.indexOf(`--${name}`);
  return i > -1 && process.argv[i + 1] ? process.argv[i + 1] : def;
}

const PAGE = /^page\.(tsx|ts|jsx|js)$/;

/**
 * Names at the ROOT of `public/` that must NOT be carried across the wipe.
 *
 * Everything else directly under `public/` is carried, because the template
 * ships eight files there and the named list this replaces tracked three of
 * them. Measured on FFC-EX-newheightseducation.org, whose `public/` root at
 * the template commit held `_headers`, `security.txt`, `favicon.ico`,
 * `icon.png`, `apple-icon.png`, `android-chrome-192x192.png`,
 * `android-chrome-512x512.png` and `web-app-manifest-512x512.png`. The wipe
 * kept the first two and deleted the other six, so the migrated site lost
 * every icon it publishes — the browser tab, the iOS home screen, the web app
 * manifest — and nothing failed, because an icon 404 is not a broken link in
 * any markup the gates crawl.
 *
 * This is the same lesson `PRESERVED_PUBLIC_DIRS` already records one level
 * down, and recording it there did not fix it here: a snapshot of the template
 * stops tracking the template. So the rule is inverted. What survives is
 * "whatever the template has", and what needs naming is the short list of
 * names THIS PIPELINE owns — a list that cannot drift, because this repo is
 * what writes them.
 */
export const UNCARRIED_PUBLIC_ROOT_FILES = [
  // The capture's own inventory, written into the clone root by
  // `capture-wordpress-api.mjs` and copied per-host by 706. A previous run's
  // copy MUST NOT survive into a run that captured a different set of hosts:
  // `convert-clone-to-routes` reads `wp-capture-report.json` as the page
  // inventory, and `verify-reused-capture` reads every
  // `wp-capture-report.<label>.json` in the directory. A stale one is not a
  // lost icon, it is a wrong answer about what was captured.
  /^wp-capture-report(\.[^/]+)?\.json$/,
  // HTML, which the template never ships at this root: `public/` holds assets
  // only -- zero HTML -- and every page is a route under `src/app`. So HTML
  // here is a PREVIOUS run's captured page, which is pipeline output by the
  // same argument as the report above.
  //
  // Raised by review against the first version of this rule, which carried it.
  // The stated consequence was wrong -- `convert-clone-to-routes` removes
  // every `*/index.html` it converts, and `exit(1)`s on any unrouted HTML left
  // under `public/`, so a resurrected page could not reach a visitor. The cost
  // is the other one: a stale `foo.html` is not `*/index.html`, so it is
  // neither converted nor removed, and it fails the conversion of a site it
  // has nothing to do with, after the crawl has already been paid for.
  /\.x?html?$/i,
  // CNAME is governed by its own step, which keeps the repo's own CNAME and
  // otherwise writes none until the 120 cutover — so carrying it here would make the "clone wins on a
  // collision" rule below false for exactly one entry. That is the right
  // behaviour for CNAME (the published domain is an FFC deployment decision,
  // not content captured from the source site), and the wrong thing to express
  // through a mechanism that promises the opposite. Behaviour-neutral on its
  // own, since the explicit write lands either way; it is here so the
  // mechanism's promise stays true of everything the mechanism handles.
  /^CNAME$/,
];

/** Is this root-level name one the pipeline owns rather than the template's? */
export function isUncarriedPublicRootFile(name) {
  return UNCARRIED_PUBLIC_ROOT_FILES.some((re) => re.test(name));
}

/**
 * Template ASSET directories that must survive the wipe, listed as directories
 * rather than as filenames.
 *
 * The template's own components reference these by absolute path — measured on
 * FFC-EX-newheightseducation.org, 19 assets across 12 files under `src/`. The
 * wipe deleted every one of them, and the template code that names them
 * survives integration, so each became a 404 in the export.
 *
 * Run 35698011512 is what made this visible: three of them
 * (`Images/figma-hero-img.webp`, `Images/logo.webp`, `Svgs/footerImage.svg`)
 * failed the self-containment gate. The other sixteen were equally deleted and
 * simply sat on pages that run's crawl did not reach — so the observed count
 * was a property of the crawl, not of the damage.
 *
 * ORDER OF DISCOVERY MATTERS HERE. Every earlier delivery of this site died at
 * the publishable-size gate, which runs BEFORE the self-containment gate, so
 * this defect was unreachable rather than absent. It has been in every
 * integration since `public/` started being wiped.
 *
 * Listed as DIRECTORIES on purpose. A filename list is what failed: the
 * template gains and renames assets, and a list of names silently stops
 * tracking it — which is exactly how nineteen live references came to point at
 * deleted files with nothing failing until a gate happened to crawl the right
 * page. A directory tracks the template instead of a snapshot of it.
 *
 * Small enough to hold in memory: 380 KB across 20 files, measured.
 *
 * DIRECTORIES stay a named list while root FILES are carried wholesale, and
 * the asymmetry is the size of what each sweep can pick up. The template's
 * `public/` root is eight small files (~525 KB in total, almost all of it one
 * favicon); its directories are unbounded, and a rule that swept them all
 * would carry `public/videos/mission-video.mp4` — 5.7 MB — into every
 * migration. That video is referenced only from `src/components/home-page/`,
 * whose page 706 parks in `_disabled_template_routes/`, so after an
 * integration nothing can reach it. Carrying it would be 5.7 MB of dead weight
 * charged against the publishable-size gate on every charity site.
 *
 * `.well-known` earns its place the other way: `security.txt` under it is what
 * the target repo's own drift check fails on, and it is the artifact FFC
 * requires so a charity site has a way to receive vulnerability reports. It is
 * listed as a directory rather than as `.well-known/security.txt` for the same
 * reason the other two are — a path is a snapshot, a directory tracks.
 */
export const PRESERVED_PUBLIC_DIRS = ['Images', 'Svgs', '.well-known'];

/**
 * Read the preserved files before the wipe. Missing ones are simply absent.
 *
 * Directory entries are expanded to one map entry per file, so the
 * clone-wins-on-collision rule below stays per-file: a captured site that
 * happens to ship `Images/logo.webp` keeps its own, and the rest of the
 * template's directory still comes back.
 */
export function readPreservedPublicFiles(publicDir) {
  const kept = new Map();
  if (!existsSync(publicDir)) return kept;
  for (const e of readdirSync(publicDir, { withFileTypes: true })) {
    if (!e.isFile() || isUncarriedPublicRootFile(e.name)) continue;
    kept.set(e.name, readFileSync(join(publicDir, e.name)));
  }
  for (const dir of PRESERVED_PUBLIC_DIRS) {
    const root = join(publicDir, dir);
    if (!existsSync(root)) continue;
    const walk = (abs) => {
      for (const e of readdirSync(abs, { withFileTypes: true })) {
        const child = join(abs, e.name);
        if (e.isDirectory()) walk(child);
        else if (e.isFile()) {
          // Forward slashes: these keys are compared against clone paths and
          // printed in the report, and `relative` spells them with `\` on the
          // Windows host this repo's own Conductor runs on.
          kept.set(relative(publicDir, child).split(sep).join('/'), readFileSync(child));
        }
      }
    };
    walk(root);
  }
  return kept;
}

/**
 * Put them back after the clone lands.
 *
 * The clone wins on a genuine collision: if the captured site shipped its own
 * file at that path it is the site's content, and overwriting it with the
 * template's would be the migration editing the charity's site.
 */
export function restorePreservedPublicFiles(publicDir, kept) {
  const restored = [];
  for (const [rel, buf] of kept) {
    const dest = join(publicDir, rel);
    if (existsSync(dest)) continue;
    mkdirSync(dirname(dest), { recursive: true });
    writeFileSync(dest, buf);
    restored.push(rel);
  }
  return restored;
}

/** httrack bookkeeping that must not become part of public/. */
function cleanCloneCruft(clone) {
  const cruft = ['hts-cache', 'backblue.gif', 'fade.gif', 'cdn-cgi', 'index.html.tmp'];
  for (const c of cruft) {
    const p = join(clone, c);
    if (existsSync(p)) rmSync(p, { recursive: true, force: true });
  }
  // httrack leaves a hash-named cache dir (16 hex chars) at the root — drop it.
  for (const e of readdirSync(clone)) {
    if (/^[0-9a-f]{16}$/.test(e) && statSync(join(clone, e)).isDirectory()) {
      rmSync(join(clone, e), { recursive: true, force: true });
    }
  }
}

/**
 * Remove the dead `_clone-host` sentinel written by earlier runs of this script.
 *
 * It existed to "guarantee at least one valid route remains so `next build`
 * succeeds", but **underscore-prefixed folders are private in the App Router**
 * and are excluded from routing entirely — so it never produced a route and
 * never provided that guarantee. Every FFC-EX build that has ever succeeded did
 * so with zero app routes, which is the decisive evidence that the guarantee was
 * never needed. Verified directly on Next 16.2.12: with the sentinel present the
 * route table is just the framework's `/404`, and with `src/app` holding only
 * `layout.tsx` the build and export still succeed.
 *
 * Left in place it is dead weight carrying a false claim about a build
 * invariant, which is worse than nothing for anyone debugging the pipeline.
 * Removing it here also cleans the repos where 702 already committed it.
 *
 * Runs before disableTemplatePages() so the sentinel is deleted outright rather
 * than filed into the backup as if it were a real template route. Earlier runs
 * did exactly that (this script recreated the sentinel after disabling pages),
 * so the backup copy is swept too. See #901.
 */
function removeDeadSentinel(appDir, backupDir) {
  const removed = [];
  for (const dir of [join(appDir, '_clone-host'), join(backupDir, '_clone-host')]) {
    if (existsSync(dir)) {
      rmSync(dir, { recursive: true, force: true });
      removed.push(dir);
    }
  }
  return removed;
}

/**
 * Templates written verbatim into the charity repo, and where they land.
 *
 * They live as real files rather than string literals so they are reviewable,
 * type-checked by the receiving repo's own CI, and formatted in that repo's
 * Prettier style (no semicolons) — which is why `.prettierignore` here excludes
 * them from this repo's own formatter.
 */
const CLONE_SOURCE_FILES = [
  ['clone-sitemap.ts', join('src', 'app', 'sitemap.ts')],
  ['clone-sitemap.test.ts', join('__tests__', 'app', 'sitemap.test.ts')],
];

/**
 * Replace the template's route-derived sitemap with one derived from the clone.
 *
 * The FFC template builds `/sitemap.xml` from a hand-maintained list of
 * `src/app/**` routes, and guards it with a unit test that diffs that list
 * against the filesystem. Both are correct for a repo whose pages are app
 * routes, and both are wrong the moment this script runs: every template route
 * is moved into `_disabled_template_routes/` precisely so the captured pages do
 * not collide with them, so the sitemap ends up advertising eight routes that
 * no longer exist and none of the several hundred pages that do — and its test
 * fails comparing that list against an empty directory.
 *
 * The replacement derives the list from `public/` at build time. Note this is
 * not "delete the failing test": the module under test is replaced in the same
 * step, the test is replaced with one asserting the same property (the sitemap
 * cannot silently fall behind what is published) against where the pages now
 * live, and it covers every captured page rather than eight template ones.
 *
 * Skipped entirely on a repo that has no `src/app/sitemap.ts` — an FFC-EX repo
 * that does not carry the template's sitemap has nothing here to correct, and
 * writing one in would be inventing a route it never asked for.
 */
/**
 * The clone sitemap imports `siteUrl`/`siteConfig` from `@/lib/site.config`,
 * which the current template ships. FFC-EX repos scaffolded before that file
 * existed (the 2026-05 wave) carry the template sitemap but no site.config, so
 * the clone build failed with "Can't resolve '@/lib/site.config'" on every one
 * of them (2026-12-06, five HostPapa sites). Write a minimal one only when the
 * repo has none; an existing site.config is the charity's and is never touched.
 */
const SITE_CONFIG_NAMES = [
  'site.config.ts',
  'site.config.tsx',
  'site.config.js',
  'site.config.mjs',
];
function ensureSiteConfig(repo, domain) {
  const libDir = join(repo, 'src', 'lib');
  if (SITE_CONFIG_NAMES.some((n) => existsSync(join(libDir, n)))) return null;
  const host = String(domain || '')
    .trim()
    .toLowerCase();
  if (!/^[a-z0-9.-]+$/.test(host)) {
    throw new Error(
      `refusing to write site.config for an invalid domain: ${JSON.stringify(domain)}`,
    );
  }
  mkdirSync(libDir, { recursive: true });
  writeFileSync(
    join(libDir, 'site.config.ts'),
    [
      '// Written by integrate-clone-into-nextjs.mjs because this repo had no site.config.',
      '// It exists only so the clone-derived sitemap can build absolute URLs.',
      `export const siteConfig = { url: 'https://${host}' }`,
      '',
      "export function siteUrl(path = '/'): string {",
      "  const base = siteConfig.url.replace(/\\/$/, '')",
      "  const p = path.startsWith('/') ? path : `/${path}`",
      "  return p === '/' ? `${base}/` : `${base}${p}`",
      '}',
      '',
    ].join('\n'),
  );
  return 'src/lib/site.config.ts';
}

/**
 * A repo made by 720 from the template still carries the template's identity in
 * src/lib/site.config.ts: FFC's name, EIN, phone, addresses and email. A copy
 * PR then shows Free For Charity as the charity on every policy page, and the
 * drift check fails because public/CNAME names the domain while siteConfig.url
 * names the template's (emc, exceptionalriders, harmony, five Krystal copies,
 * cvrs-us; 2026-12-06). When the config still holds that identity, name the
 * cloned site, point url at the domain, and blank what only FFC can claim. The
 * permanent supportedBy credit is kept. A config the charity has edited (no
 * FFC EIN and not named Free For Charity) is never touched.
 */
const FFC_TEMPLATE_IDENTITY = /46-?2471893|name:\s*['"]Free For Charity['"]/;

function codePoint(raw, n) {
  return n > 0 && n <= 0x10ffff ? String.fromCodePoint(n) : raw;
}

function decodeEntities(t) {
  return (
    String(t)
      // Scraped HTML: an out-of-range or NUL code point stays as written.
      .replace(/&#x([0-9a-f]+);/gi, (m, h) => codePoint(m, parseInt(h, 16)))
      .replace(/&#(\d+);/g, (m, d) => codePoint(m, Number(d)))
      .replace(/&amp;/g, '&')
      .replace(/&apos;/g, "'")
      .replace(/&quot;/g, '"')
      .replace(/&ndash;|&mdash;/g, '-')
      .replace(/&nbsp;/g, ' ')
      .replace(/[–—]/g, '-')
      .replace(/’/g, "'")
      .replace(/\s+/g, ' ')
      .trim()
  );
}

function metaContent(html, attr, value) {
  const a = new RegExp(
    `<meta[^>]+${attr}=["']${value}["'][^>]*content=(?:"([^"]*)"|'([^']*)')`,
    'i',
  ).exec(html);
  const b = new RegExp(
    `<meta[^>]+content=(?:"([^"]*)"|'([^']*)')[^>]*${attr}=["']${value}["']`,
    'i',
  ).exec(html);
  const m = a || b;
  return m ? decodeEntities(m[1] ?? m[2]) : '';
}

// Page names a WordPress front page is often called; never a charity's name
// ("Who We Are" named educationandempowerment.org's copy, 2026-12-06).
const GENERIC_PAGE_NAME =
  /^(home|home ?page|welcome|about|about us|who we are|our mission|mission|our story|contact|contact us|index)$/i;

const compact = (t) =>
  String(t)
    .toLowerCase()
    .replace(/[^a-z0-9]/g, '');

export function cloneSiteName(html, domain) {
  const og = metaContent(html, 'property', 'og:site_name');
  if (og && !GENERIC_PAGE_NAME.test(og)) return og;
  const title = /<title[^>]*>([^<]+)<\/title>/i.exec(html);
  if (title) {
    // WordPress titles read "Page - Site"; the home page's is often "Site - Tagline"
    // or "Home - Site". Never name a charity "Home" or "Who We Are".
    const parts = decodeEntities(title[1])
      .split(/\s+[-|:\u00b7\u00bb\u2022]\s+/)
      // A title that starts or ends with a separator ("| Facing Giants") keeps
      // it on the edge part; trim it so the separator is never the name.
      .map((x) => x.replace(/^[\s\-|:\u00b7\u00bb\u2022]+|[\s\-|:\u00b7\u00bb\u2022]+$/g, ''))
      .map((x) => x.replace(/^welcome to (the )?/i, (m, the) => (the ? 'The ' : '')).trim())
      .filter((x) => x && !GENERIC_PAGE_NAME.test(x));
    // The part the domain spells out wins (Education and Empowerment for
    // educationandempowerment.org), whichever side of the separator it sits.
    const stem = compact(
      String(domain)
        .replace(/^www\./i, '')
        .replace(/\.[^.]+$/, ''),
    );
    // Of the parts that match, the full name wins over a slogan or a fragment:
    // exactly the domain, then a part that starts with it ("Kids First
    // Foundation"), then the longest part the domain contains, then any other.
    const rank = (x) => {
      const c = compact(x);
      if (c.length < 4 || stem.length < 4) return null;
      if (c === stem) return [0, 0];
      if (c.startsWith(stem)) return [1, c.length];
      if (stem.includes(c)) return [2, -c.length];
      if (c.includes(stem)) return [3, c.length];
      return null;
    };
    const spelled = parts
      .map((x) => ({ x, r: rank(x) }))
      .filter((p) => p.r)
      .sort((a, b) => a.r[0] - b.r[0] || a.r[1] - b.r[1])[0]?.x;
    if (spelled) return spelled;
    if (parts.length) return parts[0];
  }
  return domain;
}

/**
 * A tagline: the site's own short lead, else the name. When siteDescription
 * padded a short phrase ("<lead>. The website of <name> at <host>."), the lead
 * is the phrase; otherwise it is the description's first sentence. A lead that
 * is just the name, under 12 characters (an abbreviation like "St." cut it) or
 * over 90 falls back to the name, so tagline never repeats the name or reads as
 * a fragment (emc, 2026-12-06).
 */
export function cloneSiteTagline(description, name) {
  const d = String(description);
  const pad = d.indexOf(` The website of ${name} at `);
  const lead = (pad >= 0 ? d.slice(0, pad) : (/^(.+?[.!?])(\s|$)/.exec(d) || [, d])[1])
    .trim()
    .replace(/\.$/, '');
  return lead.length >= 12 && lead.length <= 90 && compact(lead) !== compact(name) ? lead : name;
}

const TOP_KEY_END = '(?=\\n  [A-Za-z_]+\\??:|\\n\\}|\\n  \\/\\/)';
function setTopLevelKey(src, key, value) {
  // A top-level key sits at two-space indent; its value runs to the next one.
  const re = new RegExp(`\\n  ${key}:[\\s\\S]*?${TOP_KEY_END}`);
  // A string too long for one 100-column line goes on its own line, as prettier
  // would put it, so the target repo's format check stays green.
  const one = `  ${key}: ${value},`;
  const line = one.length > 100 && /^['"]/.test(value) ? `  ${key}:\n    ${value},` : one;
  return re.test(src) ? src.replace(re, () => `\n${line}`) : src;
}

const PENDING_FIELDS = [
  'email',
  'phone',
  'address',
  'ein',
  'guidestar',
  'social',
  'team',
  'donationUrl',
  'volunteerUrl',
];
function dropTopLevelKey(src, key) {
  return src.replace(new RegExp(`\\n  ${key}:[\\s\\S]*?${TOP_KEY_END}`), '');
}

// The template's FFC identity, as check-drift.mjs names it.
const FFC_IDENTITY_IN_SOURCE =
  /Free For Charity|freeforcharity\.org|46-?2471893|520[\s.-]?222[\s.-]?8104/i;

function remainingFfcIdentity(repo) {
  const hits = [];
  const walk = (dir) => {
    if (!existsSync(dir)) return;
    for (const e of readdirSync(dir, { withFileTypes: true })) {
      const p = join(dir, e.name);
      if (e.isDirectory()) walk(p);
      else if (/\.(t|j)sx?$/.test(e.name) && !/site\.config\./.test(e.name)) {
        if (FFC_IDENTITY_IN_SOURCE.test(readFileSync(p, 'utf8')))
          hits.push(relative(repo, p).split(sep).join('/'));
      }
    }
  };
  for (const d of ['app', 'components', 'data']) walk(join(repo, 'src', d));
  return hits;
}

/**
 * The first body paragraph long enough to describe the site, as plain text cut
 * at a sentence (or word) end within 200 characters; '' when there is none.
 */
function firstParagraphText(html) {
  const body = String(html)
    .replace(/<(script|style|noscript|header|nav|footer)(?=[\s>/])[\s\S]*?<\/\1>/gi, ' ')
    .replace(/<!--[\s\S]*?-->/g, ' ');
  const named = {
    rsquo: "'",
    lsquo: "'",
    ldquo: '"',
    rdquo: '"',
    hellip: '...',
    lt: '<',
    gt: '>',
    copy: '©',
  };
  for (const m of body.matchAll(/<p(?=[\s>])[^>]*>([\s\S]*?)<\/p>/gi)) {
    const t = decodeEntities(
      m[1]
        .replace(/<[^>]+>/g, ' ')
        .replace(
          /&(rsquo|lsquo|ldquo|rdquo|hellip|lt|gt|copy);/gi,
          (_, n) => named[n.toLowerCase()],
        ),
    );
    if (t.length < 60 || /cookie|©|copyright|all rights reserved/i.test(t)) continue;
    if (t.length <= 200) return t;
    const cut = t.slice(0, 200);
    const end = cut.lastIndexOf('. ');
    const out = end >= 60 ? cut.slice(0, end + 1) : `${cut.slice(0, cut.lastIndexOf(' '))}...`;
    if (out.length >= 60) return out;
  }
  return '';
}

/**
 * Words the site says about itself, for description, mission and tagline. The
 * template's metadata test wants a description over 50 characters, so a bare
 * name is not enough (emc-professional.com, 2026-12-06): use the meta or
 * og:description, else the first real paragraph of the home page, else the
 * longest of those with the site's address added.
 */
function siteDescription(html, name, host) {
  const candidates = [
    metaContent(html, 'name', 'description'),
    metaContent(html, 'property', 'og:description'),
    firstParagraphText(html),
  ];
  const good = candidates.find((c) => c.length > 50);
  if (good) return good;
  const best = candidates.reduce((a, c) => (c.length > a.length ? c : a), '');
  const lead = best.replace(/[.\s]+$/, '') || name;
  const text = `${lead}. The website of ${name} at ${host}.`;
  // A short name and domain can still fall under 51 characters.
  return text.length > 50 ? text : `${text} Official website: https://${host}/.`;
}

const PAGES_ORIGIN = 'https://freeforcharity.github.io';

/**
 * Where the site is served until and after cutover, as the template's drift
 * check reads it: with public/CNAME, at the custom domain's root; without one,
 * on the shared github.io origin under the repo's project path. The path comes
 * from the repo's own scripts/check-drift.mjs so the copy agrees with its CI.
 */
export function publishedOrigin(repo, host, cname) {
  if (cname) return { origin: `https://${cname}`, path: '' };
  let path = `/FFC-EX-${host}`;
  const drift = join(repo, 'scripts', 'check-drift.mjs');
  if (existsSync(drift)) {
    const m = /GITHUB_PAGES_PROJECT_PATH\s*=\s*['"](\/[A-Za-z0-9._-]+)['"]/.exec(
      readFileSync(drift, 'utf8'),
    );
    if (m) path = m[1];
  }
  return { origin: PAGES_ORIGIN, path };
}

/**
 * A Footer-Only template child's scripts/check-drift.mjs keeps the template's
 * own GITHUB_PAGES_PROJECT_PATH ('/FFC-IN-Footer_Only_Template'). Without a
 * CNAME the drift check then wants url and security.txt under the template's
 * path, and Test and Build fails (Hostinger copies, 2026-12-13). Point it at
 * the copy's own repo. Returns the path written, or null when nothing changed.
 */
export function alignDriftProjectPath(repo, repoName) {
  if (!/^FFC-EX-[A-Za-z0-9._-]+$/.test(String(repoName || ''))) return null;
  const fp = join(repo, 'scripts', 'check-drift.mjs');
  if (!existsSync(fp)) return null;
  const src = readFileSync(fp, 'utf8');
  const re = /(GITHUB_PAGES_PROJECT_PATH\s*=\s*)(['"])\/FFC-IN-[A-Za-z0-9._-]+\2/;
  if (!re.test(src)) return null;
  const want = `/${repoName}`;
  writeFileSync(
    fp,
    src.replace(re, (m, lead, q) => `${lead}${q}${want}${q}`),
  );
  return want;
}

/** Rewrite security.txt's Canonical/Policy/Acknowledgments for where the site is served. */
function rebuildSecurityTxt(repo, base, vdp, dropFfcContact) {
  for (const rel of ['public/.well-known/security.txt', 'public/security.txt']) {
    const fp = join(repo, ...rel.split('/'));
    if (!existsSync(fp)) continue;
    let t = readFileSync(fp, 'utf8').replace(/^(Canonical|Policy|Acknowledgments):.*\n?/gm, '');
    if (dropFfcContact) t = t.replace(/^Contact:.*freeforcharity\.org.*\n?/gim, '');
    t =
      t.replace(/\n*$/, '\n') +
      `Canonical: ${base}/.well-known/security.txt\n` +
      `Canonical: ${base}/security.txt\n` +
      `Policy: ${base}${vdp}\n` +
      `Acknowledgments: ${base}/security-acknowledgements\n`;
    writeFileSync(fp, t);
  }
}

/**
 * The copy's drift check wants .linkinatorrc.json to skip siteConfig.url's own
 * origin. When url changes (template origin to github.io or the domain), add
 * the skip for the new origin, in the file's own JSON layout.
 */
export function ensureLinkinatorSkip(repo, origin) {
  const fp = join(repo, '.linkinatorrc.json');
  if (!existsSync(fp)) return false;
  let cfg;
  try {
    cfg = JSON.parse(readFileSync(fp, 'utf8'));
  } catch {
    return false;
  }
  if (!Array.isArray(cfg.skip)) return false;
  const probe = `${origin}/`;
  const covered = cfg.skip.some((x) => {
    try {
      return new RegExp(x).test(probe);
    } catch {
      return false;
    }
  });
  if (covered) return false;
  cfg.skip = [
    `^${origin.replace(/[.*+?^${}()|[\]\\/]/g, (c) => (c === '/' ? c : `\\${c}`))}/.*`,
    ...cfg.skip,
  ];
  writeFileSync(fp, `${JSON.stringify(cfg, null, 2)}\n`);
  return true;
}

function disclosurePath(obj) {
  return (
    (/\n  vulnerabilityDisclosurePath:\s*['"]([^'"]+)['"]/.exec(obj) || [])[1] ||
    '/vulnerability-disclosure-policy'
  );
}

/**
 * A config the charity already filled in (no FFC identity) is otherwise left
 * alone, but its url must still name where the site is served: a repo that
 * kept its CNAME while url still names github.io fails the drift check. Only
 * that mismatch is fixed, and only url plus security.txt's URL lines change.
 */
function alignCharityConfig(repo, src, start, end, cname) {
  if (!cname) return null;
  const obj = src.slice(start, end);
  const m = /\n  url:\s*['"]([^'"]*)['"]/.exec(obj);
  const want = `https://${cname}`;
  if (!m || m[1].replace(/\/$/, '') === want) return null;
  const next = setTopLevelKey(obj, 'url', `'${want}'`);
  writeFileSync(
    join(repo, 'src', 'lib', 'site.config.ts'),
    src.slice(0, start) + next + src.slice(end),
  );
  rebuildSecurityTxt(repo, want, disclosurePath(next), false);
  ensureLinkinatorSkip(repo, want);
  return { file: 'src/lib/site.config.ts', urlAlignedTo: want };
}

export function retireTemplateIdentity(repo, domain, homeHtml, cname = domain) {
  const p = join(repo, 'src', 'lib', 'site.config.ts');
  if (!existsSync(p)) return null;
  const src = readFileSync(p, 'utf8');
  const start = src.search(/export const siteConfig\b[^=]*=\s*\{/);
  if (start < 0) return null;
  const close = src.indexOf('\n}', start);
  if (close < 0) return null;
  const end = close + 2; // through the closing brace, so the last key is found too
  const host = String(domain).trim().toLowerCase();
  if (!/^[a-z0-9.-]+$/.test(host)) return null;
  const cn = cname ? String(cname).trim().toLowerCase() : '';
  if (cn && !/^[a-z0-9.-]+$/.test(cn)) return null;
  // Judge only the config object, minus the supportedBy credit that keeps FFC's name.
  const body = src.slice(start, end).replace(/supportedBy:\s*\{[^}]*\}/g, '');
  if (!FFC_TEMPLATE_IDENTITY.test(body)) return alignCharityConfig(repo, src, start, end, cn);
  const served = publishedOrigin(repo, host, cn);
  const html = homeHtml || '';
  const name = cloneSiteName(html, host);
  // Words the site says about itself, over 50 characters for the metadata test.
  const about = siteDescription(html, name, host);
  // Quote as prettier (singleQuote) would: double quotes when that needs fewer escapes.
  const q = (v) => {
    const t = String(v).replace(/\\/g, '\\\\');
    const dq = (t.match(/'/g) || []).length > (t.match(/"/g) || []).length;
    return dq ? `"${t.replace(/"/g, '\\"')}"` : `'${t.replace(/'/g, "\\'")}'`;
  };
  let obj = src.slice(start, end);
  const fields = {
    name: q(name),
    tagline: q(cloneSiteTagline(about, name)),
    mission: q(about),
    description: q(about),
    shortDescription: q(about),
    url: q(served.origin),
    twitterHandle: "''",
    contactEmail: "''",
    keywords: `[${q(name)}]`,
    social: '[]',
    ein: "''",
    phone: "{ display: '', tel: '' }",
    addresses: '[]',
    taxStatusLabel: "''",
    // sealUrl only where this template declares it: an older one rejects the key.
    guidestar: /\bsealUrl\b/.test(src)
      ? "{ sealUrl: '', profileUrl: '', directProfileUrl: '' }"
      : "{ profileUrl: '', directProfileUrl: '' }",
    // Single Page template: FFC's own donation form, Idealist, Facebook and form.
    integrations: [
      '{',
      "    zeffyDonationUrl: '',",
      "    idealistUrl: '',",
      "    eventsFacebookPageUrl: '',",
      "    microsoftFormUrl: '',",
      '  }',
    ].join('\n'),
  };
  for (const [k, v] of Object.entries(fields)) obj = setTopLevelKey(obj, k, v);
  for (const k of ['foundingDate', 'alternateNames']) obj = dropTopLevelKey(obj, k);
  // Everything blanked above is awaited from the charity; the template shows a
  // visible "Awaiting information" note for a pending field instead of a gap.
  if (/\bPendingField\b/.test(src)) {
    // Only the fields this template's PendingField union names, or tsc fails
    // on an older template with a narrower union.
    const union = /export type PendingField\s*=([^;]*?)(?:\n\n|;|\n\/)/.exec(src);
    const allowed = union
      ? new Set([...union[1].matchAll(/'([A-Za-z]+)'/g)].map((m) => m[1]))
      : null;
    const fieldsPending = PENDING_FIELDS.filter((f) => !allowed || allowed.has(f));
    // On one line when it fits in 100 columns, else one entry per line, as prettier does.
    const flat = `[${fieldsPending.map((f) => `'${f}'`).join(', ')}]`;
    const pending =
      `  pending: ${flat},`.length <= 100
        ? flat
        : `[\n${fieldsPending.map((f) => `    '${f}',`).join('\n')}\n  ]`;
    obj = /\n  pending:/.test(obj)
      ? setTopLevelKey(obj, 'pending', pending)
      : obj.replace(/\n\}$/, () => `\n  pending: ${pending},\n}`);
  }
  writeFileSync(p, src.slice(0, start) + obj + src.slice(end));
  // security.txt names where it is published: the domain's root once a CNAME
  // exists, else the github.io project path. Drop FFC's contact either way.
  rebuildSecurityTxt(repo, served.origin + served.path, disclosurePath(obj), true);
  ensureLinkinatorSkip(repo, served.origin);
  const team = retireTemplateTeam(repo);
  const left = remainingFfcIdentity(repo);
  if (left.length)
    console.warn(
      `::warning::the copy still names Free For Charity in ${left.length} source file(s): ${left.join(', ')}`,
    );
  return {
    file: 'src/lib/site.config.ts',
    name,
    ...(team ? { team } : {}),
    remainingFfcIdentity: left,
  };
}

/**
 * The template's src/data/team.ts lists FFC's board from src/data/team/*.json,
 * so a copy showed FFC's board as the charity's team (emc, 2026-12-06). Empty
 * the list and remove the JSON files it imported. Acts only while the list
 * still imports Clarke Moyer's card, the template's marker.
 */
export function retireTemplateTeam(repo) {
  const p = join(repo, 'src', 'data', 'team.ts');
  if (!existsSync(p)) return null;
  const src = readFileSync(p, 'utf8');
  if (!/from\s+['"]\.\/team\/clarke-moyer\.json['"]/.test(src)) return null;
  const removed = [];
  const importRe = /^import\s+\w+\s+from\s+['"]\.\/team\/([a-z0-9-]+\.json)['"];?\n/gm;
  for (const m of src.matchAll(importRe)) {
    const fp = join(repo, 'src', 'data', 'team', m[1]);
    if (existsSync(fp)) {
      rmSync(fp);
      removed.push(`src/data/team/${m[1]}`);
    }
  }
  const next = src
    .replace(importRe, '')
    .replace(
      /export const team(\s*:\s*[\w[\]]+)?\s*=\s*\[[\s\S]*?\]/,
      (_m, t) => `export const team${t || ''} = []`,
    )
    // The removed imports leave a run of blank lines prettier would collapse.
    .replace(/\n{3,}/g, '\n\n')
    .replace(/^\n+/, '');
  writeFileSync(p, next);
  return { file: 'src/data/team.ts', removed };
}

function installCloneSitemap(repo, assetsDir, domain) {
  const target = join(repo, 'src', 'app', 'sitemap.ts');
  if (!existsSync(target)) return [];
  const written = [];
  for (const [src, rel] of CLONE_SOURCE_FILES) {
    const from = join(assetsDir, src);
    if (!existsSync(from)) {
      throw new Error(
        `${from} is missing from this checkout. It is written into the charity repo verbatim, ` +
          'so refusing to deliver a clone whose sitemap would describe routes that no longer exist.',
      );
    }
    const dest = join(repo, rel);
    mkdirSync(dirname(dest), { recursive: true });
    cpSync(from, dest);
    written.push(rel.split(sep).join('/'));
  }
  const config = ensureSiteConfig(repo, domain);
  if (config) written.push(config);
  return written;
}

/** Move template app page routes aside so they don't collide with the clone. */
/**
 * FFC's six policy pages are the one thing a migration ADDS to a charity's
 * site (Clarke 2026-12-06: "adding features and capabilities like the footer
 * and policies and cookies but not destroying content and design"). Keep their
 * app routes unless the clone itself publishes a page at the same path.
 */
export const KEPT_POLICY_ROUTES = [
  'privacy-policy',
  'cookie-policy',
  'terms-of-service',
  'donation-policy',
  'vulnerability-disclosure-policy',
  'security-acknowledgements',
];

function disableTemplatePages(appDir, backupDir, publicDir = null) {
  const movedRoutes = [];
  const keep = (rel) => {
    const parts = rel.split(sep);
    if (parts.length !== 2 || !KEPT_POLICY_ROUTES.includes(parts[0])) return false;
    return !(publicDir && existsSync(join(publicDir, parts[0])));
  };
  function walk(dir) {
    if (!existsSync(dir)) return;
    for (const e of readdirSync(dir, { withFileTypes: true })) {
      const p = join(dir, e.name);
      if (e.isDirectory()) {
        walk(p);
      } else if (PAGE.test(e.name) && !keep(relative(appDir, p))) {
        const rel = relative(appDir, p);
        const dest = join(backupDir, rel);
        mkdirSync(dirname(dest), { recursive: true });
        renameSync(p, dest);
        movedRoutes.push(rel);
      }
    }
  }
  walk(appDir);
  return movedRoutes;
}

/**
 * Park template unit tests that import a src/app module this script moved
 * aside. The repo's tsconfig includes every *.ts/*.tsx, so such a test fails
 * the type check (`TS2307 Cannot find module '../../src/app/page'`) and the
 * clone never builds; makeacalendarinvite.org, 2026-12-06. The test is moved
 * to `_disabled_template_routes/` with a `.disabled` suffix so TypeScript no
 * longer sees it, beside the route it tested; nothing is deleted.
 */
const TEST_FILE = /\.(test|spec)\.(tsx?|jsx?)$/;
const MODULE_EXTS = ['', '.tsx', '.ts', '.jsx', '.js', '/index.tsx', '/index.ts'];
function parkOrphanedTemplateTests(repoArg, backupDir) {
  // Absolute, because `resolve()` below returns absolute paths: with a relative
  // --repo (as 702 passes) a relative appDir never prefixes them, every import
  // looked out-of-app, and nothing was ever parked (run 47604918844).
  const repo = resolve(repoArg);
  const parked = [];
  const appDir = join(repo, 'src', 'app');
  function resolves(spec, fromDir) {
    let base;
    if (spec.startsWith('@/')) base = join(repo, 'src', spec.slice(2));
    else if (spec.startsWith('.')) base = resolve(fromDir, spec);
    else return true;
    if (!base.startsWith(appDir + sep) && base !== appDir) return true;
    return MODULE_EXTS.some((x) => existsSync(base + x));
  }
  function walk(dir) {
    if (!existsSync(dir)) return;
    for (const e of readdirSync(dir, { withFileTypes: true })) {
      if (e.name === 'node_modules' || e.name.startsWith('.')) continue;
      const p = join(dir, e.name);
      if (e.isDirectory()) walk(p);
      else if (TEST_FILE.test(e.name)) {
        const src = readFileSync(p, 'utf8');
        const specs = [
          ...src.matchAll(/(?:from\s+|import\s*\(\s*|require\(\s*)['"]([^'"]+)['"]/g),
        ].map((m) => m[1]);
        if (specs.some((sp) => !resolves(sp, dirname(p)))) {
          const dest = join(backupDir, relative(repo, p)) + '.disabled';
          mkdirSync(dirname(dest), { recursive: true });
          renameSync(p, dest);
          parked.push(relative(repo, p).split(sep).join('/'));
        }
      }
    }
  }
  for (const d of ['__tests__', 'tests', 'test', 'src']) walk(join(repo, d));
  return parked;
}

/**
 * Count surviving *routable* pages under src/app, so the report states the end
 * state as an observation rather than asserting an invariant.
 *
 * Underscore-prefixed directories are private and excluded from routing, so a
 * `page.*` inside one is not a route and must not be counted as one — the exact
 * distinction this script previously got wrong. Route groups `(name)` are not
 * skipped: unlike private folders they do route, they just don't add a segment.
 *
 * Note this is deliberately stricter than disableTemplatePages(), which moves
 * every page-shaped file aside regardless of where it sits. Disabling is a
 * conservative safety net over a backup; counting is a claim about routes, so it
 * has to mean what it says.
 */
function countRoutablePages(dir) {
  if (!existsSync(dir)) return 0;
  let n = 0;
  for (const e of readdirSync(dir, { withFileTypes: true })) {
    if (e.isDirectory()) {
      if (e.name.startsWith('_')) continue;
      n += countRoutablePages(join(dir, e.name));
    } else if (PAGE.test(e.name)) n++;
  }
  return n;
}

/**
 * The cloned WordPress assets in public/ are not source and must not be run
 * through the repo's Prettier/ESLint (minified CSS/JS would fail). Make sure the
 * repo's ignore files exclude public/ so its CI (and pre-commit hooks) skip it.
 */
function ensurePublicIgnored(repo) {
  // Prettier still reads .prettierignore, so this half works as written.
  ensurePrettierIgnores(repo, ['public/']);
  ensureEslintIgnoresPublic(repo);
}

function ensurePrettierIgnores(repo, entries) {
  const ignorePath = join(repo, '.prettierignore');
  const existing = existsSync(ignorePath) ? readFileSync(ignorePath, 'utf8') : '';
  const lines = existing.split(/\r?\n/);
  const want = entries.filter((e) => !lines.includes(e));
  if (!want.length) return;
  const sep = existing && !existing.endsWith('\n') ? '\n' : '';
  writeFileSync(
    ignorePath,
    existing + sep + '# Static WordPress clone assets (not source)\n' + want.join('\n') + '\n',
  );
}

/**
 * Flat-config filenames in ESLint's own resolution order, highest priority
 * first.
 *
 * Copied from `lib/config/config-loader.js` in the shipped package rather than
 * from memory, and verified against eslint 10.1.0 — the first draft of this
 * list put `.mjs` ahead of `.js` and omitted the three TypeScript variants
 * outright. Both errors have the same consequence as the bug this function
 * exists to fix: a repo carrying `eslint.config.js` alongside `.mjs` would
 * have had the ignore written to the file ESLint does not read, and a repo
 * using `eslint.config.ts` would have fallen through to the `.eslintignore`
 * branch, which ESLint 9+ ignores. Silent, in both cases.
 */
const ESLINT_FLAT_CONFIGS = [
  'eslint.config.js',
  'eslint.config.mjs',
  'eslint.config.cjs',
  'eslint.config.ts',
  'eslint.config.mts',
  'eslint.config.cts',
];

/**
 * Exclude the mirror from ESLint.
 *
 * This used to write `public/` into `.eslintignore` and stop there. ESLint 9
 * flat config IGNORES that file entirely — it says so on stderr and carries on
 * linting:
 *
 *   ESLintIgnoreWarning: The ".eslintignore" file is no longer supported.
 *   Switch to using the "ignores" property in "eslint.config.js"
 *
 * So the exclusion was inert, and the first real delivery linted 1,838 mirrored
 * WordPress assets and failed on minified plugin bundles:
 *
 *   public/_ffc-assets/…/hustle-ui.min.js
 *     24:18856  error  Component definition is missing display name
 *
 * A warning nobody reads is how a "handled" case ships broken. The ignore now
 * goes where ESLint looks, and a config whose shape we cannot edit is a hard
 * error rather than another silent no-op.
 */
function ensureEslintIgnoresPublic(repo, globs = ['public/**']) {
  const found = ESLINT_FLAT_CONFIGS.map((n) => join(repo, n)).filter((p) => existsSync(p));
  if (!found.length) {
    // No flat config: a legacy repo that genuinely still reads .eslintignore.
    const legacy = join(repo, '.eslintignore');
    const existing = existsSync(legacy) ? readFileSync(legacy, 'utf8') : '';
    const lines = existing.split(/\r?\n/);
    const want = globs
      .map((g) => (g === 'public/**' ? 'public/' : g))
      .filter((g) => !lines.includes(g));
    if (want.length) {
      const sep = existing && !existing.endsWith('\n') ? '\n' : '';
      writeFileSync(
        legacy,
        existing + sep + '# Static WordPress clone assets (not source)\n' + want.join('\n') + '\n',
      );
    }
    return;
  }
  const configPath = found[0];
  const src = readFileSync(configPath, 'utf8');
  const missing = globs.filter(
    (g) => !new RegExp(`["'\`]${g.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}["'\`]`).test(src),
  );
  if (!missing.length) return; // already excluded
  const quoted = missing.map((g) => `'${g}'`);

  // Extend an existing ignores array where there is one.
  const extend = /ignores:\s*\[/;
  if (extend.test(src)) {
    writeFileSync(
      configPath,
      src.replace(
        extend,
        () =>
          `ignores: [\n      // Static WordPress clone assets (not source), added by workflow 706.\n      ${quoted.join(',\n      ')},`,
      ),
    );
    return;
  }
  // A flat config with no `ignores` at all is still perfectly valid, and
  // refusing it would break a conversion for a repo that has done nothing
  // wrong. A leading ignores-only element is the documented way to add global
  // ignores, and inserting one after the array's opening bracket needs no
  // understanding of what follows. Both module systems (#1235).
  const prepend = /(?:export\s+default|module\.exports\s*=)\s*\[/;
  if (prepend.test(src)) {
    writeFileSync(
      configPath,
      src.replace(
        prepend,
        (m) =>
          `${m}\n  // Static WordPress clone assets (not source), added by workflow 706.\n  { ignores: [${quoted.join(', ')}] },`,
      ),
    );
    return;
  }
  throw new Error(
    `${configPath} has neither an \`ignores: [\` array to extend nor an \`export default [\` ` +
      `or \`module.exports = [\` to prepend to, so the WordPress mirror under public/ would ` +
      `be linted as source. Add ` +
      `"public/**" to its ignores and re-run — refusing to write an ignore file ESLint 9 ` +
      `does not read.`,
  );
}

/**
 * A redesign repo's own Header/Footer (capitalised `@/components/Header`,
 * `@/components/Footer`) link to the redesign's routes, which integration has
 * just removed. Left in the root layout they render on every page Next still
 * builds (404, policies) and link dead routes: browncanyonranch.org's footer
 * linked /visitor-info/ (702 run 47612054028). Only those two imports are
 * removed; the Footer-only template's lowercase `components/footer` and its
 * cookie consent are left alone. Returns the components removed.
 */
export function stripRedesignChrome(appDir) {
  const layout = ['layout.tsx', 'layout.jsx', 'layout.js']
    .map((f) => join(appDir, f))
    .find((f) => existsSync(f));
  if (!layout) return [];
  let src = readFileSync(layout, 'utf8');
  const removed = [];
  for (const name of ['Header', 'Footer']) {
    const imp = new RegExp(
      `^import\\s+(\\w+)\\s+from\\s+['"]@/components/${name}['"];?[ \\t]*\\r?\\n`,
      'm',
    );
    const m = src.match(imp);
    if (!m) continue;
    const local = m[1];
    // Any spelling of the element: self-closing with props, or open/close.
    let next = src
      .replace(new RegExp(`^[ \\t]*<${local}\\b[^>]*/>[ \\t]*\\r?\\n`, 'gm'), '')
      .replace(new RegExp(`<${local}\\b[^>]*/>`, 'g'), '')
      .replace(new RegExp(`<${local}\\b[^>]*>[\\s\\S]*?</${local}>`, 'g'), '');
    // Only drop the import when no use is left, or the build would fail on
    // an undefined component.
    if (new RegExp(`<${local}\\b`).test(next)) continue;
    src = next.replace(imp, '');
    removed.push(name);
  }
  if (removed.length) writeFileSync(layout, src);
  return removed;
}

/**
 * Add the FFC footer strip and cookie notice to every cloned page, linking the
 * policy routes the Next app still builds. Returns the number of pages changed.
 */
export function addFfcFooterToClone(publicDir, appDir, repoName) {
  const policies = KEPT_POLICY_ROUTES.filter((r) => {
    const d = join(appDir, r);
    return existsSync(d) && readdirSync(d).some((f) => /^page\.(t|j)sx?$/.test(f));
  });
  let changed = 0;
  const walk = (dir) => {
    for (const e of readdirSync(dir, { withFileTypes: true })) {
      const p = join(dir, e.name);
      if (e.isDirectory()) walk(p);
      // Search-console verification files must keep their exact bytes.
      else if (/\.html?$/i.test(e.name) && !/^google[0-9a-f]+\.html$/i.test(e.name)) {
        const before = readFileSync(p, 'utf8');
        const after = injectFfcFooter(before, policies, repoName);
        if (after !== before) {
          writeFileSync(p, after);
          changed++;
        }
      }
    }
  };
  walk(publicDir);
  return changed;
}

/**
 * Playwright specs that open `/` assert the template's own home page and React
 * footer, which the clone now replaces (harmonycenterfoundation.org E2E,
 * 2026-12-06: copyright.spec.ts found only the WordPress footer). They are
 * moved to the backup, not deleted; the clone itself is gated by
 * verify-no-legacy. Returns the repo-relative paths moved.
 */
export function parkHomePageE2eSpecs(repoArg, backupDir) {
  const repo = resolve(repoArg);
  const moved = [];
  const walk = (dir) => {
    if (!existsSync(dir)) return;
    for (const e of readdirSync(dir, { withFileTypes: true })) {
      const p = join(dir, e.name);
      if (e.isDirectory()) {
        if (e.name !== 'node_modules') walk(p);
      } else if (/\.spec\.(t|j)sx?$/.test(e.name)) {
        const src = readFileSync(p, 'utf8');
        // The clone smoke spec is ours and opens '/' on purpose (phone menu).
        if (
          !src.startsWith('// Generated by integrate-clone-into-nextjs.mjs') &&
          /\bgoto\(\s*(['"`])\/\1/.test(src)
        ) {
          const rel = relative(repo, p);
          // `.disabled` keeps the template's `**/*.ts` tsconfig glob from
          // type-checking a moved spec whose relative imports now point at
          // nothing (TS2307), as parkOrphanedTemplateTests already does.
          const dest = join(backupDir, 'e2e', `${rel}.disabled`);
          mkdirSync(dirname(dest), { recursive: true });
          renameSync(p, dest);
          moved.push(rel.split(sep).join('/'));
        }
      }
    }
  };
  for (const d of ['tests', 'e2e']) walk(join(repo, d));
  return moved;
}

/** Where integrate puts the policy re-wrap script inside the FFC-EX repo. */
export const POLICY_WRAP_SCRIPT = 'scripts/ffc-wrap-policy-pages.mjs';
const POLICY_WRAP_STEP = `node ${POLICY_WRAP_SCRIPT} out`;

/**
 * Make the repo's build re-wrap its template policy pages in the clone's own
 * design (see ffc-wrap-policy-pages.mjs). Copies the script in and appends it
 * to `scripts.build` once, so 702's build and the repo's own Pages deploy give
 * the same output. Returns true when package.json was changed or already wired.
 */
export function installPolicyWrap(repoArg, sourceScript = POLICY_WRAP_SOURCE) {
  const repo = resolve(repoArg);
  const pkgPath = join(repo, 'package.json');
  if (!existsSync(pkgPath) || !existsSync(sourceScript)) return false;
  const raw = readFileSync(pkgPath, 'utf8');
  const pkg = JSON.parse(raw);
  const build = pkg.scripts && pkg.scripts.build;
  if (typeof build !== 'string' || !/\bnext build\b/.test(build)) return false;
  // Edit the one line, not JSON.stringify the file: a re-serialised
  // package.json fails the repo's own prettier check on arrays it reflows.
  const lineRe = /("build"\s*:\s*")((?:[^"\\]|\\.)*)(")/;
  if (!build.includes(POLICY_WRAP_SCRIPT) && !lineRe.test(raw)) return false;
  mkdirSync(join(repo, 'scripts'), { recursive: true });
  cpSync(sourceScript, join(repo, POLICY_WRAP_SCRIPT));
  // The copied script is in this repo's style (semicolons); FFC-EX repos run
  // prettier (no semicolons) in format:check and in eslint. It is ours, not
  // theirs, so keep it out of both rather than reformatting it.
  ensurePrettierIgnores(repo, [POLICY_WRAP_SCRIPT]);
  ensureEslintIgnoresPublic(repo, ['public/**', POLICY_WRAP_SCRIPT]);
  if (!build.includes(POLICY_WRAP_SCRIPT)) {
    writeFileSync(
      pkgPath,
      raw.replace(lineRe, (m, a, v, z) => `${a}${v} && ${POLICY_WRAP_STEP}${z}`),
    );
  }
  return true;
}

/** Repo-relative path of the generated clone smoke spec. */
export const CLONE_SMOKE_SPEC = 'tests/clone-smoke.spec.ts';

/**
 * Pick the pages the smoke spec visits: `/` plus up to `max - 1` other cloned
 * routes (a directory holding index.html), shallowest first, skipping
 * WordPress plumbing and httrack redirect stubs.
 */
export function smokePages(publicDir, max = 8) {
  const found = [];
  const walk = (dir, rel, depth) => {
    if (depth > 2) return;
    for (const e of readdirSync(dir, { withFileTypes: true })) {
      if (!e.isDirectory() || /^(wp-|_next$|\.|feed$|cdn-cgi$)/.test(e.name)) continue;
      const r = `${rel}${e.name}/`;
      const idx = join(dir, e.name, 'index.html');
      if (existsSync(idx) && !/http-equiv=["']?refresh/i.test(readFileSync(idx, 'utf8'))) {
        found.push({ path: r, depth });
      }
      walk(join(dir, e.name), r, depth + 1);
    }
  };
  walk(publicDir, '/', 1);
  found.sort((a, b) => a.depth - b.depth || a.path.localeCompare(b.path));
  return ['/', ...found.slice(0, max - 1).map((f) => f.path)];
}

/**
 * With the template's home-page specs parked, Playwright finds no tests and
 * exits 1 (nj4israel.org, 2026-12-06). Write a generic spec for the clone
 * instead: each sampled page answers, carries the FFC footer, and asks the old
 * host for nothing. Only when the repo has a Playwright `tests/` dir; a spec
 * that already exists is replaced (it is ours). Returns the path or null.
 */
/** A single-quoted TS string literal (the FFC-EX prettier style). */
function tsString(v) {
  return `'${String(v).replace(/\\/g, '\\\\').replace(/'/g, "\\'")}'`;
}

export function writeCloneSmokeSpec(repoArg, publicDir, domain) {
  const repo = resolve(repoArg);
  if (
    !existsSync(join(repo, 'tests')) ||
    !readdirSync(repo).some((f) => /^playwright\.config\./.test(f))
  ) {
    return null;
  }
  // Policy routes the build keeps are re-wrapped in the site's design, so
  // they must carry the FFC footer too.
  const appDir = join(repo, 'src', 'app');
  const policies = KEPT_POLICY_ROUTES.filter((r) => {
    const d = join(appDir, r);
    return existsSync(d) && readdirSync(d).some((f) => /^page\.(t|j)sx?$/.test(f));
  }).map((r) => `/${r}/`);
  const pages = [...smokePages(publicDir), ...policies];
  const host = String(domain)
    .toLowerCase()
    .replace(/^www\./, '');
  // Prettier's own rule: one line if it fits in printWidth 100, else one per line.
  const oneLine = `const PAGES: string[] = [${pages.map(tsString).join(', ')}]`;
  const pagesDecl =
    oneLine.length <= 100
      ? oneLine
      : `const PAGES: string[] = [\n${pages.map((p) => `  ${tsString(p)},`).join('\n')}\n]`;
  const spec = `// Generated by integrate-clone-into-nextjs.mjs (workflow 702). Re-clones overwrite it.
import { test, expect } from '@playwright/test'

const OLD_HOST = ${tsString(host)}
${pagesDecl}

function isOldHost(url: string): boolean {
  try {
    const h = new URL(url).hostname.toLowerCase()
    return h === OLD_HOST || h.endsWith('.' + OLD_HOST)
  } catch {
    return false
  }
}

for (const path of PAGES) {
  test(\`clone page \${path} loads with the FFC footer\`, async ({ page, baseURL }) => {
    const legacy: string[] = []
    const broken: string[] = []
    const errors: string[] = []
    page.on('pageerror', (e) => errors.push(String(e)))
    page.on('request', (r) => {
      if (isOldHost(r.url())) legacy.push(r.url())
    })
    page.on('response', (r) => {
      const kind = r.request().resourceType()
      const sameOrigin = new URL(r.url()).origin === new URL(baseURL || r.url()).origin
      const asset = ['stylesheet', 'script', 'image', 'font'].includes(kind)
      if (sameOrigin && asset && r.status() >= 400) {
        broken.push(\`\${r.status()} \${r.url()}\`)
      }
    })
    const res = await page.goto(path)
    expect(res?.status() ?? 0).toBeLessThan(400)
    await expect(page.locator('#ffc-standard-footer')).toHaveCount(1)
    await expect(page.locator('#ffc-standard-footer')).toContainText('Free For Charity')
    expect((await page.locator('body').innerText()).trim().length).toBeGreaterThan(20)
    expect(legacy).toEqual([])
    expect(broken).toEqual([])
    // Reported, not asserted: a faithful copy keeps the live site's own JS
    // errors, and failing on those would block the copy for the original's bugs.
    for (const e of errors) test.info().annotations.push({ type: 'pageerror', description: e })
  })
}
`;
  // A Divi home page gets a phone-menu tap: when Divi's modules never start
  // (its split-testing gate, nj4israel.org 2026-12-13) the hamburger opens an
  // empty menu and nothing else fails.
  const home = join(publicDir, 'index.html');
  const divi = existsSync(home) && /\bmobile_menu_bar\b/.test(readFileSync(home, 'utf8'));
  const menuSpec = divi
    ? `
test('the phone menu opens with links at 390px', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  await page.locator('.mobile_menu_bar:visible').first().click()
  await expect(page.locator('.et_mobile_menu a:visible').first()).toBeVisible()
})
`
    : '';
  const dest = join(repo, CLONE_SMOKE_SPEC);
  writeFileSync(dest, spec + menuSpec);
  return CLONE_SMOKE_SPEC;
}

/** GitHub refuses any file over 100 MiB at the push (GH001). */
export const GITHUB_FILE_LIMIT = 100 * 1024 * 1024;

/**
 * Remove clone files GitHub will not accept, so one oversized upload (a 160 MB
 * .qt video on nu4children.org, 2026-12-06) does not reject the whole push.
 * Each is named in a workflow warning and in the report; the page that links
 * to it keeps the link, which the side-by-side review shows.
 */
export function dropOversizeFiles(dir, repo = dir, limit = GITHUB_FILE_LIMIT) {
  const dropped = [];
  const walk = (d) => {
    for (const e of readdirSync(d, { withFileTypes: true })) {
      const p = join(d, e.name);
      if (e.isDirectory()) walk(p);
      else if (e.isFile() && statSync(p).size > limit) {
        const mb = (statSync(p).size / 1048576).toFixed(1);
        rmSync(p, { force: true });
        dropped.push(`${relative(repo, p)} (${mb} MiB)`);
        console.log(
          `::warning::dropped ${relative(repo, p)} (${mb} MiB): over GitHub's 100 MiB file limit`,
        );
      }
    }
  };
  walk(dir);
  return dropped;
}

function countFiles(d) {
  let n = 0;
  for (const e of readdirSync(d, { withFileTypes: true }))
    n += e.isDirectory() ? countFiles(join(d, e.name)) : 1;
  return n;
}

/** This checkout's assets/ directory, resolved from the script rather than the cwd. */
const ASSETS_DIR = join(dirname(fileURLToPath(import.meta.url)), '..', 'assets');
/** The policy re-wrap script shipped beside this one. */
const POLICY_WRAP_SOURCE = join(
  dirname(fileURLToPath(import.meta.url)),
  'ffc-wrap-policy-pages.mjs',
);

function integrate({
  clone,
  repo,
  domain,
  repoName = defaultRepoName(domain),
  assetsDir = ASSETS_DIR,
}) {
  cleanCloneCruft(clone);

  // Replace public/ with the clone, carrying the template's own files across.
  const publicDir = join(repo, 'public');
  const cnamePath = join(publicDir, 'CNAME');
  const keptCname = existsSync(cnamePath) ? readFileSync(cnamePath, 'utf8').trim() : '';
  const carried = readPreservedPublicFiles(publicDir);
  rmSync(publicDir, { recursive: true, force: true });
  mkdirSync(publicDir, { recursive: true });
  cpSync(clone, publicDir, { recursive: true });
  restorePreservedPublicFiles(publicDir, carried);
  const droppedOversize = dropOversizeFiles(publicDir, repo);
  // Before the footer and the sitemap, so neither sees an artifact page and
  // every cloned address is a real mailto (2026-12-06 overnight QA).
  const cleanup = applyCloneCleanup(publicDir);
  // Before the footer, which adds the same text to every page.
  const uniform = uniformPagesFinding(readRoutablePages(publicDir));
  if (uniform) {
    console.error(
      `::warning title=Copy pages all look the same::${uniform.identical} of ${uniform.pages} pages show the same text to visitors ` +
        `("${uniform.sample.replace(/[\r\n%]/g, ' ')}"). The live site may be in coming-soon/maintenance mode or behind a challenge; ` +
        'the copy then has none of the real content. Capture it with 705 (WP REST) before the host closes.',
    );
  }

  const appDir = join(repo, 'src', 'app');
  const backupDir = join(repo, '_disabled_template_routes');

  const removedSentinels = removeDeadSentinel(appDir, backupDir);
  const movedRoutes = disableTemplatePages(appDir, backupDir, publicDir);
  const strippedChrome = stripRedesignChrome(appDir);
  const footerPages = addFfcFooterToClone(publicDir, appDir, repoName);
  // The footer's "Manage this site" link lands on this README section.
  const manageSection = ensureManageThisSiteReadme(join(repo, 'README.md'), repoName);
  // Order-independent of the two lines above, deliberately: the sitemap this
  // installs reads `public/` at build time and never looks at `src/app`, and
  // `disableTemplatePages` moves only `page.*` files, so neither step can see
  // the other's work. Said explicitly because the first draft of this line
  // claimed the opposite, and a mutation that swapped the order proved the
  // claim untestable — which is the tell that it was not true.
  const sitemapFiles = installCloneSitemap(repo, assetsDir, domain);
  // After the sitemap: its test is replaced, not parked, when the template has one.
  const parkedTests = parkOrphanedTemplateTests(repo, backupDir);
  const parkedE2e = parkHomePageE2eSpecs(repo, backupDir);
  // After parking: the generated spec opens '/' too and must not be parked.
  const smokeSpec = writeCloneSmokeSpec(repo, publicDir, domain);
  const policyWrap = installPolicyWrap(repo);
  // Last of the public/ edits (the footer writes "/privacy-policy/"): root-absolute
  // links 404 on the github.io preview (/FFC-EX-<domain>/) that the side-by-side
  // review uses, so make them document-relative (Hostinger copies, 2026-12-13).
  const relativized = relativizeStaticLinks(publicDir, domain);
  // Before retireTemplateIdentity, which reads this path for url and security.txt.
  const driftProjectPath = alignDriftProjectPath(repo, repoName);

  // Keep the CNAME the repo already published; otherwise write none. Nothing
  // else writes it for this kind of repo: 120 only edits a file that is there, so
  // the site's switch pull request has to add it (#2029). A CNAME makes the build drop the
  // /FFC-EX-<domain> base path, which breaks the github.io preview used for the
  // parity review and fails the drift check against a github.io url
  // (nu4children.org PR 48, 2026-12-06).
  if (keptCname) writeFileSync(cnamePath, keptCname + '\n');
  else rmSync(cnamePath, { force: true });
  const homePath = join(publicDir, 'index.html');
  const identity = retireTemplateIdentity(
    repo,
    keptCname || domain,
    existsSync(homePath) ? readFileSync(homePath, 'utf8') : '',
    keptCname,
  );

  ensurePublicIgnored(repo);

  return {
    domain,
    publicFiles: countFiles(publicDir),
    droppedOversizeFiles: droppedOversize,
    disabledTemplateRoutes: movedRoutes,
    strippedRedesignChrome: strippedChrome,
    ffcFooterPages: footerPages,
    relativized,
    driftProjectPath,
    manageThisSiteReadmeAdded: manageSection,
    removedArtifactPages: cleanup.removed,
    decodedCloudflareEmails: cleanup.emailsDecoded,
    uniformPages: uniform,
    cloneSourceFilesWritten: sitemapFiles,
    parkedTemplateTests: parkedTests,
    parkedHomePageE2eSpecs: parkedE2e,
    cloneSmokeSpec: smokeSpec,
    policyPagesRewrapped: policyWrap,
    removedDeadSentinels: removedSentinels.map((p) => relative(repo, p)),
    appRoutesRemaining: countRoutablePages(appDir),
    cname: keptCname || null,
    templateIdentityRetired: identity,
    note: 'Run `npm ci && npm run build` in the repo; the static export (out/) serves the clone.',
  };
}

/* ------------------------------------------------------------------ *
 * Self-test — must precede the usage guard so `--self-test` runs
 * without --clone/--repo/--domain.
 * ------------------------------------------------------------------ */
function selfTest() {
  let failures = 0;
  const check = (name, cond) => {
    console.log(`${cond ? 'ok  ' : 'FAIL'} ${name}`);
    if (!cond) failures++;
  };

  const root = mkdtempSync(join(tmpdir(), 'integrate-selftest-'));
  const clone = join(root, 'clone');
  const repo = join(root, 'repo');

  // A clone with a page, a nested page, and httrack cruft.
  mkdirSync(join(clone, 'contact'), { recursive: true });
  mkdirSync(join(clone, 'hts-cache'), { recursive: true });
  mkdirSync(join(clone, '0123456789abcdef'), { recursive: true });
  writeFileSync(join(clone, 'index.html'), '<html>home</html>');
  writeFileSync(join(clone, 'contact', 'index.html'), '<html>contact</html>');
  writeFileSync(join(clone, 'hts-cache', 'new.txt'), 'cruft');
  writeFileSync(join(clone, '0123456789abcdef', 'x'), 'cruft');

  // A template repo mid-pipeline: real routes, plus a `_clone-host` sentinel in
  // both places an earlier run of this script could have left one.
  const appDir = join(repo, 'src', 'app');
  mkdirSync(join(appDir, 'contact'), { recursive: true });
  mkdirSync(join(appDir, '_clone-host'), { recursive: true });
  mkdirSync(join(repo, '_disabled_template_routes', '_clone-host'), { recursive: true });
  mkdirSync(join(repo, 'public'), { recursive: true });
  writeFileSync(join(appDir, 'layout.tsx'), 'export default function L(){return null}');
  writeFileSync(join(appDir, 'page.tsx'), 'export default function P(){return null}');
  writeFileSync(join(appDir, 'contact', 'page.tsx'), 'export default function C(){return null}');
  writeFileSync(
    join(appDir, '_clone-host', 'page.tsx'),
    'export default function S(){return null}',
  );
  writeFileSync(
    join(repo, '_disabled_template_routes', '_clone-host', 'page.tsx'),
    'export default function S(){return null}',
  );
  writeFileSync(join(repo, 'public', 'CNAME'), 'kept.example\n');
  // The template files a real FFC-EX repo carries and its drift check requires.
  mkdirSync(join(repo, 'public', '.well-known'), { recursive: true });
  writeFileSync(
    join(repo, 'public', '.well-known', 'security.txt'),
    'Contact: mailto:security@freeforcharity.org\n',
  );
  writeFileSync(
    join(repo, 'public', 'security.txt'),
    'Contact: mailto:security@freeforcharity.org\n',
  );
  writeFileSync(
    join(repo, 'public', '_headers'),
    '/*\n  Content-Security-Policy: default-src self\n',
  );
  // The template's own asset directories. `nested/` is not decoration: the
  // expansion walks recursively, and a flat readdir would pass every other
  // assertion here while dropping a subdirectory on the real template.
  mkdirSync(join(repo, 'public', 'Images', 'nested'), { recursive: true });
  writeFileSync(join(repo, 'public', 'Images', 'figma-hero-img.webp'), 'HERO');
  writeFileSync(join(repo, 'public', 'Images', 'logo.webp'), 'TEMPLATE-LOGO');
  writeFileSync(join(repo, 'public', 'Images', 'nested', 'deep.webp'), 'DEEP');
  mkdirSync(join(repo, 'public', 'Svgs'), { recursive: true });
  writeFileSync(join(repo, 'public', 'Svgs', 'footerImage.svg'), '<svg/>');
  // The template's root-level icons. `src/app/manifest.ts` and
  // `src/app/layout.tsx` survive integration and name these by absolute path,
  // so losing them is six live 404s on every migrated site — measured on
  // FFC-EX-newheightseducation.org, where `manifest.webmanifest` shipped
  // pointing at two PNGs the wipe had deleted.
  writeFileSync(join(repo, 'public', 'favicon.ico'), 'ICO');
  writeFileSync(join(repo, 'public', 'icon.png'), 'ICON');
  writeFileSync(join(repo, 'public', 'apple-icon.png'), 'APPLE');
  writeFileSync(join(repo, 'public', 'android-chrome-192x192.png'), 'A192');
  writeFileSync(join(repo, 'public', 'android-chrome-512x512.png'), 'A512');
  // A root-level file under a name nothing in this repo lists, which is the
  // case the five above cannot prove. Restoring a NAME LIST that happened to
  // spell those five would pass every assertion about them; only a file the
  // rule has never heard of distinguishes "these names are carried" from
  // "whatever the template has is carried". The next asset the template adds
  // at this root arrives under exactly such a name.
  writeFileSync(join(repo, 'public', 'template-gained-this-later.txt'), 'UNLISTED');
  // …and the two things at that root the pipeline owns rather than the
  // template. The stale per-host report is the case that makes the exclusion
  // more than tidiness: this run captures no `oldsub` host, and a resurrected
  // `wp-capture-report.oldsub.json` is what `verify-reused-capture` would read
  // as evidence that it did.
  writeFileSync(join(repo, 'public', 'wp-capture-report.json'), '{"stale":true}');
  writeFileSync(join(repo, 'public', 'wp-capture-report.oldsub.json'), '{"stale":true}');
  // A previous run's captured page. `.html` at this root is never the
  // template's -- `public/` is assets only -- so carrying it would hand the
  // next conversion a page from a site it has nothing to do with.
  writeFileSync(join(repo, 'public', 'stale-page.html'), '<h1>from a previous run</h1>');
  // A template directory the list deliberately does NOT name. It is here so
  // the wholesale root sweep cannot be mistaken for a wholesale sweep: a
  // 5.7 MB video nothing can reach after integration must still be wiped.
  mkdirSync(join(repo, 'public', 'videos'), { recursive: true });
  writeFileSync(join(repo, 'public', 'videos', 'mission-video.mp4'), 'MP4');
  // An ESLint 9 flat config, shaped like the real template's.
  writeFileSync(
    join(repo, 'eslint.config.mjs'),
    "const eslintConfig = [\n  {\n    ignores: [\n      'node_modules/**',\n      '.next/**',\n    ],\n  },\n]\n\nexport default eslintConfig\n",
  );
  // …and a clone that ships its own file at one preserved path, to prove the
  // captured site is not overwritten by the template.
  writeFileSync(join(clone, '_headers'), '/*\n  X-From: from-the-clone\n');
  // …and its own file inside a preserved DIRECTORY, which must also win. A
  // directory entry is not a licence to overwrite the charity's content.
  mkdirSync(join(clone, 'Images'), { recursive: true });
  writeFileSync(join(clone, 'Images', 'logo.webp'), 'CLONE-LOGO');
  // …and its own CNAME, which must NOT win: the published domain is an FFC
  // deployment decision, not content captured from the source site.
  writeFileSync(join(clone, 'CNAME'), 'from-the-clone.example\n');
  // …and the report for the host it actually captured, which is the only one
  // that may exist afterwards.
  writeFileSync(join(clone, 'wp-capture-report.json'), '{"stale":false}');

  // The template's route-derived sitemap and the unit test that guards it.
  mkdirSync(join(repo, '__tests__', 'app'), { recursive: true });
  writeFileSync(
    join(appDir, 'sitemap.ts'),
    "export const routes = [{ path: '/privacy-policy' }]\n",
  );
  writeFileSync(
    join(repo, '__tests__', 'app', 'sitemap.test.ts'),
    "import { routes } from '../../src/app/sitemap'\n",
  );

  const report = integrate({ clone, repo, domain: 'fallback.example' });

  // --- The sitemap follows the routes ---------------------------------------
  // Both files are replaced together. Replacing only the test would be
  // quarantining a failure; replacing only the module would leave a test
  // importing symbols that no longer exist. The property the template's test
  // protected — the sitemap cannot silently fall behind what is published — is
  // kept and retargeted at public/, where the pages now are.
  check(
    'the route-derived sitemap is replaced with the clone-derived one',
    readFileSync(join(appDir, 'sitemap.ts'), 'utf8').includes('discoverExportedPages'),
  );
  check(
    'and its test is replaced in the same step, not deleted',
    readFileSync(join(repo, '__tests__', 'app', 'sitemap.test.ts'), 'utf8').includes(
      'lists every exported page exactly once',
    ),
  );
  check(
    'both replacements are reported rather than done silently',
    JSON.stringify(report.cloneSourceFilesWritten) ===
      JSON.stringify([
        'src/app/sitemap.ts',
        '__tests__/app/sitemap.test.ts',
        'src/lib/site.config.ts',
      ]),
  );
  // A 2026-05-era repo has the template sitemap but no site.config; the clone
  // sitemap imports it, so the build failed until one was supplied.
  {
    const cfg = readFileSync(join(repo, 'src', 'lib', 'site.config.ts'), 'utf8');
    check(
      'a repo with no site.config gets one naming the cloned domain',
      cfg.includes("url: 'https://fallback.example'") && cfg.includes('export function siteUrl'),
    );
    check('and its siteUrl strips a trailing slash correctly', cfg.includes("replace(/\\/$/, '')"));
  }
  {
    const own = join(root, 'own-config-repo');
    mkdirSync(join(own, 'src', 'app'), { recursive: true });
    mkdirSync(join(own, 'src', 'lib'), { recursive: true });
    mkdirSync(join(own, 'public'), { recursive: true });
    writeFileSync(join(own, 'src', 'app', 'sitemap.ts'), 'export const routes = []\n');
    writeFileSync(join(own, 'src', 'lib', 'site.config.ts'), 'CHARITY-OWNED\n');
    const ownClone = join(root, 'own-config-clone');
    mkdirSync(ownClone, { recursive: true });
    writeFileSync(join(ownClone, 'index.html'), '<html>home</html>');
    const r = integrate({ clone: ownClone, repo: own, domain: 'own.example' });
    check(
      "an existing site.config is the charity's and is never overwritten",
      readFileSync(join(own, 'src', 'lib', 'site.config.ts'), 'utf8') === 'CHARITY-OWNED\n' &&
        !r.cloneSourceFilesWritten.includes('src/lib/site.config.ts'),
    );
  }
  // A 720-made repo keeps the template's FFC identity; the copy names the site.
  {
    const ir = join(root, 'identity-repo');
    mkdirSync(join(ir, 'src', 'lib'), { recursive: true });
    mkdirSync(join(ir, 'public', '.well-known'), { recursive: true });
    const tpl = [
      "import type { SiteConfig } from './types'",
      'export const siteConfig: SiteConfig = {',
      "  name: 'Free For Charity',",
      "  tagline: 'Free websites for nonprofits',",
      '  mission:',
      "    'Free For Charity helps charities.',",
      "  url: 'https://freeforcharity.github.io',",
      "  contactEmail: 'help@freeforcharity.org',",
      "  keywords: ['nonprofit'],",
      "  social: [{ label: 'X', href: 'https://x.com/ffc' }],",
      "  ein: '46-2471893',",
      "  phone: { display: '(520) 222-8104', tel: '5202228104' },",
      '  addresses: [',
      "    { label: 'HQ', lines: ['1 Main St'], mapUrl: 'https://maps' },",
      '  ],',
      "  themeColor: '#ffffff',",
      '  supportedBy: {',
      "    name: 'Free For Charity',",
      "    url: 'https://freeforcharity.org',",
      "    hubUrl: 'https://freeforcharity.org/hub/',",
      '  },',
      '}',
      '',
    ].join('\n');
    writeFileSync(join(ir, 'src', 'lib', 'site.config.ts'), tpl);
    writeFileSync(
      join(ir, 'public', '.well-known', 'security.txt'),
      'Contact: mailto:help@freeforcharity.org\nCanonical: https://freeforcharity.github.io/.well-known/security.txt\n',
    );
    const res = retireTemplateIdentity(
      ir,
      'emc.example',
      '<title>EMC Professional &amp; Co &#8211; Home</title>',
    );
    const cfg = readFileSync(join(ir, 'src', 'lib', 'site.config.ts'), 'utf8');
    const main = cfg.replace(/supportedBy:\s*\{[^}]*\}/, '');
    check(
      "a template site.config gets the cloned site's name and domain, and loses FFC's EIN, phone, email and addresses",
      res?.name === 'EMC Professional & Co' &&
        cfg.includes("name: 'EMC Professional & Co',") &&
        cfg.includes("url: 'https://emc.example',") &&
        !/46-2471893|222-8104|freeforcharity\.org|Free For Charity/.test(main) &&
        cfg.includes('addresses: [],') &&
        cfg.includes("themeColor: '#ffffff',") &&
        cfg.includes("hubUrl: 'https://freeforcharity.org/hub/'") &&
        readFileSync(join(ir, 'public', '.well-known', 'security.txt'), 'utf8').includes(
          'Canonical: https://emc.example/.well-known/security.txt',
        ),
    );
    mkdirSync(join(ir, 'src', 'data', 'team'), { recursive: true });
    for (const n of ['clarke-moyer', 'chris-rae']) {
      writeFileSync(join(ir, 'src', 'data', 'team', `${n}.json`), '{"name":"x","role":"y"}');
    }
    writeFileSync(
      join(ir, 'src', 'data', 'team.ts'),
      "import clarkeMoyer from './team/clarke-moyer.json'\n" +
        "import chrisRae from './team/chris-rae.json'\n\n" +
        'export type TeamMember = { name: string; role: string }\n\n' +
        'export const team: TeamMember[] = [\n  clarkeMoyer,\n  chrisRae,\n]\n',
    );
    const tr = retireTemplateTeam(ir);
    const teamSrc = readFileSync(join(ir, 'src', 'data', 'team.ts'), 'utf8');
    check(
      "the template's FFC board is removed from the team list",
      tr?.removed.length === 2 &&
        !existsSync(join(ir, 'src', 'data', 'team', 'clarke-moyer.json')) &&
        teamSrc.includes('export const team: TeamMember[] = []') &&
        teamSrc.includes('export type TeamMember') &&
        !teamSrc.includes('import ') &&
        retireTemplateTeam(ir) === null,
    );
    check(
      'a site.config the charity already edited is left alone',
      retireTemplateIdentity(ir, 'emc.example', '<title>Other</title>') === null,
    );
    // A current template: typed pending list, project-path security.txt, a
    // last key with FFC's donation form (Single Page), a "Home - Site" title.
    const cur = join(root, 'identity-current');
    mkdirSync(join(cur, 'src', 'lib'), { recursive: true });
    mkdirSync(join(cur, 'public', '.well-known'), { recursive: true });
    writeFileSync(
      join(cur, 'src', 'lib', 'site.config.ts'),
      [
        "export type PendingField = 'email' | 'phone' | 'address' | 'ein' | 'guidestar'",
        "  | 'social' | 'team' | 'donationUrl' | 'volunteerUrl'",
        '',
        'export const siteConfig: SiteConfig = {',
        "  name: 'Free For Charity',",
        "  tagline: 'Reduce Costs',",
        '  mission:',
        "    'Free For Charity connects students.',",
        "  vulnerabilityDisclosurePath: '/vulnerability-disclosure-policy',",
        "  foundingDate: '2014',",
        "  ein: '46-2471893',",
        '  supportedBy: {',
        "    name: 'Free For Charity',",
        '  },',
        '  integrations: {',
        "    zeffyDonationUrl: 'https://www.zeffy.com/embed/donation-form/free-for-charity-endowment-fund',",
        '  },',
        '}',
        '',
      ].join('\n'),
    );
    writeFileSync(
      join(cur, 'public', '.well-known', 'security.txt'),
      '# keep\nContact: mailto:help@freeforcharity.org\nExpires: 2027-01-01T00:00:00Z\n' +
        'Canonical: https://ffcworkingsite1.org/FFC-IN-Footer_Only_Template/.well-known/security.txt\n' +
        'Policy: https://ffcworkingsite1.org/FFC-IN-Footer_Only_Template/vulnerability-disclosure-policy\n',
    );
    const cr = retireTemplateIdentity(
      cur,
      'harmony.example',
      '<title>Home - Harmony Arts</title><meta name="description" content="Music &#038; art for kids">',
    );
    const ccfg = readFileSync(join(cur, 'src', 'lib', 'site.config.ts'), 'utf8');
    const sec = readFileSync(join(cur, 'public', '.well-known', 'security.txt'), 'utf8');
    check(
      "a current template config is filled for the clone: never named Home, described in the site's words, fields pending, FFC's donation form gone",
      cr?.name === 'Harmony Arts' &&
        ccfg.includes(
          "mission: 'Music & art for kids. The website of Harmony Arts at harmony.example.',",
        ) &&
        ccfg.includes("tagline: 'Music & art for kids',") &&
        ccfg.includes("  integrations: {\n    zeffyDonationUrl: '',\n") &&
        !ccfg.includes('foundingDate') &&
        !ccfg.includes('endowment') &&
        ccfg.includes("  pending: [\n    'email',\n    'phone',\n") &&
        ccfg.includes("    'volunteerUrl',\n  ],\n}") &&
        ccfg.trimEnd().endsWith('}') &&
        cr.remainingFfcIdentity.length === 0,
    );
    check(
      'a description over 50 characters comes from the first real paragraph, else names the site',
      siteDescription(
        '<header><p>Menu menu menu menu menu menu menu menu menu menu menu menu menu</p></header>' +
          '<p>We help families in Grant County find safe housing and food support every day.</p>',
        'Hope',
        'hope.example',
      ) === 'We help families in Grant County find safe housing and food support every day.' &&
        siteDescription('<title>EMC</title>', 'EMC Professional', 'emc-professional.com') ===
          'EMC Professional. The website of EMC Professional at emc-professional.com.' &&
        siteDescription(
          `<meta name="description" content="${'A long description of the charity. '.repeat(2)}">`,
          'X',
          'x.example',
        ) === 'A long description of the charity. A long description of the charity.' &&
        siteDescription('', 'x.org', 'x.org').length > 50 &&
        siteDescription('<meta name="description" content="...">', 'Hope', 'h.org').startsWith(
          'Hope. ',
        ) &&
        siteDescription(
          `<p>&copy; 2024 The Hope Center of Grant County, a charity for families in need.</p><p>Visit us ${'x'.repeat(250)}</p><header-bar></header-bar><p>Hope Center gives families in Grant County food, shelter and a path home.</p>`,
          'Hope',
          'h.org',
        ) === 'Hope Center gives families in Grant County food, shelter and a path home.',
    );
    check(
      'security.txt is rebuilt for the domain, without the template path or FFC contact',
      sec.includes('Canonical: https://harmony.example/.well-known/security.txt\n') &&
        sec.includes('Canonical: https://harmony.example/security.txt\n') &&
        sec.includes('Policy: https://harmony.example/vulnerability-disclosure-policy\n') &&
        sec.includes('Expires: 2027') &&
        sec.includes('# keep') &&
        !/FFC-IN-|freeforcharity/.test(sec),
    );
    check(
      'the site name prefers og:site_name, and falls back to the domain',
      cloneSiteName(
        '<meta property="og:site_name" content="Team Wrangell"><title>Home - X</title>',
        'd',
      ) === 'Team Wrangell' &&
        cloneSiteName('<html></html>', 'x.org') === 'x.org' &&
        cloneSiteName('<title>| Facing Giants</title>', 'facinggiantsnc.org') === 'Facing Giants' &&
        cloneSiteName('<title>Facing Giants -</title>', 'facinggiantsnc.org') === 'Facing Giants' &&
        cloneSiteName(`<meta property="og:site_name" content="St. Mary's Shelter">`, 'd') ===
          "St. Mary's Shelter" &&
        cloneSiteName('<title>Tom &#038; Jerry Fund</title>', 'd') === 'Tom & Jerry Fund' &&
        cloneSiteName('<title>Bad &#99999999999; &#0; Name</title>', 'd') ===
          'Bad &#99999999999; &#0; Name' &&
        cloneSiteName(
          '<meta http-equiv="X-UA-Compatible" content="IE=edge"><meta content="Real Name" property="og:site_name">',
          'd',
        ) === 'Real Name',
    );
    // No CNAME yet (the usual pre-cutover copy): the site is served on github.io
    // under the project path the repo's own drift check names.
    const pre = join(root, 'identity-precutover');
    mkdirSync(join(pre, 'src', 'lib'), { recursive: true });
    mkdirSync(join(pre, 'scripts'), { recursive: true });
    mkdirSync(join(pre, 'public', '.well-known'), { recursive: true });
    writeFileSync(
      join(pre, 'src', 'lib', 'site.config.ts'),
      "export const siteConfig = {\n  name: 'Free For Charity',\n  url: 'https://ffcworkingsite1.org',\n  ein: '46-2471893',\n}\n",
    );
    writeFileSync(
      join(pre, 'scripts', 'check-drift.mjs'),
      "const GITHUB_PAGES_PROJECT_PATH = '/FFC-EX-Pre.example'\n",
    );
    writeFileSync(
      join(pre, 'public', '.well-known', 'security.txt'),
      'Contact: mailto:help@freeforcharity.org\nCanonical: https://ffcworkingsite1.org/FFC-IN-Footer_Only_Template/security.txt\n',
    );
    writeFileSync(join(pre, '.linkinatorrc.json'), '{ "skip": ["^mailto:.*"] }\n');
    retireTemplateIdentity(pre, 'pre.example', '<title>Pre</title>', '');
    const pcfg = readFileSync(join(pre, 'src', 'lib', 'site.config.ts'), 'utf8');
    const psec = readFileSync(join(pre, 'public', '.well-known', 'security.txt'), 'utf8');
    check(
      'without a CNAME the config and security.txt name the github.io project path the drift check reads',
      pcfg.includes("  url: 'https://freeforcharity.github.io',") &&
        psec.includes(
          'Canonical: https://freeforcharity.github.io/FFC-EX-Pre.example/.well-known/security.txt\n',
        ) &&
        psec.includes(
          'Policy: https://freeforcharity.github.io/FFC-EX-Pre.example/vulnerability-disclosure-policy\n',
        ) &&
        !/pre\.example\/|FFC-IN-|freeforcharity\.org/.test(psec),
    );
    check(
      "the retired config's new origin is skipped by the copy's link check",
      readFileSync(join(pre, '.linkinatorrc.json'), 'utf8').includes(
        '"^https://freeforcharity\\\\.github\\\\.io/.*"',
      ),
    );
    {
      const fo = join(root, 'footer-only-child');
      mkdirSync(join(fo, 'scripts'), { recursive: true });
      writeFileSync(
        join(fo, 'scripts', 'check-drift.mjs'),
        "const GITHUB_PAGES_PROJECT_PATH = '/FFC-IN-Footer_Only_Template'\n",
      );
      const wrote = alignDriftProjectPath(fo, 'FFC-EX-nochaos.org');
      check(
        "a Footer-Only child's drift check gets the copy's own project path, once",
        wrote === '/FFC-EX-nochaos.org' &&
          publishedOrigin(fo, 'nochaos.org', '').path === '/FFC-EX-nochaos.org' &&
          alignDriftProjectPath(fo, 'FFC-EX-nochaos.org') === null &&
          alignDriftProjectPath(pre, 'FFC-EX-pre.example') === null,
      );
    }
    check(
      'with no drift check to read, the project path is FFC-EX-<domain>',
      publishedOrigin(join(root, 'no-such-repo'), 'x.org', '').path === '/FFC-EX-x.org' &&
        publishedOrigin(pre, 'x.org', 'x.org').origin === 'https://x.org' &&
        publishedOrigin(pre, 'x.org', 'x.org').path === '',
    );
    // A config the charity filled in (720 repo, nu4children.org): left alone
    // without a CNAME, but a kept CNAME the url disagrees with is aligned.
    const kept = join(root, 'identity-charity-kept-cname');
    mkdirSync(join(kept, 'src', 'lib'), { recursive: true });
    mkdirSync(join(kept, 'public', '.well-known'), { recursive: true });
    const keptCfg =
      "export const siteConfig = {\n  name: 'Nurses United',\n  url: 'https://freeforcharity.github.io',\n  ein: '',\n}\n";
    writeFileSync(join(kept, 'src', 'lib', 'site.config.ts'), keptCfg);
    const keptSec =
      'Contact: mailto:nurses@example.org\nCanonical: https://freeforcharity.github.io/FFC-EX-nu.example/security.txt\n';
    writeFileSync(join(kept, 'public', '.well-known', 'security.txt'), keptSec);
    const untouched = retireTemplateIdentity(kept, 'nu.example', '', '');
    check(
      "a charity's own config with no CNAME is not touched",
      untouched === null &&
        readFileSync(join(kept, 'src', 'lib', 'site.config.ts'), 'utf8') === keptCfg &&
        readFileSync(join(kept, 'public', '.well-known', 'security.txt'), 'utf8') === keptSec,
    );
    const aligned = retireTemplateIdentity(kept, 'nu.example', '', 'nu.example');
    const acfg = readFileSync(join(kept, 'src', 'lib', 'site.config.ts'), 'utf8');
    const asec = readFileSync(join(kept, 'public', '.well-known', 'security.txt'), 'utf8');
    check(
      "a charity's own config whose url disagrees with the kept CNAME gets only url and security.txt aligned",
      aligned?.urlAlignedTo === 'https://nu.example' &&
        acfg.includes("  url: 'https://nu.example',") &&
        acfg.includes("  name: 'Nurses United',") &&
        asec.includes('Contact: mailto:nurses@example.org\n') &&
        asec.includes('Canonical: https://nu.example/.well-known/security.txt\n') &&
        !asec.includes('github.io'),
    );
    check(
      'a front page called "Who We Are" never names the charity; the part the domain spells wins',
      cloneSiteName(
        '<title>Who We Are &#8211; Education and Empowerment</title>',
        'educationandempowerment.org',
      ) === 'Education and Empowerment' &&
        cloneSiteName('<title>Teach Kids | Bright Futures Fund</title>', 'brightfutures.org') ===
          'Bright Futures Fund' &&
        cloneSiteName(
          '<title>Welcome to Bright Futures | Bright Futures Fund</title>',
          'brightfutures.org',
        ) === 'Bright Futures' &&
        cloneSiteName('<title>Arts &#8211; The Arts Fund</title>', 'theartsfund.org') ===
          'The Arts Fund' &&
        cloneSiteName(
          '<title>Putting Kids First &#8211; Kids First Foundation</title>',
          'kidsfirst.org',
        ) !== 'Putting Kids First' &&
        cloneSiteName(
          '<meta property="og:site_name" content="About Us"><title>About Us</title>',
          'x.org',
        ) === 'x.org',
    );
    const shortMeta = siteDescription(
      '<meta name="description" content="Helping kids">',
      'Kid Aid',
      'kidaid.example',
    );
    const nothing = siteDescription('<title>Kid Aid</title>', 'Kid Aid', 'kidaid.example');
    check(
      "the tagline is the description's short first sentence, else the name",
      cloneSiteTagline(shortMeta, 'Kid Aid') === 'Helping kids' &&
        cloneSiteTagline(nothing, 'Kid Aid') === 'Kid Aid' &&
        cloneSiteTagline('x'.repeat(120), 'Kid Aid') === 'Kid Aid' &&
        cloneSiteTagline(
          siteDescription('<title>St. Mary&#39;s</title>', "St. Mary's", 'a.example'),
          "St. Mary's",
        ) === "St. Mary's" &&
        cloneSiteTagline(
          'We tutor children after school. Every weekday, across the county, for free.',
          'Kid Aid',
        ) === 'We tutor children after school',
    );
    {
      const lk = join(root, 'linkinator');
      mkdirSync(lk, { recursive: true });
      const rc = join(lk, '.linkinatorrc.json');
      writeFileSync(
        rc,
        '{\n  "skip": ["^https://ffcworkingsite1\\\\.org/.*", "^mailto:.*"],\n  "timeout": 10000\n}\n',
      );
      const added = ensureLinkinatorSkip(lk, 'https://freeforcharity.github.io');
      const again = ensureLinkinatorSkip(lk, 'https://freeforcharity.github.io');
      const after = JSON.parse(readFileSync(rc, 'utf8'));
      check(
        "a new url origin is added to .linkinatorrc.json's skip list once, as a working regex",
        added === true &&
          again === false &&
          after.skip[0] === '^https://freeforcharity\\.github\\.io/.*' &&
          new RegExp(after.skip[0]).test('https://freeforcharity.github.io/FFC-EX-x/') &&
          !new RegExp(after.skip[0]).test('https://freeforcharityXgithub.io/') &&
          after.timeout === 10000 &&
          after.skip.length === 3,
      );
    }
    const apo = join(root, 'identity-apostrophe');
    mkdirSync(join(apo, 'src', 'lib'), { recursive: true });
    writeFileSync(
      join(apo, 'src', 'lib', 'site.config.ts'),
      "export const siteConfig = {\n  name: 'Free For Charity',\n  tagline: 'x',\n}\n",
    );
    retireTemplateIdentity(apo, 'a.example', `<meta property="og:site_name" content="St. Mary's">`);
    const narrow = join(root, 'identity-narrow');
    mkdirSync(join(narrow, 'src', 'lib'), { recursive: true });
    writeFileSync(
      join(narrow, 'src', 'lib', 'site.config.ts'),
      "export type PendingField = 'email' | 'team'\n\nexport const siteConfig = {\n  name: 'Free For Charity',\n}\n",
    );
    retireTemplateIdentity(narrow, 'n.example', '');
    check(
      "pending lists only the fields the template's PendingField union names",
      readFileSync(join(narrow, 'src', 'lib', 'site.config.ts'), 'utf8').includes(
        "  pending: ['email', 'team'],\n}",
      ),
    );
    check(
      'a name with an apostrophe is double-quoted, as prettier would write it',
      readFileSync(join(apo, 'src', 'lib', 'site.config.ts'), 'utf8').includes(
        `  name: "St. Mary's",\n  tagline: "St. Mary's",`,
      ),
    );
  }
  // FFC's policy pages are kept (the one thing a migration adds), template
  // tests that import a moved route are parked so the type check passes, and a
  // policy page the clone itself publishes still yields to the clone.
  {
    const pr = join(root, 'policy-repo');
    const pa = join(pr, 'src', 'app');
    for (const d of ['privacy-policy', 'cookie-policy', 'about']) {
      mkdirSync(join(pa, d), { recursive: true });
      writeFileSync(join(pa, d, 'page.tsx'), 'export default function X(){return null}\n');
    }
    writeFileSync(join(pa, 'page.tsx'), 'export default function H(){return null}\n');
    mkdirSync(join(pr, 'public'), { recursive: true });
    mkdirSync(join(pr, '__tests__', 'app'), { recursive: true });
    writeFileSync(
      join(pr, '__tests__', 'app', 'root-page.test.tsx'),
      "import Home from '../../src/app/page'\n",
    );
    writeFileSync(
      join(pr, '__tests__', 'app', 'policy.test.tsx'),
      "import P from '../../src/app/privacy-policy/page'\nimport C from '@/app/cookie-policy/page'\n",
    );
    writeFileSync(
      join(pr, '__tests__', 'app', 'about.test.tsx'),
      "import A from '@/app/about/page'\n",
    );
    const pc = join(root, 'policy-clone');
    mkdirSync(join(pc, 'cookie-policy'), { recursive: true });
    writeFileSync(join(pc, 'index.html'), '<html>home</html>');
    writeFileSync(join(pc, 'cookie-policy', 'index.html'), '<html>their cookie page</html>');
    const r = integrate({ clone: pc, repo: pr, domain: 'policy.example' });
    check(
      'the FFC privacy policy route is kept beside the clone',
      existsSync(join(pa, 'privacy-policy', 'page.tsx')),
    );
    check(
      'a policy page the clone publishes itself still yields to the clone',
      !existsSync(join(pa, 'cookie-policy', 'page.tsx')),
    );
    check(
      'non-policy template pages are still moved aside',
      !existsSync(join(pa, 'about', 'page.tsx')) && !existsSync(join(pa, 'page.tsx')),
    );
    check(
      'tests importing a moved route are parked with a .disabled suffix, not deleted',
      JSON.stringify([...r.parkedTemplateTests].sort()) ===
        JSON.stringify([
          '__tests__/app/about.test.tsx',
          '__tests__/app/policy.test.tsx',
          '__tests__/app/root-page.test.tsx',
        ]) &&
        existsSync(
          join(pr, '_disabled_template_routes', '__tests__', 'app', 'root-page.test.tsx.disabled'),
        ),
    );
    check('report.appRoutesRemaining counts the kept policy route', r.appRoutesRemaining === 1);
    const deep = readFileSync(join(pr, 'public', 'cookie-policy', 'index.html'), 'utf8');
    check(
      "the footer's policy links are document-relative, so the github.io preview finds them",
      deep.includes('href="../privacy-policy/"') &&
        !/\b(?:href|src)="\/(?!\/)/.test(deep) &&
        r.relativized.files >= 1,
    );
  }
  // 702 passes --repo as a RELATIVE path. Run 47604918844 parked nothing because
  // a relative appDir never prefixed the absolute paths resolve() returns.
  {
    const rr = join(root, 'relative-repo');
    mkdirSync(join(rr, 'src', 'app'), { recursive: true });
    writeFileSync(join(rr, 'src', 'app', 'page.tsx'), 'export default function H(){return null}\n');
    mkdirSync(join(rr, 'public'), { recursive: true });
    mkdirSync(join(rr, '__tests__', 'app'), { recursive: true });
    writeFileSync(
      join(rr, '__tests__', 'app', 'root-page.test.tsx'),
      "import Home from '../../src/app/page'\n",
    );
    const rc = join(root, 'relative-clone');
    mkdirSync(rc, { recursive: true });
    writeFileSync(join(rc, 'index.html'), '<html>home</html>');
    const cwd = process.cwd();
    let r;
    try {
      process.chdir(root);
      r = integrate({ clone: 'relative-clone', repo: 'relative-repo', domain: 'rel.example' });
    } finally {
      process.chdir(cwd);
    }
    check(
      'orphaned tests are parked when --repo is a relative path',
      JSON.stringify(r.parkedTemplateTests) ===
        JSON.stringify(['__tests__/app/root-page.test.tsx']),
    );
  }
  // A repo that never carried the template's sitemap has nothing to correct,
  // and writing one in would invent a route it never asked for.
  {
    const bare = join(root, 'no-sitemap-repo');
    mkdirSync(join(bare, 'src', 'app'), { recursive: true });
    mkdirSync(join(bare, 'public'), { recursive: true });
    const bareClone = join(root, 'no-sitemap-clone');
    mkdirSync(bareClone, { recursive: true });
    writeFileSync(join(bareClone, 'index.html'), '<html>home</html>');
    writeFileSync(join(bareClone, 'CNAME'), 'from-the-clone.example\n');
    const r = integrate({ clone: bareClone, repo: bare, domain: 'x.example' });
    check(
      'a repo with no template sitemap is left alone',
      r.cloneSourceFilesWritten.length === 0 && !existsSync(join(bare, 'src', 'app', 'sitemap.ts')),
    );
    check(
      "a repo with no CNAME gets none before cutover, not --domain and not the clone's",
      !existsSync(join(bare, 'public', 'CNAME')) && r.cname === null,
    );
  }
  // The templates are delivered verbatim, so a checkout missing one must stop
  // the run rather than ship a sitemap describing routes that no longer exist.
  {
    const orphan = join(root, 'orphan-repo');
    mkdirSync(join(orphan, 'src', 'app'), { recursive: true });
    mkdirSync(join(orphan, 'public'), { recursive: true });
    writeFileSync(join(orphan, 'src', 'app', 'sitemap.ts'), 'export const routes = []\n');
    const orphanClone = join(root, 'orphan-clone');
    mkdirSync(orphanClone, { recursive: true });
    writeFileSync(join(orphanClone, 'index.html'), '<html>home</html>');
    let threw = '';
    try {
      integrate({
        clone: orphanClone,
        repo: orphan,
        domain: 'x.example',
        assetsDir: join(root, 'nowhere'),
      });
    } catch (err) {
      threw = err?.message ?? '';
    }
    check(
      'a missing template stops the run and names the file',
      threw.includes('clone-sitemap.ts') && threw.includes('missing'),
    );
  }

  check(
    'the `_clone-host` sentinel is deleted, not filed into the backup',
    !existsSync(join(appDir, '_clone-host')) &&
      !existsSync(join(repo, '_disabled_template_routes', '_clone-host')) &&
      report.removedDeadSentinels.length === 2,
  );
  check(
    'real template routes are moved to the backup, not deleted',
    report.disabledTemplateRoutes.length === 2 &&
      existsSync(join(repo, '_disabled_template_routes', 'page.tsx')) &&
      existsSync(join(repo, '_disabled_template_routes', 'contact', 'page.tsx')),
  );
  check('no routable page survives under src/app', report.appRoutesRemaining === 0);
  check('layout.tsx is left alone', existsSync(join(appDir, 'layout.tsx')));
  check(
    'the clone replaces public/ and httrack cruft is gone',
    existsSync(join(repo, 'public', 'index.html')) &&
      existsSync(join(repo, 'public', 'contact', 'index.html')) &&
      !existsSync(join(repo, 'public', 'hts-cache')) &&
      !existsSync(join(repo, 'public', '0123456789abcdef')),
  );
  check(
    'an existing CNAME wins over --domain and survives the public/ wipe',
    readFileSync(join(repo, 'public', 'CNAME'), 'utf8').trim() === 'kept.example' &&
      report.cname === 'kept.example',
  );
  // The exception PRESERVED_PUBLIC_FILES documents, asserted as behaviour.
  // Removing CNAME from that list is behaviour-neutral on its own — the
  // explicit write overwrites either way — so only this pins the rule that
  // actually governs it, and distinguishes CNAME from `_headers` above.
  check(
    'the CNAME the repo already published beats one shipped by the clone',
    readFileSync(join(repo, 'public', 'CNAME'), 'utf8').trim() === 'kept.example',
  );
  check(
    'CNAME is governed by its own step, not by the carried-file mechanism',
    isUncarriedPublicRootFile('CNAME'),
  );
  // Both directions. A predicate that answered `true` for everything would
  // satisfy the three positives alone -- and would wipe the root wholesale,
  // which is the defect this rule replaced. The labelled report name is the
  // one 706 writes per host, and it is spelled out rather than derived
  // because the pattern has to survive a hostname full of dots.
  check(
    'the pipeline owns exactly the report names, CNAME and HTML, and nothing else',
    isUncarriedPublicRootFile('wp-capture-report.json') &&
      isUncarriedPublicRootFile('wp-capture-report.school.newheightseducation.org.json') &&
      isUncarriedPublicRootFile('index.html') &&
      isUncarriedPublicRootFile('About-Us.HTM') &&
      !isUncarriedPublicRootFile('favicon.ico') &&
      !isUncarriedPublicRootFile('android-chrome-512x512.png') &&
      !isUncarriedPublicRootFile('_headers') &&
      // `.htm` is HTML; `.htaccess` and `.html-template` are not, and a
      // pattern loose enough to catch them would start eating real files.
      !isUncarriedPublicRootFile('.htaccess') &&
      !isUncarriedPublicRootFile('notes.html.bak'),
  );
  check(
    'public/ is excluded from Prettier',
    readFileSync(join(repo, '.prettierignore'), 'utf8').includes('public/'),
  );
  // The ESLint half asserted that `.eslintignore` CONTAINED public/ — which it
  // did, while ESLint 9 ignored that file and linted the mirror anyway. The
  // assertion has to be about the file ESLint actually reads.
  check(
    'public/ is excluded in the flat config ESLint 9 actually reads',
    readFileSync(join(repo, 'eslint.config.mjs'), 'utf8').includes("'public/**'"),
  );
  // A real parse, not a substring match: the ignore is inserted by regex, and a
  // config this script corrupts would fail ESLint at run time in the charity's
  // repo rather than here. `node --check` parses without executing.
  check(
    'the flat config still parses as an ES module after the edit',
    spawnSync(process.execPath, ['--check', join(repo, 'eslint.config.mjs')], {
      encoding: 'utf8',
    }).status === 0,
  );
  // The guard exists so an unrecognised config is LOUD rather than silently
  // unignored — which is precisely how the .eslintignore version shipped broken.
  // Without this case the guard is untestable: every other fixture has the
  // anchor, so deleting the check changes nothing and the mutation survives.
  // A config with no `ignores` is still a valid config, and refusing it would
  // break a conversion for a repo that has done nothing wrong. `export default
  // [` takes a leading ignores-only element — the documented way to declare
  // global ignores — which needs no understanding of what follows it.
  check(
    'a flat config with no ignores array gets an ignores-only element prepended',
    (() => {
      const bare = mkdtempSync(join(tmpdir(), 'integrate-noanchor-'));
      const cfg = join(bare, 'eslint.config.mjs');
      writeFileSync(cfg, 'export default [\n  { rules: {} },\n]\n');
      // Caught rather than allowed to escape: without this the prepend path
      // is still "detected" if it regresses, but as a crashed self-test
      // reporting zero failures, which reads as a passing suite that died.
      try {
        ensureEslintIgnoresPublic(bare);
      } catch {
        return false;
      }
      const after = readFileSync(cfg, 'utf8');
      return (
        after.includes("{ ignores: ['public/**'] }") &&
        spawnSync(process.execPath, ['--check', cfg], { encoding: 'utf8' }).status === 0
      );
    })(),
  );
  // …but a shape neither anchor recognises is still LOUD rather than silently
  // unignored, which is precisely how the .eslintignore version shipped broken.
  // Without this case that guard is untestable: every other fixture matches an
  // anchor, so deleting the throw changes nothing and the mutation survives.
  check(
    'a flat config matching neither anchor is a hard error, not a silent no-op',
    (() => {
      const odd = mkdtempSync(join(tmpdir(), 'integrate-unknown-'));
      writeFileSync(
        join(odd, 'eslint.config.mjs'),
        'const c = [{ rules: {} }]\nexport default c\n',
      );
      try {
        ensureEslintIgnoresPublic(odd);
        return false; // it returned quietly: the mirror would be linted as source
      } catch (err) {
        return /ignores|public\/\*\*/.test(err.message);
      }
    })(),
  );
  // A CommonJS flat config. `eslint.config.cjs` and `.cts` are in the filename
  // list, and a plain `eslint.config.js` is CommonJS in any package without
  // `"type": "module"` — the default — so this is the common shape, not an
  // exotic one. It matched neither branch and fell through to the throw,
  // failing a conversion for a repo whose config is perfectly valid.
  {
    const cjs = join(root, 'cjs-repo');
    mkdirSync(join(cjs, 'src', 'app'), { recursive: true });
    mkdirSync(join(cjs, 'public'), { recursive: true });
    writeFileSync(join(cjs, 'eslint.config.cjs'), 'module.exports = [\n  { rules: {} },\n]\n');
    const cjsClone = join(root, 'cjs-clone');
    mkdirSync(cjsClone, { recursive: true });
    writeFileSync(join(cjsClone, 'index.html'), '<html>home</html>');
    let threw = '';
    try {
      integrate({ clone: cjsClone, repo: cjs, domain: 'x.example' });
    } catch (err) {
      threw = err?.message ?? String(err);
    }
    const after = existsSync(join(cjs, 'eslint.config.cjs'))
      ? readFileSync(join(cjs, 'eslint.config.cjs'), 'utf8')
      : '';
    check(
      'a CommonJS flat config is prepended to rather than rejected',
      threw === '' && after.includes("{ ignores: ['public/**'] }"),
    );
    check(
      'and the prepend lands inside the array, not before module.exports',
      after.indexOf('module.exports = [') < after.indexOf("{ ignores: ['public/**'] }"),
    );
    // The legacy file ESLint 9 does not read must NOT be the fallback here.
    check(
      'no .eslintignore is written for a repo that has a flat config',
      !existsSync(join(cjs, '.eslintignore')),
    );
  }

  check(
    'a repo with no flat config still gets the legacy .eslintignore',
    (() => {
      const legacyRepo = mkdtempSync(join(tmpdir(), 'integrate-legacy-'));
      ensureEslintIgnoresPublic(legacyRepo);
      return readFileSync(join(legacyRepo, '.eslintignore'), 'utf8').includes('public/');
    })(),
  );
  check(
    'the edit keeps the entries that were already there',
    (() => {
      const src = readFileSync(join(repo, 'eslint.config.mjs'), 'utf8');
      return src.includes("'node_modules/**'") && src.includes("'.next/**'");
    })(),
  );
  check(
    'a template file the drift check requires survives the public/ wipe',
    existsSync(join(repo, 'public', '.well-known', 'security.txt')) &&
      readFileSync(join(repo, 'public', '.well-known', 'security.txt'), 'utf8').includes(
        'Contact:',
      ),
  );
  check(
    'the root-path security.txt fallback and _headers survive too',
    existsSync(join(repo, 'public', 'security.txt')) &&
      existsSync(join(repo, 'public', '_headers')),
  );
  // Reads that tolerate absence. A bare readFileSync here THROWS when the file
  // is missing, which is precisely the state these three cases exist to detect
  // — so the self-test would die with ENOENT instead of printing FAIL, and a
  // crashed run is indistinguishable from a harness that could not start.
  // Found by mutation testing: dropping the recursive walk, and dropping the
  // map write, both produced a stack trace rather than a named failure.
  const keptText = (...parts) => {
    const abs = join(repo, 'public', ...parts);
    return existsSync(abs) ? readFileSync(abs, 'utf8') : null;
  };
  check(
    'the template asset directories survive the public/ wipe',
    keptText('Images', 'figma-hero-img.webp') === 'HERO' &&
      keptText('Svgs', 'footerImage.svg') === '<svg/>',
  );
  check(
    'a preserved directory is walked recursively, not just its top level',
    keptText('Images', 'nested', 'deep.webp') === 'DEEP',
  );
  check(
    'the captured site still wins inside a preserved directory',
    keptText('Images', 'logo.webp') === 'CLONE-LOGO',
  );
  check(
    'the captured site wins where it ships its own file at a preserved path',
    readFileSync(join(repo, 'public', '_headers'), 'utf8').includes('from-the-clone'),
  );
  check(
    'a root-level template file NO list names survives — the rule tracks, not enumerates',
    keptText('template-gained-this-later.txt') === 'UNLISTED',
  );
  check(
    'every template icon at the root of public/ survives the wipe',
    keptText('favicon.ico') === 'ICO' &&
      keptText('icon.png') === 'ICON' &&
      keptText('apple-icon.png') === 'APPLE' &&
      keptText('android-chrome-192x192.png') === 'A192' &&
      keptText('android-chrome-512x512.png') === 'A512',
  );
  check(
    "a previous run's captured PAGE does NOT survive the wipe",
    keptText('stale-page.html') === null,
  );
  check(
    "a previous run's capture report does NOT survive the wipe",
    keptText('wp-capture-report.oldsub.json') === null,
  );
  check(
    "…and the report at the plain name is this run's, not the one that was there",
    keptText('wp-capture-report.json') === '{"stale":false}',
  );
  check(
    'a template DIRECTORY the list does not name is still wiped',
    keptText('videos', 'mission-video.mp4') === null,
  );

  // Re-clone and integrate again, as a repeat 702 dispatch does: nothing is
  // left to move or remove, and the ignore files must not grow a duplicate
  // entry. This is the pass where the old code recreated the sentinel.
  const again = integrate({ clone, repo, domain: 'fallback.example' });
  check(
    're-running is idempotent',
    again.disabledTemplateRoutes.length === 0 &&
      again.removedDeadSentinels.length === 0 &&
      again.appRoutesRemaining === 0 &&
      readFileSync(join(repo, '.prettierignore'), 'utf8').split('public/').length === 2,
  );

  // countRoutablePages() is exercised directly, not through integrate(): that
  // sweeps every page-shaped file first, so a private page never survives long
  // enough for the report to disagree. The distinction is the whole point of
  // this change, so it gets pinned at the source.
  const routeFixture = join(root, 'routes', 'app');
  mkdirSync(join(routeFixture, '_private'), { recursive: true });
  mkdirSync(join(routeFixture, '(group)'), { recursive: true });
  mkdirSync(join(routeFixture, 'about'), { recursive: true });
  for (const d of ['_private', '(group)', 'about', '.']) {
    writeFileSync(join(routeFixture, d, 'page.tsx'), 'export default function P(){return null}');
  }
  check(
    'a page in a private folder is not counted as a route, but a route group is',
    countRoutablePages(routeFixture) === 3,
  );

  // -- flat-config precedence, measured against ESLint's own loader ---------
  // Writing the ignore into a config ESLint does not read is the SAME failure
  // this function was written to fix, one layer over — and it is silent, so
  // only an explicit case catches it.
  {
    const both = join(root, 'eslint-precedence');
    mkdirSync(both, { recursive: true });
    const shape = (marker) =>
      `const c = [\n  {\n    ignores: [\n      '${marker}/**',\n    ],\n  },\n]\n\nexport default c\n`;
    writeFileSync(join(both, 'eslint.config.js'), shape('from-js'));
    writeFileSync(join(both, 'eslint.config.mjs'), shape('from-mjs'));
    ensureEslintIgnoresPublic(both);
    check(
      'with both .js and .mjs present the ignore goes into .js, which ESLint prefers',
      readFileSync(join(both, 'eslint.config.js'), 'utf8').includes("'public/**'") &&
        !readFileSync(join(both, 'eslint.config.mjs'), 'utf8').includes("'public/**'"),
    );
  }
  {
    // A TypeScript flat config is a config, not an absent one. Omitting these
    // sent such a repo down the .eslintignore branch, which ESLint 9+ ignores.
    const ts = join(root, 'eslint-ts');
    mkdirSync(ts, { recursive: true });
    writeFileSync(
      join(ts, 'eslint.config.ts'),
      "const c = [\n  {\n    ignores: [\n      'node_modules/**',\n    ],\n  },\n]\n\nexport default c\n",
    );
    ensureEslintIgnoresPublic(ts);
    check(
      'an eslint.config.ts is edited rather than falling through to .eslintignore',
      readFileSync(join(ts, 'eslint.config.ts'), 'utf8').includes("'public/**'") &&
        !existsSync(join(ts, '.eslintignore')),
    );
  }
  check(
    "the filename list matches ESLint's documented resolution order exactly",
    JSON.stringify(ESLINT_FLAT_CONFIGS) ===
      JSON.stringify([
        'eslint.config.js',
        'eslint.config.mjs',
        'eslint.config.cjs',
        'eslint.config.ts',
        'eslint.config.mts',
        'eslint.config.cts',
      ]),
  );

  rmSync(root, { recursive: true, force: true });
  {
    // Redesign chrome is stripped; the Footer-only template's footer is not.
    const ra = join(mkdtempSync(join(tmpdir(), 'chrome-')), 'app');
    mkdirSync(ra, { recursive: true });
    writeFileSync(
      join(ra, 'layout.tsx'),
      "import './globals.css'\nimport Header from '@/components/Header'\nimport Footer from '@/components/Footer'\n" +
        'export default function L({ children }) {\n  return (\n    <body>\n      <Header />\n      <main>{children}</main>\n      <Footer />\n    </body>\n  )\n}\n',
    );
    const got = stripRedesignChrome(ra);
    const out = readFileSync(join(ra, 'layout.tsx'), 'utf8');
    {
      const pa = join(mkdtempSync(join(tmpdir(), 'chrome-')), 'app');
      mkdirSync(pa, { recursive: true });
      writeFileSync(
        join(pa, 'layout.tsx'),
        "import Header from '@/components/Header'\nimport Footer from '@/components/Footer'\n" +
          'export default function L({ children }) {\n  return (<body><Header active="home" />{children}<Footer>x</Footer></body>)\n}\n',
      );
      const r = stripRedesignChrome(pa);
      const o = readFileSync(join(pa, 'layout.tsx'), 'utf8');
      check(
        'props and open/close spellings are removed with their import',
        r.join(',') === 'Header,Footer' && !o.includes('Header') && !o.includes('Footer'),
      );
    }
    check(
      'a redesign Header/Footer is removed from the root layout',
      got.join(',') === 'Header,Footer' &&
        !out.includes('Header') &&
        !out.includes('Footer') &&
        out.includes('<main>{children}</main>'),
    );
    const ta = join(mkdtempSync(join(tmpdir(), 'chrome-')), 'app');
    mkdirSync(ta, { recursive: true });
    const tpl =
      "import Footer from './../components/footer'\nimport CookieConsent from './../components/cookie-consent'\n" +
      'export default function L({ children }) {\n  return (<body>{children}<Footer /><CookieConsent /></body>)\n}\n';
    writeFileSync(join(ta, 'layout.tsx'), tpl);
    check(
      "the template's own footer and cookie consent are left alone",
      stripRedesignChrome(ta).length === 0 && readFileSync(join(ta, 'layout.tsx'), 'utf8') === tpl,
    );
  }
  {
    const rr = mkdtempSync(join(tmpdir(), 'e2e-'));
    mkdirSync(join(rr, 'tests'), { recursive: true });
    writeFileSync(
      join(rr, 'tests', 'copyright.spec.ts'),
      "test('x', async ({ page }) => { await page.goto('/') })",
    );
    writeFileSync(
      join(rr, 'tests', 'policy.spec.ts'),
      "test('y', async ({ page }) => { await page.goto('/privacy-policy/') })",
    );
    const moved = parkHomePageE2eSpecs(rr, join(rr, '_disabled_template_routes'));
    check(
      "a spec that opens '/' is parked; one that opens only a policy page stays",
      moved.join() === 'tests/copyright.spec.ts' &&
        existsSync(join(rr, 'tests', 'policy.spec.ts')) &&
        existsSync(
          join(rr, '_disabled_template_routes', 'e2e', 'tests', 'copyright.spec.ts.disabled'),
        ),
    );
  }
  {
    // Generated clone smoke spec.
    const sr = mkdtempSync(join(tmpdir(), 'integrate-smoke-'));
    const pub = join(sr, 'public');
    for (const d of ['about', 'about/team', 'wp-json', 'old'])
      mkdirSync(join(pub, d), { recursive: true });
    writeFileSync(join(pub, 'index.html'), '<p>h</p>');
    writeFileSync(join(pub, 'about', 'index.html'), '<p>a</p>');
    writeFileSync(join(pub, 'about', 'team', 'index.html'), '<p>t</p>');
    writeFileSync(join(pub, 'wp-json', 'index.html'), '{}');
    writeFileSync(join(pub, 'old', 'index.html'), '<meta http-equiv="refresh" content="0;url=/">');
    check(
      'smokePages takes / and real routes, shallowest first, skipping wp-* and redirect stubs',
      JSON.stringify(smokePages(pub)) === JSON.stringify(['/', '/about/', '/about/team/']),
    );
    check(
      'no smoke spec without a Playwright tests/ dir',
      writeCloneSmokeSpec(sr, pub, 'x.org') === null,
    );
    mkdirSync(join(sr, 'tests'));
    writeFileSync(join(sr, 'playwright.config.ts'), 'export default {}');
    const written = writeCloneSmokeSpec(sr, pub, 'www.Example.org');
    const body = existsSync(join(sr, CLONE_SMOKE_SPEC))
      ? readFileSync(join(sr, CLONE_SMOKE_SPEC), 'utf8')
      : '';
    check(
      'the smoke spec lists the pages, targets the bare old host, and checks the FFC footer',
      written === CLONE_SMOKE_SPEC &&
        body.includes("'/about/team/'") &&
        body.includes("const OLD_HOST = 'example.org'") &&
        body.includes('#ffc-standard-footer'),
    );
    check('a non-Divi home page gets no phone-menu test', !body.includes('phone menu'));
    writeFileSync(join(pub, 'index.html'), '<span class="mobile_menu_bar"></span><p>h</p>');
    writeCloneSmokeSpec(sr, pub, 'example.org');
    check(
      'a Divi home page gets a 390px phone-menu tap that needs a visible menu link',
      readFileSync(join(sr, CLONE_SMOKE_SPEC), 'utf8').includes(
        "page.locator('.et_mobile_menu a:visible').first()).toBeVisible()",
      ),
    );
    check(
      'the generated spec is not itself parked as a home-page spec on a re-clone',
      parkHomePageE2eSpecs(sr, join(sr, '_disabled_template_routes')).length === 0,
    );
  }
  {
    // Policy re-wrap wired into the repo's build, once.
    const pr = mkdtempSync(join(tmpdir(), 'integrate-wrap-'));
    writeFileSync(
      join(pr, 'package.json'),
      '{\n  "files": ["out"],\n  "scripts": {\n    "build": "next build"\n  }\n}\n',
    );
    installPolicyWrap(pr);
    installPolicyWrap(pr);
    const pkg = JSON.parse(readFileSync(join(pr, 'package.json'), 'utf8'));
    check(
      'the policy re-wrap is copied in and appended to the build script exactly once',
      pkg.scripts.build === `next build && node ${POLICY_WRAP_SCRIPT} out` &&
        readFileSync(join(pr, 'package.json'), 'utf8').includes('"files": ["out"],') &&
        existsSync(join(pr, POLICY_WRAP_SCRIPT)),
    );
    const other = mkdtempSync(join(tmpdir(), 'integrate-wrap-'));
    writeFileSync(join(other, 'package.json'), '{"scripts":{"build":"vite build"}}');
    check('a non-Next build script is left alone', installPolicyWrap(other) === false);
    check(
      'the copied re-wrap script is kept out of the repo prettier and legacy eslint runs, once',
      readFileSync(join(pr, '.prettierignore'), 'utf8').split(POLICY_WRAP_SCRIPT).length === 2 &&
        readFileSync(join(pr, '.eslintignore'), 'utf8').split(POLICY_WRAP_SCRIPT).length === 2,
    );
    const fr = mkdtempSync(join(tmpdir(), 'integrate-wrap-'));
    writeFileSync(join(fr, 'package.json'), '{"scripts":{"build":"next build"}}');
    writeFileSync(join(fr, 'eslint.config.mjs'), 'export default [\n  { rules: {} },\n]\n');
    installPolicyWrap(fr);
    installPolicyWrap(fr);
    const flat = readFileSync(join(fr, 'eslint.config.mjs'), 'utf8');
    check(
      'a flat eslint config gains the re-wrap script in its ignores, once',
      flat.split(`'${POLICY_WRAP_SCRIPT}'`).length === 2 && flat.includes("'public/**'"),
    );
  }
  {
    const od = mkdtempSync(join(tmpdir(), 'integrate-big-'));
    mkdirSync(join(od, 'wp-content'), { recursive: true });
    writeFileSync(join(od, 'wp-content', 'big.qt'), Buffer.alloc(2048));
    writeFileSync(join(od, 'wp-content', 'small.jpg'), Buffer.alloc(10));
    const dropped = dropOversizeFiles(od, od, 1024);
    check(
      'files over the GitHub limit are dropped and named; smaller ones stay',
      dropped.length === 1 &&
        dropped[0].startsWith(join('wp-content', 'big.qt')) &&
        !existsSync(join(od, 'wp-content', 'big.qt')) &&
        existsSync(join(od, 'wp-content', 'small.jpg')),
    );
  }
  console.log(failures ? `\n${failures} self-test failure(s)` : '\nall self-tests passed');
  process.exit(failures ? 1 : 0);
}

if (process.argv.includes('--self-test')) selfTest();

const clone = arg('clone');
const repo = arg('repo');
const domain = arg('domain');
// The GitHub repository name, for the footer's "Manage this site" link.
const repoName = arg('repo-name') || (domain ? defaultRepoName(domain) : undefined);
if (!clone || !repo || !domain) {
  console.error(
    'Usage: --clone <cloneSiteRoot> --repo <nextRepoDir> --domain <apexDomain> [--repo-name <FFC-EX-name>]',
  );
  process.exit(2);
}
if (!existsSync(join(clone, 'index.html'))) {
  console.error(`[integrate] no index.html in clone root ${clone}`);
  process.exit(1);
}

console.error(
  '[integrate] ' + JSON.stringify(integrate({ clone, repo, domain, repoName }), null, 2),
);
