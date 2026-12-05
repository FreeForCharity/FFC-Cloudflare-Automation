'use strict';

// Decision logic for workflow 756 (Fleet Test and Build Rollout).
//
// The goal (Clarke, 2026-12-05): require the "Test and Build" status check in the
// org-wide ruleset 16767884, which covers every FreeForCharity repo. A required
// check that a repo never produces blocks every merge in that repo, and a
// merge-queue repo whose check does not run on `merge_group` stalls every queued
// PR until it times out. So before the ruleset changes, every repo has to
// produce the check on BOTH `pull_request` and `merge_group`.
//
// This module only reads and rewrites text. It never talks to GitHub: the
// workflow clones each repo and calls the CLI (scripts/fleet-test-and-build.js),
// which calls these functions, and unit tests call them directly.
//
// Deliberately text-based rather than a YAML library: the hub has no node
// dependencies, and a surgical edit keeps every comment and the author's layout
// intact, which a parse-and-dump would not. The cost is that the parser only
// understands the shapes FFC workflows actually use. Anything outside those
// shapes classifies as `manual` with a reason, never as a guess.

const CHECK_NAME = 'Test and Build';

// Older copies of the single-page template named the same job (build plus unit
// tests) "Build + Unit"; the template later renamed it "Test and Build". For
// those repos the fix is the rename, which keeps their CI exactly as it is.
const LEGACY_JOB_NAMES = ['Build + Unit', 'Build, Test, and Verify'];

// Steps that publish something. A job carrying one must not start running on
// merge groups just because its workflow gained the trigger.
const DEPLOY_ACTION =
  /deploy-pages|github-pages-deploy-action|actions-gh-pages|cloudflare\/pages-action|cloudflare\/wrangler-action|wrangler (pages )?(deploy|publish)|(npm|pnpm|yarn) (run )?deploy|action-hosting-deploy|actions-netlify|gh-pages -d|git push|firebase deploy|netlify deploy|vercel|ftp-deploy|lftp|rsync /i;

const NEW_WORKFLOW_PATH = '.github/workflows/test-and-build.yml';

const MERGE_GROUP_COMMENT = [
  '  # Lets "Test and Build" be a required check: a merge queue waits for it on',
  '  # the merge group before landing a PR. Added by FFC-Cloudflare-Automation',
  '  # workflow 756 ahead of requiring the check in the org-wide ruleset.',
];

function unquote(value) {
  const v = String(value).trim();
  if (v.length >= 2 && ((v[0] === '"' && v.endsWith('"')) || (v[0] === "'" && v.endsWith("'")))) {
    return v.slice(1, -1);
  }
  return v;
}

// Strip a trailing `# comment` that is outside quotes.
function stripComment(text) {
  let quote = null;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quote) {
      if (c === quote) quote = null;
    } else if (c === '"' || c === "'") {
      quote = c;
    } else if (c === '#' && (i === 0 || /\s/.test(text[i - 1]))) {
      return text.slice(0, i).trimEnd();
    }
  }
  return text.trimEnd();
}

function indentOf(line) {
  const m = /^( *)/.exec(line);
  return m ? m[1].length : 0;
}

function isBlankOrComment(line) {
  const t = line.trim();
  return t === '' || t.startsWith('#');
}

function parseInlineList(value) {
  const v = stripComment(value).trim();
  if (v === '') return [];
  if (v.startsWith('[') && v.endsWith(']')) {
    return v
      .slice(1, -1)
      .split(',')
      .map((s) => unquote(s))
      .filter((s) => s !== '');
  }
  return [unquote(v)];
}

// Top-level key line: `key:` or `key: value` at column 0.
const TOP_KEY = /^("on"|'on'|[A-Za-z_][\w-]*):(.*)$/;

function topLevelBlocks(lines) {
  const blocks = [];
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (line.startsWith(' ') || line.startsWith('\t') || isBlankOrComment(line)) continue;
    const m = TOP_KEY.exec(line);
    if (!m) continue;
    blocks.push({ key: unquote(m[1]), rest: stripComment(m[2]).trim(), start: i });
  }
  for (let b = 0; b < blocks.length; b++) {
    blocks[b].end = b + 1 < blocks.length ? blocks[b + 1].start : lines.length;
  }
  return blocks;
}

// Children of a block: the keys at the first indentation level below `start`.
function childKeys(lines, start, end) {
  let level = null;
  const kids = [];
  for (let i = start + 1; i < end; i++) {
    const line = lines[i];
    if (isBlankOrComment(line)) continue;
    const ind = indentOf(line);
    if (level === null) level = ind;
    if (ind < level) break;
    if (ind !== level) continue;
    const m = /^ *("[^"]+"|'[^']+'|[A-Za-z_][\w.-]*|- .*):(.*)$/.exec(line);
    if (!m) {
      kids.push({ key: null, raw: line.trim(), start: i, indent: ind });
      continue;
    }
    kids.push({ key: unquote(m[1]), rest: stripComment(m[2]).trim(), start: i, indent: ind });
  }
  for (let k = 0; k < kids.length; k++) {
    kids[k].end = k + 1 < kids.length ? kids[k + 1].start : end;
  }
  // Trim each child's end back past trailing lines that are shallower (the
  // next sibling or parent), which can happen at the end of the block.
  return { level, kids };
}

// Values of a list-valued key inside a block (inline `[a, b]`, scalar, or `- a` items).
function listValue(lines, kid) {
  if (kid.rest) return parseInlineList(kid.rest);
  const out = [];
  for (let i = kid.start + 1; i < kid.end; i++) {
    const line = lines[i];
    if (isBlankOrComment(line)) continue;
    if (indentOf(line) <= kid.indent) break;
    const m = /^ *- *(.*)$/.exec(line);
    if (m) out.push(unquote(stripComment(m[1])));
  }
  return out;
}

function parseWorkflow(text) {
  const lines = String(text).split(/\r?\n/);
  const blocks = topLevelBlocks(lines);
  const wf = {
    name: null,
    onLine: -1,
    onInline: false,
    triggers: {},
    jobs: [],
    problems: [],
  };

  const nameBlock = blocks.find((b) => b.key === 'name');
  if (nameBlock) wf.name = unquote(nameBlock.rest);

  const onBlock = blocks.find((b) => b.key === 'on' || b.key === 'true');
  if (onBlock) {
    wf.onLine = onBlock.start;
    if (onBlock.rest) {
      wf.onInline = true;
      if (onBlock.rest.startsWith('{')) {
        wf.problems.push('declares its triggers as an inline mapping (on: {...})');
      } else {
        for (const t of parseInlineList(onBlock.rest)) wf.triggers[t] = { filters: {} };
      }
    } else {
      const { kids } = childKeys(lines, onBlock.start, onBlock.end);
      for (const kid of kids) {
        if (!kid.key) {
          // `- push` list form under `on:`
          const m = /^- *(.*)$/.exec(kid.raw || '');
          if (m) wf.triggers[unquote(stripComment(m[1]))] = { filters: {} };
          continue;
        }
        const trig = { filters: {} };
        if (!kid.rest) {
          const sub = childKeys(lines, kid.start, kid.end);
          for (const f of sub.kids) {
            if (f.key) trig.filters[f.key] = listValue(lines, f);
          }
        }
        wf.triggers[kid.key] = trig;
      }
    }
  }

  const jobsBlock = blocks.find((b) => b.key === 'jobs');
  if (jobsBlock) {
    const { kids } = childKeys(lines, jobsBlock.start, jobsBlock.end);
    for (const job of kids) {
      if (!job.key) continue;
      const sub = childKeys(lines, job.start, job.end);
      const nameKid = sub.kids.find((k) => k.key === 'name');
      const key = (k) => sub.kids.find((x) => x.key === k);
      const ifKid = key('if');
      let ifText = null;
      if (ifKid) {
        ifText = ifKid.rest;
        if (!ifText || /^[|>]/.test(ifText)) ifText = lines.slice(ifKid.start, ifKid.end).join(' ');
      }
      const body = lines.slice(job.start, job.end).join('\n');
      wf.jobs.push({
        id: job.key,
        name: nameKid ? unquote(nameKid.rest) : null,
        nameLine: nameKid ? nameKid.start : -1,
        hasStrategy: Boolean(key('strategy')),
        hasUses: Boolean(key('uses')),
        hasEnvironment: Boolean(key('environment')),
        ifText,
        deploys: DEPLOY_ACTION.test(body),
      });
    }
  }
  return wf;
}

function hasPathFilter(trigger) {
  return Boolean(trigger && (trigger.filters.paths || trigger.filters['paths-ignore']));
}

// Why the pull_request trigger would leave the check missing on some PRs.
function pullRequestProblem(w) {
  const t = w.parsed.triggers.pull_request;
  if (hasPathFilter(t))
    return `${w.file} filters pull_request by paths, so the check would be missing on some PRs`;
  if (t && t.filters.types && !['opened', 'synchronize'].every((x) => t.filters.types.includes(x)))
    return `${w.file} limits pull_request to types [${t.filters.types.join(', ')}], so the check can go missing after a push`;
  return null;
}

// Why this job would not report exactly "Test and Build" on every PR and merge group.
function producerProblem(w, job) {
  if (job.hasStrategy)
    return `${w.file} job ${job.id} uses a strategy/matrix, so its check is reported as "${job.name} (...)", not "${CHECK_NAME}"`;
  if (job.hasUses)
    return `${w.file} job ${job.id} calls a reusable workflow, so its check is reported as "${job.name} / ...", not "${CHECK_NAME}"`;
  if (job.ifText && !/^\s*(\$\{\{\s*)?(always\(\)|!cancelled\(\))\s*(\}\})?\s*$/.test(job.ifText))
    return `${w.file} job ${job.id} has an if: condition (${job.ifText.trim().slice(0, 80)}); a skipped required job counts as passing, so review by hand`;
  return null;
}

// A job whose condition positively names only events other than PR/merge group.
function positivelyPushOnly(ifText) {
  if (!ifText || /!=|\|\||!\s*contains|merge_group|pull_request/.test(ifText)) return false;
  return /github\.event_name\s*==\s*'(push|workflow_dispatch|schedule|release)'/.test(ifText);
}

// Sibling jobs in the producer workflow that would start running on merge groups.
function siblingProblem(w, producerJob) {
  for (const j of w.parsed.jobs) {
    if (j.id === producerJob.id) continue;
    const risky =
      j.hasEnvironment ||
      j.deploys ||
      (j.ifText && /event_name|github\.ref|github\.event\.ref|github\.head_ref/.test(j.ifText));
    if (risky && !positivelyPushOnly(j.ifText)) {
      return `${w.file} job ${j.id} deploys or branches on the event/ref, and adding merge_group could make it run on merge groups`;
    }
  }
  return null;
}

// Every workflow_run listener on `wfName` must filter on branches, or a merge
// group's successful run would fire it (a deploy from a queue branch).
function unsafeWorkflowRunListeners(workflows, producer) {
  // An unnamed workflow is known to workflow_run by its file path.
  const wfName = producer.parsed.name || producer.file;
  const bad = [];
  for (const w of workflows) {
    const t = w.parsed.triggers.workflow_run;
    if (!t) continue;
    const watched = t.filters.workflows || [];
    if (!watched.includes(wfName)) continue;
    // Only a positive branches list is safe: branches-ignore still matches
    // gh-readonly-queue/... merge-group branches.
    if (
      !t.filters.branches ||
      t.filters.branches.some((br) => /[*?[]/.test(br) || br.startsWith('gh-readonly-queue'))
    )
      bad.push(w.file);
  }
  return bad;
}

// Pick the repo's profile for a newly added workflow.
function detectProfile(files) {
  const has = (p) => files.includes(p);
  if (has('package.json')) {
    let pm = 'npm-install';
    if (has('pnpm-lock.yaml')) pm = 'pnpm';
    else if (has('package-lock.json')) pm = 'npm';
    else if (has('yarn.lock')) pm = 'yarn';
    return { kind: 'node', pm };
  }
  if (has('index.html')) return { kind: 'static' };
  if (has('pyproject.toml') || has('requirements.txt') || has('setup.py'))
    return { kind: 'python' };
  if (files.some((f) => f.endsWith('.py'))) return { kind: 'python' };
  return { kind: 'generic' };
}

// Default npm "test" script is a deliberate failure; treat it as absent.
function usableScript(scripts, name) {
  const s = scripts && typeof scripts[name] === 'string' ? scripts[name].trim() : '';
  if (!s) return false;
  if (name === 'test' && /no test specified/.test(s)) return false;
  return true;
}

/**
 * Classify one repository.
 *
 * @param {object} repo
 *   files: string[]               every tracked path (posix, repo-relative)
 *   workflows: {file, text}[]     contents of .github/workflows/*.yml|yaml
 *   packageJson: object|null      parsed package.json, if any
 *   requiredContexts: string[]    status checks already required by rulesets
 * @returns {{action: string, reason: string, edits?: object}}
 *   action is one of: ok, skip, add-merge-group, rename-legacy, add-workflow, manual
 */
function classify(repo) {
  const files = repo.files || [];
  if (files.length === 0) return { action: 'skip', reason: 'empty repository (no tracked files)' };

  const workflows = (repo.workflows || []).map((w) => ({ ...w, parsed: parseWorkflow(w.text) }));

  const producers = [];
  for (const w of workflows) {
    for (const j of w.parsed.jobs) if (j.name === CHECK_NAME) producers.push({ w, job: j });
  }
  const unreadable = workflows.find((w) => w.parsed.problems.length);
  if (unreadable) {
    return {
      action: 'manual',
      reason: `${unreadable.file} ${unreadable.parsed.problems[0]}; edit by hand`,
    };
  }
  const prProducers = producers.filter((p) => p.w.parsed.triggers.pull_request);

  if (prProducers.length > 0) {
    const ready = prProducers.find(
      (p) =>
        p.w.parsed.triggers.merge_group && !pullRequestProblem(p.w) && !producerProblem(p.w, p.job),
    );
    if (ready) {
      return {
        action: 'ok',
        reason: `${ready.w.file} runs "${CHECK_NAME}" on pull_request and merge_group`,
      };
    }
    if (prProducers.length > 1) {
      return {
        action: 'manual',
        reason: `"${CHECK_NAME}" is produced by more than one pull_request workflow (${prProducers
          .map((p) => p.w.file)
          .join(', ')})`,
      };
    }
    const p = prProducers[0];
    if (p.w.parsed.triggers.merge_group) {
      return { action: 'manual', reason: pullRequestProblem(p.w) || producerProblem(p.w, p.job) };
    }
    const why = mergeGroupBlocker(p.w, p.job, workflows);
    if (why) return { action: 'manual', reason: why };
    return {
      action: 'add-merge-group',
      reason: `${p.w.file} runs "${CHECK_NAME}" on pull_request but not merge_group`,
      edits: { file: p.w.file },
    };
  }

  // No pull_request producer. Look for the legacy job name to rename.
  const legacy = [];
  for (const w of workflows) {
    if (!w.parsed.triggers.pull_request) continue;
    for (const j of w.parsed.jobs)
      if (LEGACY_JOB_NAMES.includes(j.name)) legacy.push({ w, job: j });
  }
  if (legacy.length > 1) {
    return {
      action: 'manual',
      reason: `more than one legacy CI job could become "${CHECK_NAME}": ${legacy
        .map((l) => `${l.w.file}:${l.job.id}`)
        .join(', ')}`,
    };
  }
  if (legacy.length === 1) {
    const l = legacy[0];
    const required = (repo.requiredContexts || []).filter((c) => c === l.job.name);
    if (required.length) {
      return {
        action: 'manual',
        reason: `a ruleset already requires "${l.job.name}"; renaming it would block merges`,
      };
    }
    const needsMg = !l.w.parsed.triggers.merge_group;
    if (needsMg) {
      const why = mergeGroupBlocker(l.w, l.job, workflows);
      if (why) return { action: 'manual', reason: why };
    } else {
      const why = pullRequestProblem(l.w) || producerProblem(l.w, l.job);
      if (why) return { action: 'manual', reason: why };
    }
    return {
      action: 'rename-legacy',
      reason: `${l.w.file} job "${l.job.name}" becomes "${CHECK_NAME}"${needsMg ? ' and gains merge_group' : ''}`,
      edits: { file: l.w.file, jobId: l.job.id, from: l.job.name, addMergeGroup: needsMg },
    };
  }

  if (files.includes(NEW_WORKFLOW_PATH)) {
    return {
      action: 'manual',
      reason: `${NEW_WORKFLOW_PATH} already exists but does not produce the check on pull_request`,
    };
  }
  const profile = detectProfile(files);
  const note = producers.length
    ? ` (${producers.map((p) => p.w.file).join(', ')} names a "${CHECK_NAME}" job but never runs on pull_request)`
    : '';
  return {
    action: 'add-workflow',
    reason: `no workflow produces "${CHECK_NAME}" on pull_request; adding a ${profile.kind} job${note}`,
    edits: { file: NEW_WORKFLOW_PATH, profile },
  };
}

function mergeGroupBlocker(w, job, workflows) {
  if (w.parsed.onInline)
    return `${w.file} declares its triggers on one line (on: ...); edit by hand`;
  if (w.parsed.onLine < 0) return `${w.file} has no on: block the rollout can find`;
  const why = pullRequestProblem(w) || producerProblem(w, job) || siblingProblem(w, job);
  if (why) return why;
  const bad = unsafeWorkflowRunListeners(workflows, w);
  if (bad.length) {
    return `${bad.join(', ')} runs on workflow_run of "${w.parsed.name || w.file}" without a positive branches filter, so a merge-group run would trigger it`;
  }
  return null;
}

// Insert `merge_group:` as the first trigger under `on:`, keeping everything else.
function insertMergeGroup(text) {
  const nl = text.includes('\r\n') ? '\r\n' : '\n';
  const lines = text.split(/\r?\n/);
  const wf = parseWorkflow(text);
  if (wf.triggers.merge_group) return text;
  if (wf.onInline || wf.onLine < 0)
    throw new Error('cannot insert merge_group: no block-style on:');
  // Match the indentation of the existing triggers.
  let ind = 2;
  for (let i = wf.onLine + 1; i < lines.length; i++) {
    if (isBlankOrComment(lines[i])) continue;
    ind = indentOf(lines[i]) || 2;
    break;
  }
  const pad = ' '.repeat(ind);
  const block = MERGE_GROUP_COMMENT.map((c) => pad + c.trimStart()).concat([`${pad}merge_group:`]);
  lines.splice(wf.onLine + 1, 0, ...block);
  return lines.join(nl);
}

function renameJob(text, jobId, from) {
  const nl = text.includes('\r\n') ? '\r\n' : '\n';
  const lines = text.split(/\r?\n/);
  const wf = parseWorkflow(text);
  const job = wf.jobs.find((j) => j.id === jobId);
  if (!job || job.name !== from || job.nameLine < 0) {
    throw new Error(`job ${jobId} named "${from}" not found`);
  }
  const line = lines[job.nameLine];
  const m = /^( *name:\s*)(.*?)(\s+#.*)?$/.exec(line);
  if (!m) throw new Error(`unexpected name line: ${line}`);
  lines[job.nameLine] = `${m[1]}${CHECK_NAME}${m[3] || ''}`;
  return lines.join(nl);
}

function nodeSteps(profile, pkg, files) {
  const scripts = (pkg && pkg.scripts) || {};
  const steps = [];
  const nodeVersion = files.includes('.nvmrc')
    ? ["          node-version-file: '.nvmrc'"]
    : ["          node-version: '24'"];
  if (profile.pm === 'pnpm') {
    steps.push('      - name: Setup pnpm', '        uses: pnpm/action-setup@v6');
    if (!pkg || !pkg.packageManager) steps.push('        with:', '          version: 10');
  }
  steps.push(
    '      - name: Setup Node.js',
    '        uses: actions/setup-node@v7',
    '        with:',
    ...nodeVersion,
  );
  if (profile.pm === 'pnpm') steps.push("          cache: 'pnpm'");
  if (profile.pm === 'npm') steps.push("          cache: 'npm'");
  const install = {
    pnpm: 'pnpm install --frozen-lockfile',
    npm: 'npm ci',
    yarn: 'corepack enable && yarn install --frozen-lockfile',
    'npm-install': 'npm install --no-audit --no-fund',
  }[profile.pm];
  steps.push('      - name: Install dependencies', `        run: ${install}`);
  const runner = { pnpm: 'pnpm run', npm: 'npm run', yarn: 'yarn run', 'npm-install': 'npm run' }[
    profile.pm
  ];
  for (const s of ['lint', 'test', 'build']) {
    if (usableScript(scripts, s)) {
      steps.push(`      - name: Run ${s}`, `        run: ${runner} ${s}`);
      if (s === 'test') steps.push('        env:', '          CI: true');
    }
  }
  return steps;
}

const HYGIENE_SCRIPT = [
  '      - name: Repository hygiene',
  '        shell: bash',
  '        run: |',
  "          # The runner image's own python3 ships PyYAML; actions/setup-python puts",
  '          # one without it first on PATH, so prefer /usr/bin/python3.',
  '          PYBIN=/usr/bin/python3; [ -x "$PYBIN" ] || PYBIN=python3',
  '          "$PYBIN" - <<\'PY\'',
  '          import json, os, subprocess, sys',
  '          try:',
  '              import yaml',
  '          except ImportError:',
  '              yaml = None',
  "              print('::notice::PyYAML not available; skipping the YAML parse check')",
  "          files = [f for f in subprocess.check_output(['git', 'ls-files', '-z']).decode().split('\\0') if f]",
  "          jsonc = ('tsconfig', 'jsconfig', '.eslintrc', 'devcontainer', '.vscode/')",
  "          text = ('.html', '.htm', '.css', '.js', '.mjs', '.ts', '.tsx', '.jsx', '.json', '.yml', '.yaml', '.py', '.md')",
  '          errors = []',
  '          for f in files:',
  '              if not os.path.isfile(f):',
  '                  continue',
  '              size = os.path.getsize(f)',
  '              if size > 50 * 1024 * 1024:',
  "                  errors.append(f'{f}: {size} bytes is over the 50 MB GitHub warns about')",
  '              if size > 5 * 1024 * 1024:',
  '                  continue',
  "              if f.endswith('.json') and not any(j in f for j in jsonc):",
  '                  try:',
  "                      raw = open(f, 'rb').read()",
  "                      enc = 'utf-16' if raw[:2] in (b'\\xff\\xfe', b'\\xfe\\xff') else 'utf-8-sig'",
  '                      json.loads(raw.decode(enc))',
  '                  except Exception as e:',
  "                      errors.append(f'{f}: invalid JSON ({e})')",
  "              if yaml and f.startswith('.github/') and f.endswith(('.yml', '.yaml')):",
  '                  try:',
  "                      with open(f, encoding='utf-8-sig') as fh:",
  '                          list(yaml.safe_load_all(fh))',
  '                  except Exception as e:',
  "                      errors.append(f'{f}: invalid YAML ({e})')",
  '              if f.endswith(text):',
  "                  with open(f, encoding='utf-8', errors='replace') as fh:",
  '                      for n, line in enumerate(fh, 1):',
  "                          if line.startswith(('<<<<<<< ', '>>>>>>> ')):",
  "                              errors.append(f'{f}:{n}: merge conflict marker')",
  '                              break',
  '          for e in errors:',
  "              print(f'::error::{e}')",
  "          print(f'Checked {len(files)} tracked files; {len(errors)} problem(s).')",
  '          sys.exit(1 if errors else 0)',
  '          PY',
];

/**
 * Render .github/workflows/test-and-build.yml for a repo with no such check.
 */
function renderWorkflow({ profile, packageJson, files, defaultBranch }) {
  const branch = defaultBranch || 'main';
  const profileSteps = [];
  let what;
  // A node repo with no lint/test/build script gets no install step: nothing
  // would use the dependencies, and an unlocked install runs their scripts.
  const nodeHasScripts =
    profile.kind === 'node' &&
    ['lint', 'test', 'build'].some((s) => usableScript((packageJson || {}).scripts, s));
  if (nodeHasScripts) {
    what =
      'installs dependencies and runs the lint, test and build scripts that package.json defines';
    profileSteps.push(...nodeSteps(profile, packageJson, files));
  } else if (profile.kind === 'node') {
    what = null;
  } else if (profile.kind === 'static') {
    what = 'checks the static site still has its home page';
    profileSteps.push(
      '      - name: Home page present',
      '        run: |',
      '          if [ ! -s index.html ]; then',
      '            echo "::error::index.html is missing or empty; GitHub Pages would serve nothing."',
      '            exit 1',
      '          fi',
    );
  } else if (profile.kind === 'python') {
    what = 'byte-compiles every Python file';
  } else {
    what = null;
  }
  // Syntax checks for whatever source the repo carries, so a stub repo still
  // gets a real (if shallow) test. Skipped for static sites, whose JS is
  // usually captured third-party browser code, and for node repos that already
  // run their own lint/test/build.
  const src = (re) =>
    files.filter((f) => re.test(f) && !/(^|\/)(node_modules|vendor|\.venv|venv)\//.test(f));
  if (profile.kind !== 'static') {
    if (src(/\.py$/).length) {
      profileSteps.push(
        '      - name: Setup Python',
        '        uses: actions/setup-python@v7',
        '        with:',
        "          python-version: '3.12'",
        '      - name: Compile Python sources',
        "        run: python -m compileall -q -x '(^|/)(\\.venv|venv|node_modules)/' .",
      );
    }
    if (!nodeHasScripts && src(/\.(c|m)?js$/).length) {
      {
        profileSteps.push(
          '      - name: Setup Node.js',
          '        uses: actions/setup-node@v7',
          '        with:',
          "          node-version: '24'",
        );
      }
      profileSteps.push(
        '      - name: Check JavaScript syntax',
        '        shell: bash',
        '        run: |',
        "          git ls-files -z '*.js' '*.mjs' '*.cjs' ':!:**/node_modules/**' ':!:node_modules/**' \\",
        '            | xargs -0 -r -n1 node --check',
      );
    }
    if (src(/\.ps1$/).length) {
      profileSteps.push(
        '      - name: Parse PowerShell scripts',
        '        shell: pwsh',
        '        run: |',
        '          $bad = 0',
        "          foreach ($f in (git ls-files '*.ps1')) {",
        '            $errs = $null',
        '            [System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path $f), [ref]$null, [ref]$errs) | Out-Null',
        '            foreach ($e in $errs) { Write-Output "::error file=$f::$($e.Message)"; $bad++ }',
        '          }',
        '          if ($bad) { exit 1 }',
      );
    }
  }
  const lines = [
    `name: ${CHECK_NAME}`,
    '',
    '# Produces the "Test and Build" status check that the FreeForCharity org-wide',
    '# ruleset requires. This repo had no job by that name, so FFC-Cloudflare-',
    ...(what
      ? [`# Automation workflow 756 added one that ${what},`, '# then checks repository hygiene']
      : ['# Automation workflow 756 added one that checks syntax and repository hygiene']),
    '# (valid JSON, no merge conflict markers, no oversized files). Extend it',
    '# with real tests as the repo grows; keep the job',
    `# name "${CHECK_NAME}" so the required check keeps reporting.`,
    '',
    'on:',
    '  pull_request:',
    '  # A merge queue waits for the required check on the merge group.',
    '  merge_group:',
    '  push:',
    `    branches: [${branch}]`,
    '  workflow_dispatch:',
    '',
    'permissions:',
    '  contents: read',
    '',
    'concurrency:',
    '  group: ${{ github.workflow }}-${{ github.ref }}',
    "  cancel-in-progress: ${{ github.event_name == 'pull_request' }}",
    '',
    'jobs:',
    '  test-and-build:',
    `    name: ${CHECK_NAME}`,
    '    runs-on: ubuntu-latest',
    '    timeout-minutes: 20',
    '    steps:',
    '      - name: Checkout',
    '        uses: actions/checkout@v7',
    ...profileSteps,
    ...HYGIENE_SCRIPT,
    '',
  ];
  return lines.join('\n');
}

/**
 * Compute the file changes for a classification. Returns {path: newText}.
 */
function planEdits(result, repo) {
  const byFile = Object.fromEntries((repo.workflows || []).map((w) => [w.file, w.text]));
  const out = {};
  if (result.action === 'add-merge-group') {
    out[result.edits.file] = insertMergeGroup(byFile[result.edits.file]);
  } else if (result.action === 'rename-legacy') {
    let t = renameJob(byFile[result.edits.file], result.edits.jobId, result.edits.from);
    if (result.edits.addMergeGroup) t = insertMergeGroup(t);
    out[result.edits.file] = t;
  } else if (result.action === 'add-workflow') {
    out[NEW_WORKFLOW_PATH] = renderWorkflow({
      profile: result.edits.profile,
      packageJson: repo.packageJson,
      files: repo.files,
      defaultBranch: repo.defaultBranch,
    });
  }
  // Every edited workflow must still produce the check on PR + merge group.
  for (const [file, text] of Object.entries(out)) {
    const wf = parseWorkflow(text);
    const ok =
      wf.triggers.pull_request &&
      wf.triggers.merge_group &&
      wf.jobs.some((j) => j.name === CHECK_NAME);
    if (!ok)
      throw new Error(
        `${file}: edited workflow does not produce "${CHECK_NAME}" on pull_request + merge_group`,
      );
  }
  return out;
}

module.exports = {
  CHECK_NAME,
  LEGACY_JOB_NAMES,
  NEW_WORKFLOW_PATH,
  parseWorkflow,
  classify,
  detectProfile,
  insertMergeGroup,
  renameJob,
  renderWorkflow,
  planEdits,
  usableScript,
};
