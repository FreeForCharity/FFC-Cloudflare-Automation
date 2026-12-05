"""Unit tests for workflow 756 (Fleet Test and Build Rollout).

756 edits CI workflows in up to ~140 FreeForCharity repos ahead of requiring the
"Test and Build" check in the org-wide ruleset. The tests are weighted toward
the ways that change can strand a repo quietly:

  * an edited workflow that no longer produces "Test and Build" on BOTH
    pull_request and merge_group (the required check would never report);
  * a merge_group run that fires a deploy (an unfiltered workflow_run listener);
  * renaming a job a ruleset already requires under its old name;
  * a generated workflow that is not valid YAML, or fails on a clean repo.

Assertions run against the shipped modules (scripts/fleet-test-and-build-lib.js
through scripts/fleet-test-and-build.js), including the CLI against real temp
git repos, because the workflow calls the CLI.
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_extract import load_workflow
from wf_report import harden_report_streams

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
LIB = REPO_ROOT / "scripts" / "fleet-test-and-build-lib.js"
CLI = REPO_ROOT / "scripts" / "fleet-test-and-build.js"
WF_FILE = "756-fleet-test-and-build-rollout.yml"

CURRENT_TEMPLATE_CI = """name: CI - Build and Test

on:
  # comment kept
  pull_request:

  push:
    branches: ['main']

  workflow_dispatch:

jobs:
  test-and-build:
    name: Test and Build
    runs-on: ubuntu-latest
    steps:
      - run: echo hi
"""

DEPLOY_FILTERED = """name: Deploy to GitHub Pages
on:
  workflow_run:
    workflows: ['CI - Build and Test']
    types:
      - completed
    branches: ['main']
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - run: echo deploy
"""

LEGACY_CI = """name: CI - Build and Test

on:
  # Runs on all pull requests
  pull_request:
    branches: ['main']
  push:
    branches: ['main']

jobs:
  build-and-unit:
    name: Build + Unit # build plus unit tests
    runs-on: ubuntu-latest
    steps:
      - run: echo build
  e2e:
    name: E2E
    needs: build-and-unit
    runs-on: ubuntu-latest
    steps:
      - run: echo e2e
"""


def node(js: str) -> str:
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    return r.stdout


def classify(repo: dict) -> dict:
    js = f"const lib=require({json.dumps(str(LIB))});process.stdout.write(JSON.stringify(lib.classify({json.dumps(repo)})))"
    return json.loads(node(js))


def plan_edits(repo: dict) -> dict:
    js = (
        f"const lib=require({json.dumps(str(LIB))});const r={json.dumps(repo)};"
        "process.stdout.write(JSON.stringify(lib.planEdits(lib.classify(r), r)))"
    )
    return json.loads(node(js))


def produces_on_pr_and_queue(text: str) -> bool:
    y = yaml.safe_load(text)
    on = y.get(True, y.get("on"))
    names = [j.get("name") for j in y["jobs"].values()]
    return "pull_request" in on and "merge_group" in on and "Test and Build" in names


def repo(workflows: dict, files=None, **extra) -> dict:
    files = list(files or ["README.md"]) + list(workflows)
    return {
        "files": files,
        "workflows": [{"file": f, "text": t} for f, t in workflows.items()],
        **extra,
    }


# ---------------------------------------------------------------- classify


def test_ready_repo_is_ok():
    ci = CURRENT_TEMPLATE_CI.replace("  pull_request:\n", "  pull_request:\n  merge_group:\n")
    assert classify(repo({".github/workflows/ci.yml": ci}))["action"] == "ok"


def test_current_template_gains_merge_group_and_keeps_its_comments():
    r = repo({".github/workflows/ci.yml": CURRENT_TEMPLATE_CI, ".github/workflows/deploy.yml": DEPLOY_FILTERED})
    assert classify(r)["action"] == "add-merge-group"
    out = plan_edits(r)[".github/workflows/ci.yml"]
    assert produces_on_pr_and_queue(out)
    assert "# comment kept" in out
    # Only additions: every original line survives in order.
    orig = CURRENT_TEMPLATE_CI.split("\n")
    it = iter(out.split("\n"))
    assert all(any(line == o for line in it) for o in orig)


def test_unfiltered_workflow_run_listener_blocks_merge_group():
    """A merge group's successful CI run would otherwise trigger a deploy."""
    unfiltered = DEPLOY_FILTERED.replace("    branches: ['main']\n", "")
    r = repo({".github/workflows/ci.yml": CURRENT_TEMPLATE_CI, ".github/workflows/deploy.yml": unfiltered})
    res = classify(r)
    assert res["action"] == "manual", res
    assert "deploy.yml" in res["reason"] and "branches" in res["reason"]


def test_paths_filter_blocks():
    ci = CURRENT_TEMPLATE_CI.replace("  pull_request:\n", "  pull_request:\n    paths:\n      - 'src/**'\n")
    res = classify(repo({".github/workflows/ci.yml": ci}))
    assert res["action"] == "manual" and "paths" in res["reason"], res


def test_inline_on_blocks():
    ci = CURRENT_TEMPLATE_CI.replace(
        "on:\n  # comment kept\n  pull_request:\n\n  push:\n    branches: ['main']\n\n  workflow_dispatch:\n",
        "on: [pull_request, push]\n",
    )
    res = classify(repo({".github/workflows/ci.yml": ci}))
    assert res["action"] == "manual" and "one line" in res["reason"], res


def test_inline_mapping_on_is_manual_not_a_second_producer():
    ci = CURRENT_TEMPLATE_CI.replace(
        "on:\n  # comment kept\n  pull_request:\n\n  push:\n    branches: ['main']\n\n  workflow_dispatch:\n",
        "on: { pull_request: {}, push: {} }\n",
    )
    res = classify(repo({".github/workflows/ci.yml": ci}))
    assert res["action"] == "manual" and "inline mapping" in res["reason"], res


def with_job_line(line: str) -> str:
    return CURRENT_TEMPLATE_CI.replace("    runs-on: ubuntu-latest\n", f"    runs-on: ubuntu-latest\n{line}", 1)


def test_matrix_or_reusable_producer_is_never_ok():
    """A matrix job reports "Test and Build (20)", never the exact required context."""
    for extra in ["    strategy:\n      matrix:\n        node: [20]\n"]:
        ci = with_job_line(extra).replace("  pull_request:\n", "  pull_request:\n  merge_group:\n")
        res = classify(repo({".github/workflows/ci.yml": ci}))
        assert res["action"] == "manual" and "matrix" in res["reason"], res
    reusable = CURRENT_TEMPLATE_CI.replace(
        "    runs-on: ubuntu-latest\n    steps:\n      - run: echo hi\n", "    uses: ./.github/workflows/build.yml\n"
    )
    res = classify(repo({".github/workflows/ci.yml": reusable}))
    assert res["action"] == "manual" and "reusable" in res["reason"], res


def test_producer_job_condition_is_manual():
    ci = with_job_line("    if: github.event_name == 'pull_request'\n")
    res = classify(repo({".github/workflows/ci.yml": ci}))
    assert res["action"] == "manual" and "if:" in res["reason"], res


def test_pull_request_types_filter_is_manual():
    ci = CURRENT_TEMPLATE_CI.replace("  pull_request:\n", "  pull_request:\n    types: [opened]\n")
    res = classify(repo({".github/workflows/ci.yml": ci}))
    assert res["action"] == "manual" and "types" in res["reason"], res


def test_default_types_and_always_condition_are_not_manual():
    ci = CURRENT_TEMPLATE_CI.replace("  pull_request:\n", "  pull_request:\n    types: [opened, synchronize, reopened]\n")
    assert classify(repo({".github/workflows/ci.yml": ci}))["action"] == "add-merge-group"
    ci = with_job_line("    if: ${{ always() }}\n").replace("  pull_request:\n", "  pull_request:\n  merge_group:\n")
    assert classify(repo({".github/workflows/ci.yml": ci}))["action"] == "ok"


def test_this_repo_is_ok():
    """The hub's own 722 job (if: always()) must classify ok, or the fleet never reaches all-ok."""
    r = subprocess.run(["node", str(CLI), "classify", str(REPO_ROOT)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["action"] == "ok", r.stdout


def test_wildcard_branches_and_run_step_deploys_are_caught():
    listener = DEPLOY_FILTERED.replace("    branches: ['main']\n", "    branches: ['**']\n")
    r = repo({".github/workflows/ci.yml": CURRENT_TEMPLATE_CI, ".github/workflows/deploy.yml": listener})
    assert classify(r)["action"] == "manual"
    sib = CURRENT_TEMPLATE_CI + "\n  publish:\n    runs-on: ubuntu-latest\n    steps:\n      - run: npx wrangler pages deploy out\n"
    assert classify(repo({".github/workflows/ci.yml": sib}))["action"] == "manual"
    for cmd in ["npm run deploy", "pnpm deploy", "npx wrangler publish"]:
        sib2 = sib.replace("npx wrangler pages deploy out", cmd)
        assert classify(repo({".github/workflows/ci.yml": sib2}))["action"] == "manual", cmd
    orjoined = CURRENT_TEMPLATE_CI + SIBLING.format(cond="github.event_name == 'push' || startsWith(github.ref, 'refs/heads/')")
    assert classify(repo({".github/workflows/ci.yml": orjoined}))["action"] == "manual"


def test_branches_ignore_is_not_a_safe_workflow_run_filter():
    listener = DEPLOY_FILTERED.replace("    branches: ['main']\n", "    branches-ignore: ['dependabot/**']\n")
    r = repo({".github/workflows/ci.yml": CURRENT_TEMPLATE_CI, ".github/workflows/deploy.yml": listener})
    assert classify(r)["action"] == "manual"


SIBLING = """
  deploy:
    runs-on: ubuntu-latest
    if: {cond}
    environment: github-pages
    steps:
      - uses: actions/deploy-pages@v4
"""


def test_sibling_deploy_job_blocks_merge_group_unless_positively_push_only():
    risky = CURRENT_TEMPLATE_CI + SIBLING.format(cond="github.event_name != 'pull_request'")
    res = classify(repo({".github/workflows/ci.yml": risky}))
    assert res["action"] == "manual" and "deploy" in res["reason"], res
    safe = CURRENT_TEMPLATE_CI + SIBLING.format(cond="github.event_name == 'push'")
    assert classify(repo({".github/workflows/ci.yml": safe}))["action"] == "add-merge-group"


def test_legacy_job_is_renamed_with_comment_and_other_jobs_untouched():
    r = repo({".github/workflows/ci.yml": LEGACY_CI})
    res = classify(r)
    assert res["action"] == "rename-legacy", res
    out = plan_edits(r)[".github/workflows/ci.yml"]
    assert produces_on_pr_and_queue(out)
    assert "    name: Test and Build # build plus unit tests" in out
    assert "Build + Unit" not in out
    assert "needs: build-and-unit" in out  # job id unchanged, so dependants still resolve


def test_rename_refused_when_a_ruleset_requires_the_old_name():
    res = classify(repo({".github/workflows/ci.yml": LEGACY_CI}, requiredContexts=["Build + Unit"]))
    assert res["action"] == "manual" and "requires" in res["reason"], res


def test_check_only_on_push_gets_a_new_workflow():
    """The mitchellnchistory shape: the job exists but never runs on pull_request."""
    deploy_only = CURRENT_TEMPLATE_CI.replace("  pull_request:\n", "")
    r = repo({".github/workflows/deploy.yml": deploy_only}, files=["index.html"])
    res = classify(r)
    assert res["action"] == "add-workflow", res
    assert "never runs on pull_request" in res["reason"]


def test_empty_repo_skips():
    assert classify({"files": [], "workflows": []})["action"] == "skip"


def test_profiles():
    js = f"const lib=require({json.dumps(str(LIB))});"
    cases = {
        "node-pnpm": (["package.json", "pnpm-lock.yaml"], {"kind": "node", "pm": "pnpm"}),
        "node-npm": (["package.json", "package-lock.json"], {"kind": "node", "pm": "npm"}),
        "static": (["index.html", "about.html"], {"kind": "static"}),
        "python": (["tool.py", "requirements.txt"], {"kind": "python"}),
        "generic": (["README.md", "CONTRIBUTING.md"], {"kind": "generic"}),
    }
    for name, (files, want) in cases.items():
        got = json.loads(node(js + f"process.stdout.write(JSON.stringify(lib.detectProfile({json.dumps(files)})))"))
        assert got == want, (name, got)


def test_npm_default_test_script_is_not_run():
    js = f"const lib=require({json.dumps(str(LIB))});"
    out = node(js + "process.stdout.write(String(lib.usableScript({test:'echo \"Error: no test specified\" && exit 1'}, 'test')))")
    assert out == "false"


# ---------------------------------------------------------------- generated workflow


def generated(files, package_json=None) -> str:
    r = {"files": files, "workflows": [], "packageJson": package_json, "defaultBranch": "main"}
    return plan_edits(r)[".github/workflows/test-and-build.yml"]


def test_generated_workflows_are_valid_and_produce_the_check():
    for files, pkg in [
        (["index.html"], None),
        (["README.md"], None),
        (["a.py", "b.js", "c.ps1"], None),
        (["package.json", "pnpm-lock.yaml"], {"scripts": {"lint": "x", "test": "y", "build": "z"}}),
        (["package.json"], {"scripts": {}}),
    ]:
        text = generated(files, pkg)
        assert produces_on_pr_and_queue(text), files
        y = yaml.safe_load(text)
        assert y["permissions"] == {"contents": "read"}
        assert y["jobs"]["test-and-build"]["timeout-minutes"] > 0


def test_node_profile_runs_defined_scripts_only():
    text = generated(["package.json", "pnpm-lock.yaml"], {"scripts": {"test": "vitest", "build": "next build"}})
    assert "pnpm install --frozen-lockfile" in text
    assert "pnpm run test" in text and "pnpm run build" in text
    assert "pnpm run lint" not in text
    assert "version: 10" in text  # no packageManager field, so pnpm/action-setup needs one


def test_node_repo_without_scripts_installs_nothing_and_says_so():
    # google_antigravity_agents: package.json with no lint/test/build and no lockfile.
    text = generated(["package.json", "index.js"], {"scripts": {"start": "node index.js"}})
    assert "Install dependencies" not in text and "npm install" not in text
    assert "lint, test and build scripts" not in text
    assert "node --check" in text and "actions/setup-node" in text


def test_header_does_not_repeat_itself_and_hygiene_uses_system_python():
    text = generated(["README.md"])
    assert text.count("repository hygiene") == 1, text
    assert "PYBIN=/usr/bin/python3" in text
    assert "PyYAML not available" in text


def test_static_profile_skips_js_syntax_checks():
    text = generated(["index.html", "wp-includes/jquery.js"])
    assert "index.html is missing" in text
    assert "node --check" not in text


def test_generated_steps_pass_on_a_clean_repo_and_fail_on_a_conflict_marker():
    """Run the generated bash steps for real (no network needed)."""
    with tempfile.TemporaryDirectory() as d:
        root = pathlib.Path(d)
        (root / "index.html").write_text("<html></html>\n", encoding="utf-8")
        (root / "data.json").write_text('{"ok": true}\n', encoding="utf-8")
        (root / "utf16.json").write_bytes('{"ok": 1}'.encode("utf-16"))
        subprocess.run(["git", "init", "-q", d], check=True)
        subprocess.run(["git", "-C", d, "add", "-A"], check=True)
        steps = yaml.safe_load(generated(["index.html", "data.json", "utf16.json"]))["jobs"]["test-and-build"]["steps"]
        runs = [s["run"] for s in steps if "run" in s and s.get("shell", "bash") == "bash"]
        assert len(runs) == 2, runs  # home page + hygiene
        for body in runs:
            r = subprocess.run(["bash", "-e", "-c", body], cwd=d, capture_output=True, text=True, encoding="utf-8")
            assert r.returncode == 0, r.stdout + r.stderr
        (root / "page.html").write_text("<<<<<<< HEAD\nx\n=======\ny\n>>>>>>> b\n", encoding="utf-8")
        (root / "bad.json").write_text("{nope", encoding="utf-8")
        subprocess.run(["git", "-C", d, "add", "-A"], check=True)
        r = subprocess.run(["bash", "-e", "-c", runs[-1]], cwd=d, capture_output=True, text=True, encoding="utf-8")
        assert r.returncode == 1, r.stdout
        assert "page.html:1: merge conflict marker" in r.stdout
        assert "bad.json: invalid JSON" in r.stdout


# ---------------------------------------------------------------- CLI end to end


def git_repo(d: str, files: dict) -> None:
    for name, text in files.items():
        p = pathlib.Path(d) / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q", d], check=True)
    subprocess.run(["git", "-C", d, "add", "-A"], check=True)


def test_cli_apply_writes_and_reports_files():
    with tempfile.TemporaryDirectory() as d:
        git_repo(d, {".github/workflows/ci.yml": LEGACY_CI, "README.md": "x\n"})
        r = subprocess.run(["node", str(CLI), "apply", d], capture_output=True, text=True, encoding="utf-8")
        assert r.returncode == 0, r.stderr
        out = json.loads(r.stdout)
        assert out["action"] == "rename-legacy" and out["files"] == [".github/workflows/ci.yml"]
        assert produces_on_pr_and_queue((pathlib.Path(d) / ".github/workflows/ci.yml").read_text(encoding="utf-8"))


def test_cli_apply_exits_2_and_writes_nothing_when_no_change_is_safe():
    with tempfile.TemporaryDirectory() as d:
        git_repo(d, {".github/workflows/ci.yml": LEGACY_CI})
        req = pathlib.Path(d) / "required.json"
        req.write_text('["Build + Unit"]', encoding="utf-8")
        r = subprocess.run(["node", str(CLI), "apply", d, str(req)], capture_output=True, text=True, encoding="utf-8")
        assert r.returncode == 2, (r.returncode, r.stderr)
        assert json.loads(r.stdout)["action"] == "manual"
        assert (pathlib.Path(d) / ".github/workflows/ci.yml").read_text(encoding="utf-8") == LEGACY_CI


def test_cli_ignores_untracked_files():
    with tempfile.TemporaryDirectory() as d:
        git_repo(d, {"README.md": "x\n"})
        (pathlib.Path(d) / "package.json").write_text("{}", encoding="utf-8")  # untracked
        r = subprocess.run(["node", str(CLI), "classify", d], capture_output=True, text=True, encoding="utf-8")
        assert "generic" in r.stdout, r.stdout


# ---------------------------------------------------------------- workflow shape


def test_workflow_shape():
    wf = load_workflow(WF_FILE)
    on = wf.get(True, wf.get("on"))
    assert list(on) == ["workflow_dispatch"]
    assert on["workflow_dispatch"]["inputs"]["dry_run"]["default"] is True
    assert wf["concurrency"]["cancel-in-progress"] is False
    # A preview must not queue behind an apply run held at the gate.
    group = wf["concurrency"]["group"]
    assert "inputs.dry_run" in group and "github.run_id" in group
    assert "'756-fleet-test-and-build-rollout'" in group
    # Order matters: the per-run group is the dry_run branch, the shared one the fallback.
    head, _, tail = group.partition("||")
    assert "inputs.dry_run &&" in head and "github.run_id" in head
    assert "'756-fleet-test-and-build-rollout'" in tail and "run_id" not in tail
    plan, apply = wf["jobs"]["plan"], wf["jobs"]["apply"]
    assert plan["environment"] == "github-prod-read"
    assert apply["environment"] == "github-prod"
    assert "inputs.dry_run == false" in apply["if"]
    text = (REPO_ROOT / ".github/workflows" / WF_FILE).read_text(encoding="utf-8")
    assert "read-all-cbm-ffc-copilot-mcp-github-pat" in text and "wr-all-cbm-ffc-copilot-mcp-github-pat" in text
    # Never pushes a default branch.
    assert 'git push -q -u origin "$BRANCH"' in text
    assert "push origin main" not in text and 'push origin "$branch"' not in text
    assert "--method PUT" not in text and "-X PUT" not in text


def test_apply_reclassifies_and_fetches_branch_before_lease_push():
    text = (REPO_ROOT / ".github/workflows" / WF_FILE).read_text(encoding="utf-8")
    apply_part = text[text.index("  apply:"):]
    assert "fleet-test-and-build.js apply target-repo" in apply_part
    assert apply_part.index("refs/remotes/origin/${BRANCH}") < apply_part.index("--force-with-lease")


def test_plan_skips_a_commitless_repo_but_keeps_other_clone_failures_as_errors():
    """FFC-Discussions has a default branch name and no commits, so its clone fails.

    Runs the real snippet under a stub `gh` for all three commits-API outcomes."""
    text = (REPO_ROOT / ".github/workflows" / WF_FILE).read_text(encoding="utf-8")
    start = text.index('                if gh api "repos/${full}/commits?per_page=1"')
    end = text.index("                fi\n", start) + len("                fi\n")
    snippet = "\n".join(line[16:] for line in text[start:end].splitlines())
    cases = {
        "ok": ("exit 0", "error"),
        "empty": ('echo \'{"message":"Git Repository is empty.","status":"409"}\' >&2; exit 1', "skip"),
        "other": ('echo "HTTP 404: Not Found" >&2; exit 1', "error"),
    }
    for name, (gh_body, want) in cases.items():
        with tempfile.TemporaryDirectory() as d:
            stub = pathlib.Path(d) / "gh"
            stub.write_text(f"#!/bin/bash\n{gh_body}\n", encoding="utf-8")
            stub.chmod(0o755)
            (pathlib.Path(d) / "err").write_text("fatal: Remote branch main not found\n", encoding="utf-8")
            script = f'full=o/r; tmpd="{d}"\n{snippet}\njq -r .action <<<"$result"\n'
            env = dict(os.environ)
            env["PATH"] = f"{d}{os.pathsep}{env['PATH']}"
            r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, encoding="utf-8", env=env)
            assert r.returncode == 0, (name, r.stderr)
            assert r.stdout.strip() == want, (name, r.stdout, r.stderr)


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_")]

if __name__ == "__main__":
    harden_report_streams()
    failures = 0
    for t in TESTS:
        try:
            t()
            print(f"  PASS {t.__name__}")
        except AssertionError as e:
            failures += 1
            print(f"  FAIL {t.__name__}: {str(e)[:400]}")
    sys.exit(1 if failures else 0)
