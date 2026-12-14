/**
 * "Manage this site": the FFC standard that tells a charity's team how to
 * change their website.
 *
 * Every FFC-EX site carries a "Manage this site" link in its footer. The link
 * goes to the site's own GitHub repository, at the README's
 * `## Manage this site` section, which points site owners (the charity's
 * staff and board) and site managers (volunteers) at the AI setup and the
 * training on ffcadmin.org. Clarke asked for this on 2026-12-13; the first
 * site to carry it was FFC-EX-nj4israel.org (PR 101).
 *
 * The README section is short on purpose: it holds only what is specific to
 * the repository (its name) and links to the ffcadmin.org pages, which hold
 * the steps. A change to the steps is then one ffcadmin edit, not a sweep of
 * every charity repository.
 *
 * Used by integrate-clone-into-nextjs.mjs (workflow 702) and, from the
 * command line, by a fleet sweep:
 *
 *   node scripts/manage-this-site-lib.mjs --readme <README.md> --repo <FFC-EX-name>
 *   node scripts/manage-this-site-lib.mjs --self-test
 */

import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

export const MANAGE_ANCHOR = 'manage-this-site';
export const MANAGE_HEADING = '## Manage this site';
export const MANAGE_LINK_TEXT = 'Manage this site';

/**
 * The ffcadmin.org pages the section links to. Each one is a route in
 * FreeForCharity/FFC-IN-ffcadmin.org (`src/app/<path>/page.tsx`), checked on
 * 2026-12-13. The fleet audit should re-check them.
 */
export const FFCADMIN_PAGES = {
  siteOwner: 'https://ffcadmin.org/site-owner/',
  acceptInvitation: 'https://ffcadmin.org/site-owner/accept-invitation/',
  ownerTraining: 'https://ffcadmin.org/site-owner/training/',
  commonEdits: 'https://ffcadmin.org/site-owner/common-edits/',
  webDeveloperTraining: 'https://ffcadmin.org/training/web-developer/',
  devEnvironment: 'https://ffcadmin.org/developer-environment-setup/',
  guides: 'https://ffcadmin.org/guides/',
};

export const CLAUDE_SKILLS_URL = 'https://github.com/FreeForCharity/FFC-IN-Claude-Plugins';
export const GEMINI_SKILLS_URL =
  'https://github.com/FreeForCharity/FFC-IN-Gemini-Gems/releases/download/latest/free-for-charity-helper.zip';

/** A GitHub repository name; rejects anything that could break out of HTML or Markdown. */
export function assertRepoName(repo) {
  const s = String(repo ?? '');
  if (!/^[A-Za-z0-9._-]{1,100}$/.test(s)) {
    throw new Error(`not a GitHub repository name: ${JSON.stringify(s)}`);
  }
  return s;
}

/** The repository name workflow 702 and 701 use for a domain. */
export function defaultRepoName(domain) {
  return assertRepoName(`FFC-EX-${String(domain ?? '').trim()}`);
}

/** Where the footer link goes: the README section in the site's own repository. */
export function manageThisSiteUrl(repo) {
  return `https://github.com/FreeForCharity/${assertRepoName(repo)}#${MANAGE_ANCHOR}`;
}

/** The README section, ending in a newline. */
export function manageThisSiteSection(repo) {
  const name = assertRepoName(repo);
  const p = FFCADMIN_PAGES;
  return `${MANAGE_HEADING}

The "Manage this site" link in the website footer points here. Anyone on the charity's team who
wants to change the website starts with this section.

### Site owners: the charity's staff and board

You decide what the site says. You do not need to know any code. You describe a change in plain
English to an AI assistant, check the preview, and approve it.

1. **Get access.** Create a free GitHub account with two-factor sign-in turned on, then ask FFC
   to add you to this repository. Then
   [accept the repository invitation](${p.acceptInvitation}).
2. **Set up your AI assistant once.** Follow
   [Edit your charity's website](${p.siteOwner}). It covers the one-time AI assistant and GitHub
   setup. When it asks which repository to use, give it \`FreeForCharity/${name}\`.
3. **Take the training.** [Site owner training](${p.ownerTraining}) covers making a first edit,
   previewing it and publishing it safely.
4. **Look up common changes.** The [common edits cookbook](${p.commonEdits}) shows how to update
   contact details, add an event, or swap a photo.

The optional FFC helper skills give your assistant FFC's rules and steps:

- Claude: <${CLAUDE_SKILLS_URL}>
- Gemini: <${GEMINI_SKILLS_URL}>

### Site managers: volunteers who make larger changes

You work in this repository directly, with an AI coding assistant or by hand.

- [Web developer training](${p.webDeveloperTraining})
- [Developer environment setup](${p.devEnvironment}), with separate guides for each AI coding
  tool
- [All FFC guides](${p.guides})

### Getting help

The help section of [Edit your charity's website](${p.siteOwner}) explains how to reach FFC,
including by text message. Please don't post personal details in GitHub issues; this repository
is public.
`;
}

/**
 * Add the section to a README that lacks one. It goes before the first `## `
 * heading, so it is the first thing a visitor from the footer link reads;
 * with no `## ` heading it is appended. A README that already has a
 * `## Manage this site` heading is returned unchanged, so a hand-edited
 * section is never overwritten.
 */
export function ensureManageThisSiteSection(readme, repo) {
  const section = manageThisSiteSection(repo);
  const text = String(readme ?? '').replace(/\r\n/g, '\n');
  if (/^##\s+Manage this site\s*$/im.test(text)) return String(readme ?? '');
  if (!text.trim()) return `# ${assertRepoName(repo)}\n\n${section}`;
  // The first level-2 heading outside a fenced code block.
  const lines = text.split('\n');
  let inFence = false;
  for (let i = 0; i < lines.length; i++) {
    if (/^\s*(```|~~~)/.test(lines[i])) inFence = !inFence;
    else if (!inFence && /^##\s/.test(lines[i])) {
      const before = lines.slice(0, i).join('\n').replace(/\n*$/, '\n\n');
      return before + section + '\n' + lines.slice(i).join('\n');
    }
  }
  return text.replace(/\n*$/, '\n\n') + section;
}

/** Update a README file in place. Returns true when it changed. */
export function ensureManageThisSiteReadme(readmePath, repo) {
  const before = existsSync(readmePath) ? readFileSync(readmePath, 'utf8') : '';
  const after = ensureManageThisSiteSection(before, repo);
  if (after === before) return false;
  writeFileSync(readmePath, after);
  return true;
}

function selfTest() {
  let failures = 0;
  const check = (name, cond) => {
    console.log(`${cond ? 'ok  ' : 'FAIL'} ${name}`);
    if (!cond) failures++;
  };
  const repo = 'FFC-EX-example.org';
  check(
    'url points at the README anchor',
    manageThisSiteUrl(repo) ===
      'https://github.com/FreeForCharity/FFC-EX-example.org#manage-this-site',
  );
  let threw = false;
  try {
    manageThisSiteUrl('x"><script>');
  } catch {
    threw = true;
  }
  check('rejects a name that is not a repository name', threw);
  const readme = '# Example\n\nIntro.\n\n```\n## not a heading\n```\n\n## Build\n\nnpm ci\n';
  const out = ensureManageThisSiteSection(readme, repo);
  check(
    'section goes before the first real ## heading',
    out.indexOf(MANAGE_HEADING) > out.indexOf('## not a heading') &&
      out.indexOf(MANAGE_HEADING) < out.indexOf('## Build'),
  );
  check('names the repository', out.includes('`FreeForCharity/FFC-EX-example.org`'));
  check('idempotent', ensureManageThisSiteSection(out, repo) === out);
  check(
    'appends when there is no ## heading',
    ensureManageThisSiteSection('# X\n', repo).endsWith(manageThisSiteSection(repo)),
  );
  check(
    'an empty README gets a title',
    ensureManageThisSiteSection('', repo).startsWith('# FFC-EX-example.org\n'),
  );
  console.log(failures ? `\n${failures} self-test failure(s)` : '\nall self-tests passed');
  process.exit(failures ? 1 : 0);
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  const arg = (n) => {
    const i = process.argv.indexOf(`--${n}`);
    return i > -1 ? process.argv[i + 1] : undefined;
  };
  if (process.argv.includes('--self-test')) selfTest();
  const readme = arg('readme');
  const repo = arg('repo');
  if (!readme || !repo) {
    console.error('Usage: --readme <README.md> --repo <FFC-EX-name> | --self-test');
    process.exit(2);
  }
  console.log(ensureManageThisSiteReadme(readme, repo) ? 'updated' : 'unchanged');
}
