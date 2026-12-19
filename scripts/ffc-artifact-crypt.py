#!/usr/bin/env python3
"""Encrypt run artifacts that hold client data; decrypt them again (Clarke, 2026-12-13).

This repository is PUBLIC, so anyone signed in to GitHub can download a run's
artifacts. A workflow that exports client data (names, emails, addresses,
phones, IPs, application answers) therefore uploads it only as an envelope
from this script, made by `.github/actions/encrypt-artifact`.

The scheme is the one workflow 235 already uses for ticket threads (see
scripts/whmcs-ticket-thread-decrypt.py): AES-256-GCM under a key derived with
HKDF-SHA256 from TWO secrets, one wrapped with RSA-OAEP-SHA256 and one from
ML-KEM-768, so a copy kept today stays closed even if RSA alone falls later.
Only the format label differs, so a 235 envelope and an artifact envelope can
never be mistaken for each other. The plaintext is a gzip'd tar of the files.

    # once, on Clarke's PC: make the key pair. The private key stays in the
    # OneDrive backups folder (and Key Vault for phase 2); the printed `v2.`
    # line goes to the repo variable FFC_ARTIFACT_PUBLIC_KEY.
    # Full steps: docs/artifact-encryption.md.
    python3 scripts/ffc-artifact-crypt.py keygen --out private.pem

    # in a workflow (the encrypt-artifact action does this):
    python3 scripts/ffc-artifact-crypt.py encrypt --recipient "$KEY" \
        --out artifacts/x.ffcenc --remove-plaintext file1.csv dir/...

    # after downloading and unzipping the artifact:
    python3 scripts/ffc-artifact-crypt.py decrypt --key private.pem \
        --out-dir decrypted/ x.ffcenc

Keep private.pem and anything decrypted OUT of every repository.
"""

from __future__ import annotations

import argparse
import base64
import glob
import hashlib
import importlib.util
import io
import json
import os
import pathlib
import shutil
import sys
import tarfile

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import mlkem, padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

FORMAT = "ffc-artifact-v2"
ALG = "RSA-OAEP-SHA256+ML-KEM-768+HKDF-SHA256+A256GCM"
V2_PREFIX = "v2."
MIN_RSA_BITS = 3072
OAEP = padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None)

# Key generation and key loading are 235's, unchanged: one key file serves both.
_spec = importlib.util.spec_from_file_location(
    "ffc_ticket_thread_crypto", pathlib.Path(__file__).with_name("whmcs-ticket-thread-decrypt.py")
)
_t235 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_t235)
fingerprint_v2 = _t235.fingerprint_v2
load_private_key = _t235._load_key


def parse_recipient(line: str):
    """`v2.<RSA SPKI b64>.<ML-KEM-768 SPKI b64>` -> (rsa_public, mlkem_public). Refuses anything else."""
    line = (line or "").strip()
    if not line:
        raise ValueError("no recipient public key (set the repo variable FFC_ARTIFACT_PUBLIC_KEY)")
    if "PRIVATE" in line.upper():
        raise ValueError("that is a private key; pass the public `v2.` line only")
    if not line.startswith(V2_PREFIX) or line.count(".") != 2:
        raise ValueError("recipient must be the `v2.<rsa>.<ml-kem>` line printed by keygen")
    _, rsa_b64, kem_b64 = line.split(".")
    rsa_pub = serialization.load_der_public_key(base64.b64decode(rsa_b64, validate=True))
    if not hasattr(rsa_pub, "key_size") or rsa_pub.key_size < MIN_RSA_BITS:
        raise ValueError(f"recipient RSA key must be at least {MIN_RSA_BITS} bits")
    kem_pub = serialization.load_der_public_key(base64.b64decode(kem_b64, validate=True))
    if not isinstance(kem_pub, mlkem.MLKEM768PublicKey):
        raise ValueError("second part of the recipient is not an ML-KEM-768 public key")
    return rsa_pub, kem_pub


def _derive(rsa_secret: bytes, kem_secret: bytes, fp: str, wrapped: bytes, kem_ct: bytes) -> bytes:
    info = f"{FORMAT}|{fp}".encode("utf-8") + hashlib.sha256(wrapped + kem_ct).digest()
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=info).derive(rsa_secret + kem_secret)


def bundle(paths: list[str]) -> tuple[bytes, list[str]]:
    """A gzip'd tar of every existing file matched by `paths` (files, dirs or globs)."""
    found: list[pathlib.Path] = []
    for p in paths:
        p = p.strip()
        if not p:
            continue
        for m in sorted(glob.glob(p, recursive=True)) or []:
            mp = pathlib.Path(m)
            if mp.is_dir():
                found.extend(sorted(x for x in mp.rglob("*") if x.is_file()))
            elif mp.is_file():
                found.append(mp)
    seen: set[str] = set()
    names: list[str] = []
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for f in found:
            arc = f.as_posix().lstrip("/")
            while arc.startswith("../"):
                arc = arc[3:]
            if ":" in arc[:3]:  # C:/... on a Windows runner
                arc = arc.split(":", 1)[1].lstrip("/")
            if arc in seen:
                continue
            seen.add(arc)
            names.append(arc)
            tar.add(str(f), arcname=arc, recursive=False)
    return buf.getvalue(), names


def encrypt_bytes(plain: bytes, recipient: str) -> dict:
    rsa_pub, kem_pub = parse_recipient(recipient)
    fp = fingerprint_v2(rsa_pub, kem_pub)
    rsa_secret = os.urandom(32)
    wrapped = rsa_pub.encrypt(rsa_secret, OAEP)
    kem_secret, kem_ct = kem_pub.encapsulate()
    key = _derive(rsa_secret, kem_secret, fp, wrapped, kem_ct)
    nonce = os.urandom(12)
    ct = AESGCM(key).encrypt(nonce, plain, f"{FORMAT}|{fp}".encode("utf-8"))
    b = lambda x: base64.b64encode(x).decode("ascii")  # noqa: E731
    return {
        "format": FORMAT,
        "alg": ALG,
        "key_fingerprint": fp,
        "wrapped_key": b(wrapped),
        "kem_ciphertext": b(kem_ct),
        "nonce": b(nonce),
        "ciphertext": b(ct),
    }


def decrypt_bytes(envelope: dict, keys: dict) -> bytes:
    if envelope.get("format") != FORMAT or envelope.get("alg") != ALG:
        raise ValueError("not an FFC artifact envelope (format/alg mismatch)")
    if keys.get("mlkem") is None:
        raise ValueError("this key file holds no ML-KEM key")
    fp = fingerprint_v2(keys["rsa"].public_key(), keys["mlkem"].public_key())
    if envelope.get("key_fingerprint") != fp:
        raise ValueError(f"envelope is for {envelope.get('key_fingerprint')}, this key is {fp}")
    b = lambda k: base64.b64decode(envelope[k])  # noqa: E731
    wrapped, kem_ct = b("wrapped_key"), b("kem_ciphertext")
    key = _derive(keys["rsa"].decrypt(wrapped, OAEP), keys["mlkem"].decapsulate(kem_ct), fp, wrapped, kem_ct)
    return AESGCM(key).decrypt(b("nonce"), b("ciphertext"), f"{FORMAT}|{fp}".encode("utf-8"))


def _remove(paths: list[str]) -> None:
    for p in paths:
        for m in glob.glob(p.strip(), recursive=True) if p.strip() else []:
            if os.path.isdir(m):
                shutil.rmtree(m, ignore_errors=True)
            elif os.path.exists(m):
                os.remove(m)


def cmd_encrypt(a) -> int:
    recipient = a.recipient if a.recipient is not None else os.environ.get("FFC_ARTIFACT_PUBLIC_KEY", "")
    paths = list(a.paths)
    if a.paths_file:
        with open(a.paths_file, encoding="utf-8-sig") as fh:
            paths += [ln for ln in fh.read().splitlines() if ln.strip()]
    plain, names = bundle(paths)
    if not names:
        print("no files matched; nothing to encrypt", file=sys.stderr)
        return 0 if a.allow_empty else 3
    env = encrypt_bytes(plain, recipient)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(env, fh)
    if a.remove_plaintext:
        _remove(paths)
    # Counts and the key fingerprint only: file NAMES can carry a client's name.
    print(f"encrypted {len(names)} file(s), {len(plain)} bytes -> {a.out} (key {env['key_fingerprint']})")
    return 0


def safe_extract(tar: tarfile.TarFile, out_dir: str) -> list[str]:
    root = pathlib.Path(out_dir).resolve()
    out: list[str] = []
    for m in tar.getmembers():
        if not m.isfile():
            continue
        dest = (root / m.name).resolve()
        if root != dest and root not in dest.parents:
            raise ValueError(f"refusing a member outside the output folder: {m.name}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tar.extractfile(m) as src, open(dest, "wb") as fh:
            shutil.copyfileobj(src, fh)
        out.append(m.name)
    return out


def cmd_decrypt(a) -> int:
    keys = load_private_key(a.key)
    with open(a.envelope, encoding="utf-8-sig") as fh:
        env = json.load(fh)
    plain = decrypt_bytes(env, keys)
    with tarfile.open(fileobj=io.BytesIO(plain), mode="r:gz") as tar:
        names = safe_extract(tar, a.out_dir)
    print(f"decrypted {len(names)} file(s) into {a.out_dir}", file=sys.stderr)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    k = sub.add_parser("keygen", help="create the key pair (same key file format as 235)")
    k.add_argument("--out", required=True)
    k.add_argument("--bits", type=int, default=4096, choices=[3072, 4096])
    e = sub.add_parser("encrypt", help="bundle files and encrypt them to the recipient")
    e.add_argument("--recipient", help="the `v2.` public line (default: $FFC_ARTIFACT_PUBLIC_KEY)")
    e.add_argument("--out", required=True, help="envelope file to write (.ffcenc)")
    e.add_argument("--paths-file", help="file with one path or glob per line")
    e.add_argument("--remove-plaintext", action="store_true", help="delete the inputs after encrypting")
    e.add_argument("--allow-empty", action="store_true", help="exit 0 when nothing matched")
    e.add_argument("paths", nargs="*")
    d = sub.add_parser("decrypt", help="decrypt an envelope into a folder")
    d.add_argument("--key", required=True, help="private key PEM")
    d.add_argument("--out-dir", required=True)
    d.add_argument("envelope")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "keygen":
            return _t235.keygen(a.out, a.bits)
        if a.cmd == "encrypt":
            return cmd_encrypt(a)
        return cmd_decrypt(a)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
