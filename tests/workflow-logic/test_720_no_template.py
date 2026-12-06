"""Tests for 720's `none` template choice: an empty repo for FFC-IN- non-site projects.

Runs scripts/Create-GitHubRepo.ps1 in -DryRun, which prints each `gh` command
instead of running it, and checks the create command it would issue.

Skipped when pwsh is unavailable (local sandboxes); always runs in CI
(ubuntu-latest ships PowerShell).
"""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_extract import load_workflow
from wf_report import harden_report_streams

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "Create-GitHubRepo.ps1"


def run_script(template: str, *extra: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    return subprocess.run(
        [
            "pwsh", "-NoProfile", "-File", str(SCRIPT),
            "-RepoName", "FFC-IN-Example-Skills",
            "-TemplateRepo", template,
            "-DryRun",
            *extra,
        ],
        capture_output=True, text=True, encoding="utf-8", env=env, timeout=120,
    )


def dry_run(template: str) -> str:
    proc = run_script(template)
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    return out


def create_line(out: str) -> str:
    lines = [l for l in out.splitlines() if "[DRY RUN] gh repo create" in l]
    assert len(lines) == 1, out
    return lines[0]


def test_none_creates_an_empty_repo_with_a_readme():
    line = create_line(dry_run("none"))
    assert "--add-readme" in line, line
    assert "--template" not in line, line
    assert '"FreeForCharity/FFC-IN-Example-Skills"' in line, line


def test_none_refuses_to_enable_pages():
    proc = run_script("none", "-EnablePages")
    out = proc.stdout + proc.stderr
    assert proc.returncode != 0, out
    assert "cannot be combined with EnablePages" in out, out
    assert "gh repo create" not in out, out


def test_a_real_template_is_still_used():
    line = create_line(dry_run("FreeForCharity/FFC-IN-Footer_Only_Template"))
    assert '--template "FreeForCharity/FFC-IN-Footer_Only_Template"' in line, line
    assert "--add-readme" not in line, line


def test_workflow_offers_none_as_a_template_choice():
    wf = load_workflow("720-create-repo.yml")
    triggers = wf.get("on", wf.get(True))
    options = triggers["workflow_dispatch"]["inputs"]["TemplateRepo"]["options"]
    assert "none" in options, options
    assert options[0] == "FreeForCharity/FFC-IN-Footer_Only_Template", options


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_")]

if __name__ == "__main__":
    harden_report_streams()
    failures = 0
    for t in TESTS:
        if shutil.which("pwsh") is None and t.__name__ != "test_workflow_offers_none_as_a_template_choice":
            print(f"  SKIP {t.__name__} (pwsh not installed in this environment; runs in CI)")
            continue
        try:
            t()
            print(f"  PASS {t.__name__}")
        except AssertionError as e:
            failures += 1
            print(f"  FAIL {t.__name__}: {str(e)[:400]}")
    sys.exit(1 if failures else 0)
