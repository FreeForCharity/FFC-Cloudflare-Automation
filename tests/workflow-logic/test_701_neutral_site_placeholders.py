"""Tests for scripts/Set-NeutralSitePlaceholders.ps1 (701's content step).

Clarke, 2026-12-12: a charity site built from an FFC template must not show
Free For Charity's logo, photos or icons as its own. The script swaps each FFC
original still in public/ for a neutral placeholder, and must never overwrite
an image the charity supplied.

Run: python3 tests/workflow-logic/test_701_neutral_site_placeholders.py
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_extract import child_env
from wf_report import harden_report_streams

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "Set-NeutralSitePlaceholders.ps1"
APPLY = REPO_ROOT / "scripts" / "Apply-WebsiteReactTemplate.ps1"
PLACEHOLDERS = REPO_ROOT / "assets" / "site-placeholders"
MANIFEST = json.loads((PLACEHOLDERS / "manifest.json").read_text(encoding="utf-8"))


def _sha(p: pathlib.Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _site_with_ffc_originals(root: pathlib.Path, placeholder_dir: pathlib.Path) -> None:
    """A fake site whose public/ files hash to the manifest's FFC originals.

    The real originals are not in this repo, so the test builds its own
    "originals" and a manifest that lists them: what is under test is the
    replace-only-the-original rule, not the specific FFC bytes.
    """
    files = {}
    for rel in MANIFEST["files"]:
        target = root / "public" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"FFC original " + rel.encode())
        files[rel] = [_sha(target)]
        src = placeholder_dir / rel
        src.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(PLACEHOLDERS / rel, src)
    (placeholder_dir / "manifest.json").write_text(json.dumps({"files": files}), encoding="utf-8")


def _run(repo: pathlib.Path, placeholder_dir: pathlib.Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["pwsh", "-NoProfile", "-NonInteractive", "-File", str(SCRIPT),
         "-RepoPath", str(repo), "-PlaceholderDir", str(placeholder_dir)],
        capture_output=True, text=True, encoding="utf-8", env=child_env(), check=False,
    )


def test_every_manifest_entry_has_a_placeholder_and_a_full_sha256():
    assert MANIFEST["files"], "manifest lists no files"
    for rel, hashes in MANIFEST["files"].items():
        assert (PLACEHOLDERS / rel).is_file(), f"no placeholder for {rel}"
        assert ".." not in pathlib.PurePosixPath(rel).parts, rel
        assert hashes and all(len(h) == 64 and int(h, 16) >= 0 for h in hashes), rel
        assert _sha(PLACEHOLDERS / rel) not in hashes, f"{rel}: placeholder equals an FFC original"


def test_replaces_ffc_originals_with_the_placeholders():
    td = pathlib.Path(tempfile.mkdtemp())
    try:
        ph = td / "ph"
        _site_with_ffc_originals(td / "site", ph)
        r = _run(td / "site", ph)
        assert r.returncode == 0, r.stderr
        assert "Replaced Free For Charity images" in r.stdout, r.stdout
        for rel in MANIFEST["files"]:
            assert _sha(td / "site" / "public" / rel) == _sha(PLACEHOLDERS / rel), rel
    finally:
        shutil.rmtree(td)


def test_never_overwrites_an_image_the_charity_supplied():
    td = pathlib.Path(tempfile.mkdtemp())
    try:
        ph = td / "ph"
        _site_with_ffc_originals(td / "site", ph)
        logo = td / "site" / "public" / "Images" / "logo.webp"
        logo.write_bytes(b"the charity's own logo")
        r = _run(td / "site", ph)
        assert r.returncode == 0, r.stderr
        assert logo.read_bytes() == b"the charity's own logo"
        hero = td / "site" / "public" / "Images" / "figma-hero-img.webp"
        assert _sha(hero) == _sha(PLACEHOLDERS / "Images" / "figma-hero-img.webp")
        # Second run: nothing left to replace, and it says so.
        r2 = _run(td / "site", ph)
        assert r2.returncode == 0, r2.stderr
        assert "No Free For Charity images left to replace." in r2.stdout, r2.stdout
    finally:
        shutil.rmtree(td)


def test_a_site_without_the_files_is_left_alone():
    td = pathlib.Path(tempfile.mkdtemp())
    try:
        (td / "site" / "public").mkdir(parents=True)
        r = _run(td / "site", PLACEHOLDERS)
        assert r.returncode == 0, r.stderr
        assert "No Free For Charity images left to replace." in r.stdout, r.stdout
        assert list((td / "site" / "public").iterdir()) == []
    finally:
        shutil.rmtree(td)


def test_the_content_step_calls_it():
    text = APPLY.read_text(encoding="utf-8")
    assert "Set-NeutralSitePlaceholders.ps1" in text


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_")]

# Only these cases run the PowerShell script; the others read files and run anywhere.
NEEDS_PWSH = {
    "test_replaces_ffc_originals_with_the_placeholders",
    "test_never_overwrites_an_image_the_charity_supplied",
    "test_a_site_without_the_files_is_left_alone",
}

if __name__ == "__main__":
    harden_report_streams()
    have_pwsh = shutil.which("pwsh") is not None
    failures = 0
    for t in TESTS:
        if t.__name__ in NEEDS_PWSH and not have_pwsh:
            print(f"  SKIP {t.__name__} (pwsh not installed; runs in CI)")
            continue
        try:
            t()
            print(f"  PASS {t.__name__}")
        except AssertionError as e:
            failures += 1
            print(f"  FAIL {t.__name__}: {str(e)[:600]}")
    sys.exit(1 if failures else 0)
