"""Unit tests for 702's gated publish job: "Verify the packaged clone" (#983).

The build job runs with no credentials, so the publish job must not trust what
it hands over. This step is the check that stands between an unprivileged
bundle and the cross-repo PAT. Each test builds a real git repo, a real bundle
and runs the step's own bash, extracted from the workflow file.
"""

from __future__ import annotations

import hashlib
import pathlib
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_extract import child_env, forward_slashes, step_run
from wf_report import harden_report_streams

BRANCH = "clone/static-from-live-20261206080000"

GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
}


def git(cwd: pathlib.Path, *args: str) -> str:
    env = child_env(**GIT_ENV)
    return subprocess.run(
        ["git", *args], cwd=cwd, env=env, check=True, capture_output=True,
        text=True, encoding="utf-8",
    ).stdout.strip()


def commit_file(repo: pathlib.Path, rel: str, text: str, msg: str) -> None:
    f = repo / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--no-verify", "-m", msg)


def run_verify(
    *,
    build_changes=(("index.html", "<p>clone</p>"),),
    extra_commit: bool = False,
    branch: str = BRANCH,
    base_override: str | None = None,
    sha_override: str | None = None,
    rename_into_github: bool = False,
    rename_out_of_github: bool = False,
    stale_base: bool = False,
    base_from_other_branch: bool = False,
) -> tuple[subprocess.CompletedProcess, str]:
    script = step_run("702-ffc-ex-clone-deploy.yml", "publish", "Verify the packaged clone")
    with tempfile.TemporaryDirectory() as td:
        tdp = pathlib.Path(td)
        origin = tdp / "origin"
        origin.mkdir()
        git(origin, "init", "-q", "-b", "main")
        commit_file(origin, "README.md", "template\n", "template")
        commit_file(origin, ".github/workflows/ci.yml", "v1\n", "ci v1")
        commit_file(origin, "old.txt", "x\n", "more")
        # The default branch moves on: its workflow is now v2.
        commit_file(origin, ".github/workflows/ci.yml", "v2\n", "ci v2")
        git(origin, "checkout", "-q", "--orphan", "other")
        commit_file(origin, "other.txt", "o\n", "unrelated branch")
        other_sha = git(origin, "rev-parse", "HEAD")
        git(origin, "checkout", "-q", "main")

        # What the unprivileged build job does.
        build = tdp / "build"
        git(tdp, "clone", "-q", str(origin), str(build))
        if stale_base:
            # An older default-branch commit, still carrying ci.yml v1.
            git(build, "checkout", "-q", "HEAD~1")
        base_sha = git(build, "rev-parse", "HEAD")
        git(build, "checkout", "-q", "-b", BRANCH)
        if rename_out_of_github:
            git(build, "mv", ".github/workflows/ci.yml", "moved.yml")
        if rename_into_github:
            (build / ".github").mkdir(exist_ok=True)
            git(build, "mv", "old.txt", ".github/old.txt")
        for rel, text in build_changes:
            f = build / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text, encoding="utf-8")
        git(build, "add", "-A")
        git(build, "commit", "-q", "--no-verify", "-m", "clone")
        if extra_commit:
            commit_file(build, "second.html", "two", "second")
        runner_temp = tdp / "runner"
        (runner_temp / "clone-result").mkdir(parents=True)
        bundle = runner_temp / "clone-result" / "clone.bundle"
        git(build, "bundle", "create", str(bundle), BRANCH, f"^{base_sha}")
        sha = hashlib.sha256(bundle.read_bytes()).hexdigest()

        # What the publish job checks out with the PAT.
        ffc_ex = tdp / "ffc-ex"
        git(tdp, "clone", "-q", str(origin), str(ffc_ex))

        outputs = tdp / "output.txt"
        outputs.touch()
        env = child_env(
            **GIT_ENV,
            RUNNER_TEMP=forward_slashes(str(runner_temp)),
            GITHUB_OUTPUT=str(outputs),
            HOME=str(tdp),
            WANT_SHA256=sha_override if sha_override is not None else sha,
            BASE_SHA=(
                other_sha if base_from_other_branch
                else base_override if base_override is not None
                else base_sha
            ),
            TARGET_BRANCH=branch,
        )
        proc = subprocess.run(
            ["bash", "-c", script], cwd=ffc_ex, env=env, capture_output=True,
            text=True, encoding="utf-8", timeout=60,
        )
        return proc, outputs.read_text(encoding="utf-8")


def test_a_good_bundle_is_accepted_and_checked_out():
    proc, out = run_verify()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert f"branch={BRANCH}" in out, out


def test_a_bundle_whose_hash_differs_from_the_build_job_is_refused():
    proc, out = run_verify(sha_override="0" * 64)
    assert proc.returncode != 0
    assert "does not match the build job" in proc.stdout, proc.stdout
    assert "branch=" not in out


def test_an_empty_recorded_hash_is_refused():
    proc, _ = run_verify(sha_override="")
    assert proc.returncode != 0
    assert "does not match the build job" in proc.stdout, proc.stdout


def test_a_branch_name_outside_the_clone_pattern_is_refused():
    proc, _ = run_verify(branch="main")
    assert proc.returncode != 0
    assert "is not clone/static-from-live" in proc.stdout, proc.stdout


def test_a_short_base_sha_is_refused():
    proc, _ = run_verify(base_override="abc123")
    assert proc.returncode != 0
    assert "is not a full commit sha" in proc.stdout, proc.stdout


def test_a_base_not_on_the_default_branch_is_refused():
    proc, _ = run_verify(base_override="1" * 40)
    assert proc.returncode != 0
    assert "is not on the FFC-EX default branch" in proc.stdout, proc.stdout


def test_a_base_on_another_branch_of_the_repo_is_refused():
    # A real commit that fetch-depth 0 brings into the checkout, but not on the
    # default branch.
    proc, _ = run_verify(base_from_other_branch=True)
    assert proc.returncode != 0
    assert "is not on the FFC-EX default branch" in proc.stdout, proc.stdout


def test_an_old_default_branch_base_carrying_old_workflows_is_refused():
    # The one commit leaves .github/ alone relative to its base, but the base
    # is stale, so the pushed branch would run ci.yml v1.
    proc, out = run_verify(stale_base=True)
    assert proc.returncode != 0
    assert ".github/workflows/ci.yml" in proc.stdout, proc.stdout
    assert "branch=" not in out


def test_a_non_ascii_file_name_under_dot_github_is_refused():
    proc, _ = run_verify(
        build_changes=(("index.html", "x"), (".github/workflows/\u00e9.yml", "on: push\n")),
    )
    assert proc.returncode != 0
    assert ".github/workflows/\u00e9.yml" in proc.stdout, proc.stdout


def test_a_rename_out_of_dot_github_is_refused():
    proc, _ = run_verify(rename_out_of_github=True)
    assert proc.returncode != 0
    assert ".github/workflows/ci.yml" in proc.stdout, proc.stdout


def test_more_than_one_commit_is_refused():
    proc, out = run_verify(extra_commit=True)
    assert proc.returncode != 0
    assert "Expected exactly one commit" in proc.stdout, proc.stdout
    assert "branch=" not in out


def test_a_change_under_dot_github_is_refused():
    proc, out = run_verify(
        build_changes=(("index.html", "x"), (".github/workflows/evil.yml", "on: push\n")),
    )
    assert proc.returncode != 0
    assert "differs from the FFC-EX default branch" in proc.stdout, proc.stdout
    assert ".github/workflows/evil.yml" in proc.stdout, proc.stdout
    assert "branch=" not in out


def test_a_rename_into_dot_github_is_refused():
    proc, _ = run_verify(rename_into_github=True)
    assert proc.returncode != 0
    assert ".github/old.txt" in proc.stdout, proc.stdout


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
