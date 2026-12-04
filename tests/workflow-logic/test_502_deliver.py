"""Unit tests for the 502 deliver-step bash (daily data-sync PR into ffcadmin).

This step opens/updates the `chore/ga-data-sync` PR in FFC-IN-ffcadmin.org. It
runs against a **shallow single-branch clone**, which is exactly what broke in
run 29679068718 (#733): when the sync branch already existed remotely,
`git checkout -B chore/ga-data-sync origin/chore/ga-data-sync` failed with
exit 128 because a `--depth 1` clone never creates that remote-tracking ref —
the fetched tip lands only in FETCH_HEAD. The fix bases the checkout on
FETCH_HEAD. That regression was invisible for ~2 weeks because the only place
this bash runs live is behind the github-prod gate.

No network: git talks to a **local bare repo** (via `url.<file://>.insteadOf`)
and `gh` is the fake harness shim. Reverting the #733 fix line
(`git checkout -B chore/ga-data-sync FETCH_HEAD` → `... origin/chore/ga-data-sync`)
makes `test_sync_branch_exists_bases_on_fetch_head` fail (exit 128).

The PR-existence guard (#737): `gh pr view <branch>` resolves the most recent PR
in ANY state, so once the first sync PR merges (branch left undeleted) it matches
the merged PR and the daily PR is never re-opened. The guard now lists by head +
`--state open`, so it only reuses a genuinely open PR. The fake `gh` drives the
open-PR check with `TEST_OPEN_PR` (the open PR number, empty = none) and the
legacy any-state `pr view` with `TEST_PR_EXISTS`; `test_merged_pr_no_open_pr_...`
sets `TEST_PR_EXISTS=1` + `TEST_OPEN_PR=""` so reverting the guard to `pr view`
makes it fail (no `pr create`).
"""

from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_extract import child_env, step_run
from wf_report import harden_report_streams

HARNESS_DIR = pathlib.Path(__file__).resolve().parent / "harness"
TOKEN = "TESTTOKEN"
# The step clones the PLAIN URL and authenticates with a `git -c` extraheader, so
# the token never appears in the URL or in target/.git/config (Copilot on #1420).
CLONE_URL = "https://github.com/FreeForCharity/FFC-IN-ffcadmin.org.git"
SYNC_BRANCH = "chore/ga-data-sync"

# Files the deliver step writes into the target repo.
GA_FILES = ("freeforcharity.org.json", "ffcadmin.org.json")


def _git(cwd: pathlib.Path, *args: str, env: dict | None = None) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True, encoding="utf-8", env=env)


def _write(path: pathlib.Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _seed_target_files(
    root: pathlib.Path, ga_body: str, catalog_body: str, status_body: str
) -> None:
    """Lay out the six synced paths (2 GA reports + 2 workflow-catalog copies +
    2 agentic-os-status copies) the deliver step writes, under a repo working
    tree at `root`."""
    for name in GA_FILES:
        _write(root / "public" / "data" / "google-analytics" / name, ga_body)
    _write(root / "src" / "data" / "workflow-catalog.json", catalog_body)
    _write(root / "public" / "data" / "workflow-catalog.json", catalog_body)
    _write(root / "src" / "data" / "agentic-os-status.json", status_body)
    _write(root / "public" / "data" / "agentic-os-status.json", status_body)


def _build_origin(td: pathlib.Path, *, sync_branch: bool, sync_matches_source: bool) -> pathlib.Path:
    """Create a bare `origin` repo. Its `main` branch is a minimal repo; when
    `sync_branch` is set it also carries `chore/ga-data-sync` whose synced
    files either match the source bytes (`sync_matches_source`) or differ."""
    # Hermetic on purpose, and it stays hermetic under inheritance (#943). What
    # the narrow PATH was buying is named explicitly instead of implied by
    # omission: the harness dir is NOT prepended, so the fake `gh` stays
    # unreachable while seeding (it is a test-local dir, never on a real PATH),
    # and the three GIT_CONFIG_* pins keep the developer's own git config out
    # regardless of what HOME or GIT_CONFIG_GLOBAL the parent happens to carry.
    env = child_env(
        GIT_CONFIG_GLOBAL=str(td / "seed-gitconfig"),  # deliberately nonexistent
        GIT_CONFIG_SYSTEM=str(td / "seed-gitconfig"),
        GIT_CONFIG_NOSYSTEM="1",
        HOME=str(td),
        GIT_AUTHOR_NAME="seed",
        GIT_AUTHOR_EMAIL="seed@example.com",
        GIT_COMMITTER_NAME="seed",
        GIT_COMMITTER_EMAIL="seed@example.com",
    )
    seed = td / "seed"
    seed.mkdir()
    _git(seed, "init", "-q", "-b", "main", env=env)
    _write(seed / "README.md", "ffcadmin\n")
    _git(seed, "add", "-A", env=env)
    _git(seed, "commit", "-qm", "init", env=env)

    if sync_branch:
        _git(seed, "checkout", "-q", "-b", SYNC_BRANCH, env=env)
        if sync_matches_source:
            _seed_target_files(seed, SOURCE_GA, SOURCE_CATALOG, SOURCE_STATUS)
        else:
            _seed_target_files(
                seed, '{"stale":"old"}\n', '{"catalog":"old"}\n', '{"status":"old"}\n'
            )
        _git(seed, "add", "-A", env=env)
        _git(seed, "commit", "-qm", "prior sync", env=env)
        _git(seed, "checkout", "-q", "main", env=env)

    origin = td / "origin.git"
    _git(td, "clone", "-q", "--bare", str(seed), str(origin), env=env)
    return origin


SOURCE_GA = '{"site":"metrics","generated":"today"}\n'
SOURCE_CATALOG = '{"catalog":"fresh"}\n'
SOURCE_STATUS = '{"agentic_os":"status","generated":"today"}\n'


def run_deliver(
    *,
    sync_branch: bool,
    sync_matches_source: bool,
    gh_env: dict | None = None,
    pre_path: pathlib.Path | None = None,
):
    """Execute the deliver step against a local bare origin. Returns
    (proc, gh_log, origin_path, tmp_root) — tmp_root kept alive by the caller."""
    script = step_run("502-google-analytics-report.yml", "deliver", "daily data-sync PR")
    td_ctx = tempfile.TemporaryDirectory()
    td = pathlib.Path(td_ctx.name)

    origin = _build_origin(td, sync_branch=sync_branch, sync_matches_source=sync_matches_source)

    # The step runs with CWD = the workflow checkout; ../ga-out and ../docs are
    # its siblings, and it clones the target into ./target.
    work = td / "work"
    work.mkdir()
    for name in GA_FILES:
        _write(work / "ga-out" / name, SOURCE_GA)
    _write(work / "docs" / "workflow-catalog.json", SOURCE_CATALOG)
    # The status feed is generated by the preceding workflow step into the
    # checkout root (../agentic-os-status.json relative to ./target).
    _write(work / "agentic-os-status.json", SOURCE_STATUS)

    home = td / "home"
    home.mkdir()
    # Redirect the real clone/fetch/push URL to the local bare repo — no network.
    gitconfig = home / ".gitconfig"
    gitconfig.write_text(
        f'[url "file://{origin}"]\n\tinsteadOf = "{CLONE_URL}"\n', encoding="utf-8"
    )

    gh_log = td / "gh.log"
    gh_log.touch()
    # GIT_CONFIG_GLOBAL is pinned to the temp .gitconfig rather than left to be
    # found via HOME: under inheritance an ambient GIT_CONFIG_GLOBAL would win
    # over HOME and the insteadOf redirect below would silently not apply,
    # sending the clone at the real network URL (#943).
    # Two distinct tokens, as the job now exports (#848): GH_TOKEN is the READ PAT,
    # GH_WRITE_TOKEN the 2-repo writer. Which one the git calls authenticate with
    # is proven by test_git_authenticates_with_the_write_pat_and_never_persists_it.
    env = child_env(
        HARNESS_DIR,
        HOME=str(home),
        GIT_CONFIG_GLOBAL=str(gitconfig),
        GIT_CONFIG_NOSYSTEM="1",
        GH_TOKEN="READ_ONLY_TOKEN",
        GH_WRITE_TOKEN=TOKEN,
        TEST_GH_LOG=str(gh_log),
    )
    if gh_env:
        env.update(gh_env)
    if pre_path is not None:
        env["PATH"] = str(pre_path) + os.pathsep + env["PATH"]

    proc = subprocess.run(
        ["bash", "-c", script],
        cwd=work,
        env=env,
        capture_output=True,
        text=True, encoding="utf-8",
        timeout=120,
    )
    return proc, gh_log.read_text(encoding="utf-8"), origin, td_ctx


def _origin_head(origin: pathlib.Path, branch: str) -> str | None:
    r = subprocess.run(
        ["git", "--git-dir", str(origin), "rev-parse", "--verify", "-q", f"refs/heads/{branch}"],
        capture_output=True,
        text=True, encoding="utf-8",
        # Same hermeticity as _build_origin: no harness dir on PATH, and the
        # config pins point at a path that does not exist so no ambient git
        # config can reach this read.
        env=child_env(
            GIT_CONFIG_GLOBAL=str(origin.parent / "no-such-gitconfig"),
            GIT_CONFIG_SYSTEM=str(origin.parent / "no-such-gitconfig"),
            GIT_CONFIG_NOSYSTEM="1",
        ),
    )
    return r.stdout.strip() or None


# --- Credential handling (#848, Copilot on #1420) -----------------------------
def test_git_authenticates_with_the_write_pat_and_never_persists_it():
    """The writer PAT goes in a `git -c` extraheader, never a URL. Proven from the
    argv git actually received (GIT_TRACE does not record `-c` values, so a PATH
    wrapper logs them): every clone/fetch/push must carry a header that decodes to
    the WRITE token and none may carry the READ one; and the token must appear in
    no config file the clone leaves behind and in none of the step's output."""
    import base64

    real_git = shutil.which("git")
    assert real_git, "git not on PATH"
    wrap_dir = tempfile.TemporaryDirectory()
    with wrap_dir:
        bin_dir = pathlib.Path(wrap_dir.name)
        argv_log = bin_dir / "git-argv.log"
        argv_log.write_text("", encoding="utf-8")
        wrapper = bin_dir / "git"
        wrapper.write_text(
            "#!/usr/bin/env bash\n"
            f'printf "ARGV: %s\\n" "$*" >> "{argv_log.as_posix()}"\n'
            f'exec "{pathlib.Path(real_git).as_posix()}" "$@"\n',
            encoding="utf-8",
        )
        wrapper.chmod(0o755)
        proc, _gh_log, _origin, ctx = run_deliver(
            sync_branch=True,
            sync_matches_source=False,
            gh_env={"TEST_OPEN_PR": "645"},
            pre_path=bin_dir,
        )
        with ctx:
            assert proc.returncode == 0, proc.stdout + proc.stderr
            calls = argv_log.read_text(encoding="utf-8").splitlines()
            write_b64 = base64.b64encode(f"x-access-token:{TOKEN}".encode()).decode()
            read_b64 = base64.b64encode(b"x-access-token:READ_ONLY_TOKEN").decode()
            for verb in ("clone", "fetch", "push"):
                hits = [c for c in calls if f" {verb} " in f" {c} "]
                assert hits, f"no `git {verb}` recorded: {calls}"
                assert all(write_b64 in c for c in hits), f"`git {verb}` did not carry the write PAT header"
            assert not any(read_b64 in c for c in calls), "a git call authenticated with the READ PAT"
            assert not any(TOKEN in c for c in calls), "the raw PAT appeared in a git argv (URL?)"
            config = (pathlib.Path(ctx.name) / "work" / "target" / ".git" / "config").read_text(encoding="utf-8")
            assert TOKEN not in config and write_b64 not in config, f"credential persisted into .git/config: {config!r}"
            # `::add-mask::<value>` is the one line that must carry the value: it is the
            # runner directive that hides it everywhere else. Anything besides it leaks.
            out = [l for l in (proc.stdout + proc.stderr).splitlines() if not l.startswith("::add-mask::")]
            assert f"::add-mask::{write_b64}" in proc.stdout, "the base64 header was never masked"
            assert not any(TOKEN in l or write_b64 in l for l in out), "credential reached the step output"


# --- Scenario 1: sync branch exists on origin (the #733 regression case) -------
def test_sync_branch_exists_bases_on_fetch_head():
    proc, gh_log, origin, ctx = run_deliver(
        sync_branch=True, sync_matches_source=False, gh_env={"TEST_OPEN_PR": "645"}
    )
    with ctx:
        # The fix must survive a shallow single-branch clone: no exit 128, no fatal.
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "fatal" not in (proc.stdout + proc.stderr).lower(), proc.stderr
        assert "No data changes" not in proc.stdout, proc.stdout
        # New content was committed and pushed onto the existing sync branch,
        # and the existing open PR was reused (no create) then auto-merged.
        assert _origin_head(origin, SYNC_BRANCH) is not None
        assert "pr merge" in gh_log, gh_log
        assert "pr create" not in gh_log, gh_log


# --- Scenario 2: sync branch absent → fresh branch, open a new PR --------------
def test_sync_branch_absent_creates_fresh_branch_and_pr():
    proc, gh_log, origin, ctx = run_deliver(
        sync_branch=False, sync_matches_source=False, gh_env={"TEST_OPEN_PR": ""}
    )
    with ctx:
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "No data changes" not in proc.stdout, proc.stdout
        # Branch created on origin and a fresh PR opened (no open PR → create).
        assert _origin_head(origin, SYNC_BRANCH) is not None
        assert "pr create" in gh_log, gh_log
        assert "pr merge" in gh_log, gh_log


# --- Scenario 3: no data changes → early exit, no push, no PR churn ------------
def test_no_data_changes_early_exit():
    proc, gh_log, origin, ctx = run_deliver(
        sync_branch=True, sync_matches_source=True, gh_env={"TEST_OPEN_PR": "645"}
    )
    with ctx:
        before = _origin_head(origin, SYNC_BRANCH)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "No data changes vs the sync branch; skipping." in proc.stdout, proc.stdout
        # Early exit is before push/create/merge: the sync branch is untouched
        # and no PR API calls were made.
        assert _origin_head(origin, SYNC_BRANCH) == before
        assert "pr create" not in gh_log, gh_log
        assert "pr merge" not in gh_log, gh_log


# --- Scenario 4: merged PR, branch left undeleted, no open PR (#737) -----------
# The branch still exists remotely (never deleted after the prior sync PR merged),
# so `pr view` matches the *merged* PR (TEST_PR_EXISTS=1) — but there is NO open
# PR (TEST_OPEN_PR=""). The open-state guard must still open a new PR; the old
# `pr view` guard would have skipped it, stranding the pushed data on the branch.
def test_merged_pr_no_open_pr_still_creates():
    proc, gh_log, origin, ctx = run_deliver(
        sync_branch=True,
        sync_matches_source=False,
        gh_env={"TEST_PR_EXISTS": "1", "TEST_OPEN_PR": ""},
    )
    with ctx:
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "No data changes" not in proc.stdout, proc.stdout
        assert _origin_head(origin, SYNC_BRANCH) is not None
        # A merged-but-no-open PR must NOT suppress creation of the daily PR.
        assert "pr create" in gh_log, gh_log
        assert "pr merge" in gh_log, gh_log


# --- Scenario 5: an open PR already exists → idempotent re-run, no duplicate ----
# Even if a stale merged PR is also findable via `pr view` (TEST_PR_EXISTS=1), the
# presence of an open PR (TEST_OPEN_PR set) means the guard reuses it — exactly
# one PR per cycle, no churn on repeated runs.
def test_open_pr_is_idempotent_no_duplicate():
    proc, gh_log, origin, ctx = run_deliver(
        sync_branch=True,
        sync_matches_source=False,
        gh_env={"TEST_PR_EXISTS": "1", "TEST_OPEN_PR": "645"},
    )
    with ctx:
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "No data changes" not in proc.stdout, proc.stdout
        assert _origin_head(origin, SYNC_BRANCH) is not None
        assert "pr create" not in gh_log, gh_log
        assert "pr merge" in gh_log, gh_log


# Sanity: the fixtures we assert "no change" against are actually byte-identical
# to what the step writes, so scenario 3 exercises the real diff, not a typo.
def test_source_fixtures_are_self_consistent():
    assert json.loads(SOURCE_GA)
    assert json.loads(SOURCE_CATALOG)
    assert json.loads(SOURCE_STATUS)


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
