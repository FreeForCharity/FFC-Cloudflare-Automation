#!/usr/bin/env python3
"""Key generation and decryption for workflow 235 (WHMCS ticket thread read).

235 reads full ticket threads but this repo is public, so it emits them only as
an envelope encrypted to a key the requester holds. The ciphertext sits in a
PUBLIC run log, where anyone can copy it and keep it, so the key exchange is
hybrid post-quantum (format v2): the AES-256-GCM key is derived with HKDF-SHA256
from TWO secrets, one wrapped with RSA-OAEP-SHA256 and one from ML-KEM-768
(FIPS 203). Reading a copy later needs BOTH broken, so a future quantum computer
that breaks RSA alone gets nothing. v1 envelopes (RSA only) still decrypt.
This is the requester's half:

    # once per session: make a key pair (RSA + ML-KEM in one PEM file); pass
    # the printed `v2.` line as 235's `recipient_public_key` input. The private
    # key never leaves here.
    python3 scripts/whmcs-ticket-thread-decrypt.py keygen --out /path/private.pem

    # after the run: download the artifact, then
    python3 scripts/whmcs-ticket-thread-decrypt.py decrypt --key /path/private.pem \
        whmcs-ticket-threads.enc.json > threads.json

    # or, where artifacts cannot be downloaded (cloud sessions), from the
    # job log, which carries the same ciphertext between markers:
    python3 scripts/whmcs-ticket-thread-decrypt.py decrypt-log --key /path/private.pem \
        job.log > threads.json

Keep private.pem and the decrypted output OUT of any repository: they hold
client PII. Needs the `cryptography` package with ML-KEM support (`asymmetric.mlkem`).
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import sys

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import mlkem, padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

FORMAT = "ffc-whmcs-ticket-threads-v1"
ALG = "RSA-OAEP-SHA256+A256GCM"
FORMAT_V2 = "ffc-whmcs-ticket-threads-v2"
ALG_V2 = "RSA-OAEP-SHA256+ML-KEM-768+HKDF-SHA256+A256GCM"
V2_PREFIX = "v2."
OAEP = padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None)


def _spki(public_key) -> bytes:
    return public_key.public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )


def fingerprint_v2(rsa_public, mlkem_public) -> str:
    """SHA-256 over the RSA SPKI followed by the ML-KEM SPKI (Get-RecipientBundleFingerprint)."""
    return "SHA256:" + hashlib.sha256(_spki(rsa_public) + _spki(mlkem_public)).hexdigest()


def derive_key_v2(rsa_secret: bytes, kem_secret: bytes, fp: str, wrapped: bytes, kem_ct: bytes) -> bytes:
    """The content key: HKDF-SHA256 over BOTH secrets, bound to the key and both ciphertexts.

    Must match Get-HybridContentKey in whmcs-ticket-thread-read.ps1 byte for byte.
    """
    info = f"{FORMAT_V2}|{fp}".encode("utf-8") + hashlib.sha256(wrapped + kem_ct).digest()
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=info).derive(rsa_secret + kem_secret)


def fingerprint(public_key) -> str:
    spki = public_key.public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return "SHA256:" + hashlib.sha256(spki).hexdigest()


def keygen(out: str, bits: int) -> int:
    """Write an RSA key and an ML-KEM-768 key to ONE PEM file (two PKCS#8 blocks)
    and print the `v2.<rsa spki>.<ml-kem spki>` line 235 takes."""
    if os.path.exists(out):
        print(f"refusing to overwrite {out}", file=sys.stderr)
        return 2
    rsa_key = rsa.generate_private_key(public_exponent=65537, key_size=bits)
    kem_key = mlkem.MLKEM768PrivateKey.generate()
    pem = b"".join(
        k.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        for k in (rsa_key, kem_key)
    )
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(pem)
    fp = fingerprint_v2(rsa_key.public_key(), kem_key.public_key())
    print(f"# private keys written to {out} (mode 600); fingerprint {fp}", file=sys.stderr)
    b64 = lambda k: base64.b64encode(_spki(k.public_key())).decode("ascii")  # noqa: E731
    print(f"{V2_PREFIX}{b64(rsa_key)}.{b64(kem_key)}")
    return 0


def decrypt_envelope(envelope: dict, keys) -> bytes:
    """Decrypt a v1 or v2 envelope. `keys` is what _load_key returns (or, for
    v1 only, a bare RSA private key)."""
    if not isinstance(keys, dict):
        keys = {"rsa": keys, "mlkem": None}
    b = lambda k: base64.b64decode(envelope[k])  # noqa: E731
    fmt, alg = envelope.get("format"), envelope.get("alg")
    if fmt == FORMAT and alg == ALG:
        fp = fingerprint(keys["rsa"].public_key())
        if envelope.get("key_fingerprint") != fp:
            raise ValueError(f"envelope is for {envelope.get('key_fingerprint')}, this key is {fp}")
        content_key = keys["rsa"].decrypt(b("wrapped_key"), OAEP)
        aad = f"{FORMAT}|{fp}".encode("utf-8")
        return AESGCM(content_key).decrypt(b("nonce"), b("ciphertext") + b("tag"), aad)
    if fmt == FORMAT_V2 and alg == ALG_V2:
        if keys.get("mlkem") is None:
            raise ValueError("v2 envelope needs the ML-KEM key; this key file holds RSA only")
        fp = fingerprint_v2(keys["rsa"].public_key(), keys["mlkem"].public_key())
        if envelope.get("key_fingerprint") != fp:
            raise ValueError(f"envelope is for {envelope.get('key_fingerprint')}, this key is {fp}")
        wrapped, kem_ct = b("wrapped_key"), b("kem_ciphertext")
        rsa_secret = keys["rsa"].decrypt(wrapped, OAEP)
        kem_secret = keys["mlkem"].decapsulate(kem_ct)
        content_key = derive_key_v2(rsa_secret, kem_secret, fp, wrapped, kem_ct)
        aad = f"{FORMAT_V2}|{fp}".encode("utf-8")
        return AESGCM(content_key).decrypt(b("nonce"), b("ciphertext") + b("tag"), aad)
    raise ValueError("not a 235 envelope (format/alg mismatch)")


BEGIN_MARK = "BEGIN-FFC-TICKET-ENVELOPE"
CHUNK_MARK = "FFC-ENV "
END_MARK = "END-FFC-TICKET-ENVELOPE"


def envelope_from_log(text: str) -> dict:
    """Rebuild the envelope from 235's job log (Format-EnvelopeLogBlock).

    Each log line may carry a runner timestamp prefix, so markers are found
    anywhere in the line. The base64 is checked against the logged SHA-256
    and the chunk count before anything is decoded: a truncated or masked
    copy is refused rather than decrypted wrong.
    """
    sha = count = None
    chunks: list[str] = []
    inside = False
    for line in text.splitlines():
        if BEGIN_MARK in line:
            if inside or sha is not None:
                raise ValueError("log holds more than one envelope block")
            rest = line.split(BEGIN_MARK, 1)[1].split()
            fields = dict(f.split("=", 1) for f in rest if "=" in f)
            sha, count, inside = fields.get("sha256"), int(fields.get("chunks", "-1")), True
        elif END_MARK in line and inside:
            inside = False
        elif inside and CHUNK_MARK in line:
            chunks.append(line.split(CHUNK_MARK, 1)[1].strip())
    if sha is None:
        raise ValueError("no envelope block in this log")
    if inside:
        raise ValueError("envelope block has no end marker (log truncated?)")
    if len(chunks) != count:
        raise ValueError(f"envelope block has {len(chunks)} chunks, header says {count}")
    b64 = "".join(chunks)
    if hashlib.sha256(b64.encode("ascii")).hexdigest() != sha:
        raise ValueError("envelope block fails its SHA-256 check (masked or damaged log)")
    return json.loads(base64.b64decode(b64).decode("utf-8-sig"))


_PEM_BLOCK = re.compile(rb"-----BEGIN PRIVATE KEY-----.+?-----END PRIVATE KEY-----", re.S)


def _load_key(key_path: str) -> dict:
    """{"rsa": ..., "mlkem": ... or None}. A v1 key file holds one RSA block;
    a v2 file from `keygen` holds an RSA block and an ML-KEM-768 block."""
    with open(key_path, "rb") as fh:
        data = fh.read()
    blocks = _PEM_BLOCK.findall(data) or [data]
    keys: dict = {"rsa": None, "mlkem": None}
    for block in blocks:
        k = serialization.load_pem_private_key(block, password=None)
        if isinstance(k, rsa.RSAPrivateKey):
            keys["rsa"] = k
        elif isinstance(k, mlkem.MLKEM768PrivateKey):
            keys["mlkem"] = k
    if keys["rsa"] is None:
        raise ValueError(f"{key_path} holds no RSA private key")
    return keys


def decrypt_log(key_path: str, log_path: str) -> int:
    private_key = _load_key(key_path)
    with open(log_path, encoding="utf-8-sig", errors="replace") as fh:
        envelope = envelope_from_log(fh.read())
    return _emit(decrypt_envelope(envelope, private_key))


def decrypt(key_path: str, env_path: str) -> int:
    private_key = _load_key(key_path)
    with open(env_path, encoding="utf-8-sig") as fh:
        envelope = json.load(fh)
    return _emit(decrypt_envelope(envelope, private_key))


def _emit(plain: bytes) -> int:
    doc = json.loads(plain.decode("utf-8-sig"))
    sys.stdout.reconfigure(encoding="utf-8")
    json.dump(doc, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    k = sub.add_parser("keygen", help="create a key pair (RSA + ML-KEM-768); print the v2 line for 235's input")
    k.add_argument("--out", required=True, help="where to write the private key (PEM, mode 600)")
    k.add_argument("--bits", type=int, default=4096, choices=[3072, 4096])
    d = sub.add_parser("decrypt", help="decrypt a 235 envelope to JSON on stdout")
    d.add_argument("--key", required=True, help="private key PEM from `keygen`")
    d.add_argument("envelope", help="whmcs-ticket-threads.enc.json from the run's artifact")
    g = sub.add_parser("decrypt-log", help="decrypt the envelope copy in 235's job log")
    g.add_argument("--key", required=True, help="private key PEM from `keygen`")
    g.add_argument("log", help="the thread_read job's log text")
    a = ap.parse_args(argv)
    if a.cmd == "keygen":
        return keygen(a.out, a.bits)
    if a.cmd == "decrypt-log":
        return decrypt_log(a.key, a.log)
    return decrypt(a.key, a.envelope)


if __name__ == "__main__":
    sys.exit(main())
