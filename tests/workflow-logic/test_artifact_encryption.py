"""Client-data artifacts are uploaded encrypted (public repo, #1919 follow-up).

Two halves:

- the tree guard, `scripts/check-artifact-encryption.py`: every WHMCS/Zeffy
  upload is an `.ffcenc` bundle from `.github/actions/encrypt-artifact` (kept at
  most 7 days, keyed from `vars.FFC_ARTIFACT_PUBLIC_KEY`), or is allowlisted
  with a reason. Mutations prove it flags a plaintext upload, a long retention
  and a hard-coded key, not just that today's tree is clean.
- the tool, `scripts/ffc-artifact-crypt.py`: a real keygen/encrypt/decrypt round
  trip, plaintext removal, fail-closed on a missing or private key, and a tar
  member that tries to escape the output folder.
"""
from __future__ import annotations

import importlib.util
import io
import json
import os
import pathlib
import subprocess
import sys
import tarfile
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_report import harden_report_streams  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[2]
CHECK = ROOT / "scripts" / "check-artifact-encryption.py"
CRYPT = ROOT / "scripts" / "ffc-artifact-crypt.py"
ACTION = ROOT / ".github" / "actions" / "encrypt-artifact" / "action.yml"


def _load(path: pathlib.Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None, f"cannot import {path}"
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


check = _load(CHECK, "check_artifact_encryption")


def _have_mlkem() -> bool:
    try:
        from cryptography.hazmat.primitives.asymmetric import mlkem  # noqa: F401
    except ImportError:
        return False
    return True


class Skip(Exception):
    pass


def _run(*args: str, cwd: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-X", "utf8", str(CRYPT), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=dict(os.environ),
        cwd=cwd,
    )


# --- the tree guard -----------------------------------------------------------

def test_the_tree_is_clean_and_has_no_stale_allowlist_entries():
    findings, unreadable, seen = check.scan()
    assert not unreadable, f"unreadable workflows make this a blind pass: {unreadable}"
    assert not findings, "\n".join(findings)
    stale = sorted(set(check.PLAINTEXT_OK) - seen)
    assert not stale, f"PLAINTEXT_OK names uploads that no longer exist: {stale}"
    assert len(seen) >= 20, f"only {len(seen)} plaintext uploads seen; is the walk finding the workflows?"


def test_the_known_client_data_exports_are_encrypted():
    """Named, not counted: a count passes on a walk that found the wrong sites."""
    import yaml

    for wf, artifact in [
        ("208-whmcs-tickets-export.yml", "whmcs_tickets"),
        ("209-whmcs-tickets-triage.yml", "whmcs_tickets_triage"),
        ("213-whmcs-zeffy-payments-import-draft.yml", "whmcs_clients"),
        ("226-whmcs-application-triage.yml", "whmcs_application_triage"),
        ("403-zeffy-contacts-export.yml", "zeffy_contacts"),
    ]:
        doc = yaml.safe_load((ROOT / ".github" / "workflows" / wf).read_text(encoding="utf-8"))
        hits = [
            (s.get("with") or {})
            for _jid, _steps, s in check._uploads(doc)
            if (s.get("with") or {}).get("name") == artifact
        ]
        assert hits, f"{wf}: no upload named {artifact!r}"
        for w in hits:
            assert str(w.get("path", "")).strip().endswith(".ffcenc"), (
                f"{wf}: {artifact!r} is uploaded from {w.get('path')!r}, not an encrypted bundle"
            )


_WF = """\
name: t
on: workflow_dispatch
jobs:
  j:
    runs-on: ubuntu-latest
    steps:
      - name: Encrypt x
        uses: ./.github/actions/encrypt-artifact
        with:
          paths: |
            artifacts/x.csv
          output: artifacts/encrypted/x.ffcenc
          public-key: KEY
      - name: Upload x
        uses: actions/upload-artifact@v7
        with:
          name: x
          path: PATH
          retention-days: DAYS
"""


def _scan_one(path: str, days: str, key: str = "${{ vars.FFC_ARTIFACT_PUBLIC_KEY }}") -> list:
    with tempfile.TemporaryDirectory() as td:
        text = _WF.replace("PATH", path).replace("DAYS", days).replace("KEY", key)
        (pathlib.Path(td) / "299-test.yml").write_text(text, encoding="utf-8")
        findings, unreadable, _ = check.scan(pathlib.Path(td))
    assert not unreadable, unreadable
    return findings


def test_the_guard_accepts_the_shipped_shape():
    assert _scan_one("artifacts/encrypted/x.ffcenc", "7") == []


def test_the_guard_flags_a_plaintext_upload():
    findings = _scan_one("artifacts/x.csv", "7")
    assert len(findings) == 1 and "plaintext" in findings[0], findings


def test_the_guard_flags_a_long_retention():
    findings = _scan_one("artifacts/encrypted/x.ffcenc", "30")
    assert len(findings) == 1 and "retention-days" in findings[0], findings


def test_the_guard_flags_a_hard_coded_key():
    findings = _scan_one("artifacts/encrypted/x.ffcenc", "7", key="v2.AAAA.BBBB")
    assert len(findings) == 1 and "public-key" in findings[0], findings


def test_the_action_fails_closed_without_a_key_and_removes_plaintext():
    text = ACTION.read_text(encoding="utf-8")
    assert "IsNullOrWhiteSpace($env:FFC_ARTIFACT_PUBLIC_KEY)" in text and "exit 1" in text, (
        "the action must fail when no public key is configured"
    )
    assert "'--remove-plaintext'" in text, "the action must delete the plaintext it encrypted"


# --- the tool -----------------------------------------------------------------

def _keypair(td: pathlib.Path) -> tuple[pathlib.Path, str]:
    key = td / "private.pem"
    r = _run("keygen", "--out", str(key), "--bits", "3072")
    assert r.returncode == 0, r.stderr
    line = r.stdout.strip()
    assert line.startswith("v2."), f"keygen printed {line[:20]!r}, not a v2 line"
    return key, line


def test_round_trip_removes_plaintext_and_logs_no_file_names():
    if not _have_mlkem():
        raise Skip("cryptography without ML-KEM; runs in CI")
    with tempfile.TemporaryDirectory() as tmp:
        td = pathlib.Path(tmp)
        key, pub = _keypair(td)
        work = td / "work"
        (work / "artifacts" / "sub").mkdir(parents=True)
        (work / "artifacts" / "Jane-Doe.csv").write_text("name,email\nx,y\n", encoding="utf-8")
        (work / "artifacts" / "sub" / "b.json").write_text("{}", encoding="utf-8")
        r = _run("encrypt", "--recipient", pub, "--out", "out/x.ffcenc", "--remove-plaintext",
                 "artifacts/*.csv", "artifacts/sub", cwd=str(work))
        assert r.returncode == 0, r.stderr
        assert "Jane-Doe" not in r.stdout + r.stderr, "file names can carry a client's name; log counts only"
        assert not (work / "artifacts" / "Jane-Doe.csv").exists(), "plaintext left behind"
        assert not (work / "artifacts" / "sub").exists(), "plaintext folder left behind"
        env = json.loads((work / "out" / "x.ffcenc").read_text(encoding="utf-8"))
        assert "name,email" not in json.dumps(env), "envelope carries plaintext"
        r = _run("decrypt", "--key", str(key), "--out-dir", str(td / "dec"), str(work / "out" / "x.ffcenc"))
        assert r.returncode == 0, r.stderr
        assert (td / "dec" / "artifacts" / "Jane-Doe.csv").read_text(encoding="utf-8") == "name,email\nx,y\n"
        assert (td / "dec" / "artifacts" / "sub" / "b.json").exists()


def test_a_missing_key_fails_and_keeps_nothing_readable_in_the_output():
    if not _have_mlkem():
        raise Skip("cryptography without ML-KEM; runs in CI")
    with tempfile.TemporaryDirectory() as tmp:
        work = pathlib.Path(tmp)
        (work / "a.csv").write_text("x", encoding="utf-8")
        env = dict(os.environ)
        env.pop("FFC_ARTIFACT_PUBLIC_KEY", None)
        r = subprocess.run(
            [sys.executable, "-X", "utf8", str(CRYPT), "encrypt", "--out", "o.ffcenc", "a.csv"],
            capture_output=True, text=True, encoding="utf-8", env=env, cwd=str(work),
        )
        assert r.returncode == 2, (r.returncode, r.stderr)
        assert r.stderr.strip(), "a refusal must say why"
        assert not (work / "o.ffcenc").exists()


def test_a_private_key_is_refused_as_a_recipient():
    if not _have_mlkem():
        raise Skip("cryptography without ML-KEM; runs in CI")
    with tempfile.TemporaryDirectory() as tmp:
        td = pathlib.Path(tmp)
        key, _pub = _keypair(td)
        (td / "a.csv").write_text("x", encoding="utf-8")
        r = _run("encrypt", "--recipient", key.read_text(encoding="utf-8"), "--out", "o.ffcenc", "a.csv", cwd=str(td))
        assert r.returncode == 2, (r.returncode, r.stderr)
        assert not (td / "o.ffcenc").exists()
        assert (td / "a.csv").exists()


def test_nothing_matched_is_an_error_unless_allowed():
    if not _have_mlkem():
        raise Skip("cryptography without ML-KEM; runs in CI")
    with tempfile.TemporaryDirectory() as tmp:
        td = pathlib.Path(tmp)
        _key, pub = _keypair(td)
        r = _run("encrypt", "--recipient", pub, "--out", "o.ffcenc", "nope/*.csv", cwd=str(td))
        assert r.returncode == 3 and "no files matched" in r.stderr, (r.returncode, r.stderr)
        r = _run("encrypt", "--recipient", pub, "--out", "o.ffcenc", "--allow-empty", "nope/*.csv", cwd=str(td))
        assert r.returncode == 0 and "no files matched" in r.stderr, (r.returncode, r.stderr)


def test_safe_extract_refuses_a_member_outside_the_folder():
    if not _have_mlkem():
        raise Skip("cryptography without ML-KEM; runs in CI")
    crypt = _load(CRYPT, "ffc_artifact_crypt")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        data = b"x"
        info = tarfile.TarInfo("../escape.txt")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    buf.seek(0)
    with tempfile.TemporaryDirectory() as tmp:
        out = pathlib.Path(tmp) / "out"
        out.mkdir()
        with tarfile.open(fileobj=buf, mode="r:gz") as tar:
            try:
                crypt.safe_extract(tar, str(out))
            except ValueError as exc:
                assert "outside" in str(exc)
            else:
                raise AssertionError("safe_extract wrote a member outside the output folder")
        assert not (pathlib.Path(tmp) / "escape.txt").exists()


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_")]

if __name__ == "__main__":
    harden_report_streams()
    failed = 0
    for fn in TESTS:
        try:
            fn()
            print(f"  PASS {fn.__name__}")
        except Skip as s:
            print(f"  SKIP {fn.__name__} ({s})")
        except AssertionError as e:
            failed += 1
            print(f"  FAIL {fn.__name__}: {str(e)[:600]}")
    sys.exit(1 if failed else 0)
