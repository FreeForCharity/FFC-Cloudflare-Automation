#!/usr/bin/env node
'use strict';

// CLI for workflow 756 (Fleet Test and Build Rollout). Decision logic lives in
// scripts/fleet-test-and-build-lib.js; this file only reads a cloned repo from
// disk and writes results.
//
//   classify <repo-dir> [required-contexts.json] [default-branch]
//       Print the classification as JSON on stdout. Reads only.
//   apply <repo-dir> [required-contexts.json] [default-branch]
//       Write the planned edits into <repo-dir> and print
//       {"action", "reason", "files": [...]} on stdout. Exit 0 on success,
//       2 when the repo needs no change or needs a person (nothing written),
//       1 on error.
//
// Uses `git ls-files` for the file list, so untracked files and node_modules
// never influence the decision.

const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');
const lib = require('./fleet-test-and-build-lib.js');

function readRepo(dir, requiredFile, defaultBranch) {
  const out = execFileSync('git', ['-C', dir, 'ls-files', '-z'], {
    encoding: 'utf8',
    maxBuffer: 64 * 1024 * 1024,
  });
  const files = out.split('\0').filter(Boolean);
  const workflows = files
    .filter((f) => /^\.github\/workflows\/[^/]+\.ya?ml$/.test(f))
    .map((f) => ({ file: f, text: fs.readFileSync(path.join(dir, f), 'utf8') }));
  let packageJson = null;
  if (files.includes('package.json')) {
    try {
      packageJson = JSON.parse(fs.readFileSync(path.join(dir, 'package.json'), 'utf8'));
    } catch (e) {
      packageJson = null;
    }
  }
  let requiredContexts = [];
  if (requiredFile && fs.existsSync(requiredFile)) {
    requiredContexts = JSON.parse(fs.readFileSync(requiredFile, 'utf8'));
  }
  return {
    files,
    workflows,
    packageJson,
    requiredContexts,
    defaultBranch: defaultBranch || 'main',
  };
}

function main(argv) {
  const [cmd, dir, requiredFile, defaultBranch] = argv;
  if (!['classify', 'apply'].includes(cmd) || !dir) {
    process.stderr.write(
      'usage: fleet-test-and-build.js classify|apply <repo-dir> [required.json] [branch]\n',
    );
    return 1;
  }
  const repo = readRepo(dir, requiredFile, defaultBranch);
  const result = lib.classify(repo);
  if (cmd === 'classify') {
    process.stdout.write(JSON.stringify(result) + '\n');
    return 0;
  }
  if (!['add-merge-group', 'rename-legacy', 'add-workflow'].includes(result.action)) {
    process.stdout.write(JSON.stringify({ ...result, files: [] }) + '\n');
    return 2;
  }
  const edits = lib.planEdits(result, repo);
  for (const [file, text] of Object.entries(edits)) {
    const dest = path.join(dir, file);
    fs.mkdirSync(path.dirname(dest), { recursive: true });
    fs.writeFileSync(dest, text);
  }
  process.stdout.write(JSON.stringify({ ...result, files: Object.keys(edits) }) + '\n');
  return 0;
}

if (require.main === module) {
  try {
    process.exitCode = main(process.argv.slice(2));
  } catch (e) {
    process.stderr.write(`error: ${e.message}\n`);
    process.exitCode = 1;
  }
}

module.exports = { readRepo, main };
