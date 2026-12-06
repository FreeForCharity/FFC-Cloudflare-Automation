'use strict';

// Scan + report logic for workflow 757 (Fleet Font Source Audit). The workflow
// clones each fleet repo's src/ and runs `node scripts/fleet-font-source-lib.js
// scan <dir> <repo>`, then its github-script step `require`s this module to
// classify the results and render the rolling issue. Testing these functions
// (tests/workflow-logic/test_757_fleet_font_source_audit.py) tests the logic
// that ships.
//
// Why it exists: `next/font/google` downloads every font from
// fonts.googleapis.com during `next build`, so a slow or failed Google response
// fails CI, Lighthouse and the Pages deploy. The templates moved to
// next/font/local on 2026-09-27 (Single Page #479, Footer-Only #164/#165), but
// the fleet rollout stalled and on 2026-12-06 62 site repos still imported the
// Google loader (#1405). Nothing noticed, because the ffcadmin fleet audit reads
// live HTML, where a build-time fetch leaves no trace. This audit reads the
// SOURCE, so a repo that regresses (or a new repo cloned from an old copy) shows
// up within a week.

const fs = require('fs');
const path = require('path');

const MARKER = '<!-- fleet-font-source-audit -->';
const ISSUE_TITLE = 'Fleet sites still load fonts from Google';
const ISSUE_LABELS = ['agentic-os', 'priority: medium'];
const SOURCE_EXT = /\.(?:tsx?|jsx?|mjs|cjs|css|scss)$/;
const SKIP_DIRS = new Set(['node_modules', '.next', 'out', '.git']);

// An import, re-export, dynamic import or require of next/font/google (or a
// subpath) counts. Naming it in a comment does not: the self-hosted fonts.ts
// explains in a comment why the loader is banned. Same rule as the templates'
// check:drift and the per-site __tests__/lib/fonts.test.ts.
const NEXT_FONT_GOOGLE =
  /\b(?:from|import|require)\s*\(?\s*(?:\/\*[^*]*\*+(?:[^/*][^*]*\*+)*\/\s*)*(['"])next\/font\/google(?:\/[^'"]*)?\1/g;
// A runtime Google Fonts stylesheet (`fonts.googleapis.com/css…`) or font file
// (`fonts.gstatic.com/s/…`) URL, e.g. a <link rel="stylesheet"> or CSS
// @import. Bare origins are NOT flagged: Content-Security-Policy allow-lists and
// preconnect hints name `https://fonts.googleapis.com` without loading anything
// (measured 2026-12-06: five fleet sites carry it only in their CSP meta tag).
const GOOGLE_FONTS_URL = /fonts\.googleapis\.com\/css|fonts\.gstatic\.com\/s\//g;

/**
 * Comment spans in JS/TS/CSS source, found in one pass that tracks strings and
 * url(...), so a `//` or `/*` inside a string or URL is not a comment. '...'
 * and "..." strings end at a line break, as in JS.
 */
function commentSpans(body) {
  const spans = [];
  let i = 0;
  while (i < body.length) {
    const ch = body[i];
    if (ch === '"' || ch === "'" || ch === '`') {
      i++;
      while (i < body.length && body[i] !== ch && (ch === '`' || body[i] !== '\n')) {
        i += body[i] === '\\' ? 2 : 1;
      }
      i++;
    } else if (/^url\(/i.test(body.slice(i, i + 4))) {
      const end = body.indexOf(')', i);
      i = end === -1 ? body.length : end + 1;
    } else if (ch === '/' && (body[i + 1] === '*' || body[i + 1] === '/')) {
      const end = body[i + 1] === '*' ? body.indexOf('*/', i + 2) : body.indexOf('\n', i);
      const stop = end === -1 ? body.length : body[i + 1] === '*' ? end + 2 : end;
      spans.push([i, stop]);
      i = stop;
    } else i++;
  }
  return spans;
}

/** Findings in one file's text: [{kind, line}] for every non-comment match. */
function findInSource(code) {
  const spans = commentSpans(code);
  const inComment = (at) => spans.some(([a, b]) => at >= a && at < b);
  const lineOf = (at) => code.slice(0, at).split('\n').length;
  const out = [];
  for (const [kind, re] of [
    ['next/font/google', NEXT_FONT_GOOGLE],
    ['google-fonts-url', GOOGLE_FONTS_URL],
  ]) {
    for (const m of code.matchAll(re)) {
      if (!inComment(m.index)) out.push({ kind, line: lineOf(m.index) });
    }
  }
  return out;
}

/**
 * Scan a checkout's src/ tree. Returns {repo, findings:[{file, kind, line}]}
 * or {repo, findings:[], noSrc:true} when there is no src/ directory (a
 * non-site repo, which is clean by definition, reported separately).
 */
function scanTree(root, repo) {
  if (!fs.existsSync(root)) throw new Error(`checkout not found: ${root}`);
  const src = path.join(root, 'src');
  if (!fs.existsSync(src) || !fs.statSync(src).isDirectory()) {
    return { repo, findings: [], noSrc: true };
  }
  const findings = [];
  const walk = (dir) => {
    for (const name of fs.readdirSync(dir).sort()) {
      if (SKIP_DIRS.has(name)) continue;
      const full = path.join(dir, name);
      const st = fs.lstatSync(full);
      if (st.isDirectory()) walk(full);
      else if (st.isFile() && SOURCE_EXT.test(name)) {
        const rel = path.relative(root, full).split(path.sep).join('/');
        for (const f of findInSource(fs.readFileSync(full, 'utf8')))
          findings.push({ file: rel, ...f });
      }
    }
  };
  walk(src);
  return { repo, findings };
}

/**
 * Classify scan entries.
 *   offending:  one or more findings  → the build still fetches from Google.
 *   clean:      scanned, no findings.
 *   noSrc:      no src/ directory (not a site); clean, listed for the record.
 *   unreadable: the clone or scan failed. NOT clean: an audit that could not
 *               look must never report the repo as fine.
 */
function analyze(entries) {
  const offending = [];
  const clean = [];
  const noSrc = [];
  const unreadable = [];
  for (const e of entries || []) {
    if (!e || !e.repo) continue;
    if (e.error) unreadable.push({ repo: e.repo, error: String(e.error).slice(0, 200) });
    else if (e.noSrc) noSrc.push(e.repo);
    else if (Array.isArray(e.findings) && e.findings.length)
      offending.push({ repo: e.repo, findings: e.findings });
    else if (Array.isArray(e.findings)) clean.push(e.repo);
    else unreadable.push({ repo: e.repo, error: 'scan returned no findings array' });
  }
  const byRepo = (a, b) => (a.repo || a).localeCompare(b.repo || b);
  offending.sort(byRepo);
  clean.sort();
  noSrc.sort();
  unreadable.sort(byRepo);
  return {
    offending,
    clean,
    noSrc,
    unreadable,
    // The rolling issue stays open while anything is offending OR unreadable:
    // closing on an unreadable sweep would report a fleet we never saw as fine.
    hasFindings: offending.length > 0,
    complete: unreadable.length === 0,
  };
}

function renderBody(analysis, runUrl, nowIso) {
  const lines = [
    MARKER,
    `**${analysis.offending.length}** fleet repo(s) still load fonts from Google in their source. ` +
      '`next/font/google` downloads the files from fonts.googleapis.com during `next build`, so a slow or ' +
      'failed Google response fails CI, Lighthouse and the Pages deploy.',
    '',
    '**Fix:** switch the repo to `next/font/local` with committed woff2 files. Standard 8-family sites can copy ' +
      '`src/lib/fonts.ts`, `src/fonts/` and `__tests__/lib/fonts.test.ts` from FFC-EX-apollonianfp.org; ' +
      "template-style 3-family sites can copy the Single Page template's `src/lib/fonts.ts`, `src/app/fonts/` " +
      'and test. Background and the fleet table: #1405.',
    '',
    '| Repo | Findings |',
    '| --- | --- |',
  ];
  for (const o of analysis.offending) {
    const shown = o.findings
      .slice(0, 4)
      .map((f) => `\`${f.file}:${f.line}\` (${f.kind})`)
      .join('<br>');
    const more = o.findings.length > 4 ? `<br>…and ${o.findings.length - 4} more` : '';
    lines.push(`| ${o.repo} | ${shown}${more} |`);
  }
  if (analysis.unreadable.length) {
    lines.push(
      '',
      `**Could not scan ${analysis.unreadable.length} repo(s)** (not counted as clean):`,
      '',
    );
    for (const u of analysis.unreadable)
      lines.push(`- ${u.repo}: ${u.error.replace(/\|/g, '\\|')}`);
  }
  lines.push(
    '',
    `Clean: ${analysis.clean.length}. No src/ (not a site): ${analysis.noSrc.length}.`,
    '',
    `_Updated ${nowIso} by [757. Repo - Fleet Font Source Audit](${runUrl}). This issue closes itself when no repo ` +
      'is offending and every repo could be scanned._',
  );
  return lines.join('\n');
}

function findRollingIssue(items) {
  return (
    (items || []).find(
      (i) => i && !i.pull_request && typeof i.body === 'string' && i.body.includes(MARKER),
    ) || null
  );
}

module.exports = {
  MARKER,
  ISSUE_TITLE,
  ISSUE_LABELS,
  commentSpans,
  findInSource,
  scanTree,
  analyze,
  renderBody,
  findRollingIssue,
};

// CLI used by the workflow: `node fleet-font-source-lib.js scan <dir> <repo>`
// prints one JSON entry. Any exception prints an error entry and exits 0, so a
// single unreadable repo is reported as unreadable instead of killing the sweep.
if (require.main === module) {
  const [cmd, dir, repo] = process.argv.slice(2);
  if (cmd !== 'scan' || !dir || !repo) {
    process.stderr.write('usage: fleet-font-source-lib.js scan <dir> <repo>\n');
    process.exit(2);
  }
  let entry;
  try {
    entry = scanTree(dir, repo);
  } catch (e) {
    entry = { repo, error: `scan failed: ${e.message}` };
  }
  process.stdout.write(JSON.stringify(entry) + '\n');
}
