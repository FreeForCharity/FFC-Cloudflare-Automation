#!/usr/bin/env python3
"""Seal, inspect and open a workflow 246 reply batch, so reply text never reaches a public log.

This repo is PUBLIC. A workflow_dispatch input is printed in the job log (every step
lists its env), so a plain `replies_json` input published every reply, and the plan
summary repeated it. Now the batch travels only as an envelope sealed to the 246
batch key, the same hybrid scheme as 235 (RSA-OAEP-SHA256 + ML-KEM-768, HKDF-SHA256,
AES-256-GCM), under its own format name:

    # the agent, after the approver has read every reply in chat:
    python3 scripts/whmcs_reply_batch_seal.py seal replies.json
      -> {"replies_sealed": "...", "batch_count": N, "batch_sha256": "..."}
    # dispatch 246 with those three inputs.

    # plan job (no key, no WHMCS credential): checks the envelope is for the
    # committed key and matches the count and fingerprint; publishes only those.
    python3 scripts/whmcs_reply_batch_seal.py inspect --summary "$GITHUB_STEP_SUMMARY"

    # send job (whmcs-prod gate): opens it with the private key from Key Vault,
    # re-checks the fingerprint and count, validates every entry, writes the plan.
    python3 scripts/whmcs_reply_batch_seal.py open --key key.pem --plan-out plan.json

The fingerprint (batch_sha256) is SHA-256 over a random 16-byte salt followed by the
exact JSON bytes the approver was shown. The salt travels only inside the sealed
envelope, so the public fingerprint can't be used to confirm a guessed reply text. The count, fingerprint and key are bound into the AES-GCM associated
data, so a changed batch, count or key fails to open. The approver checks that the
fingerprint in the run summary matches the one they were given in chat.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import importlib.util
import json
import os
import pathlib
import sys

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import mlkem
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

HERE = pathlib.Path(__file__).resolve().parent
PUBLIC_KEY_FILE = HERE.parent / "config" / "whmcs-reply-batch-public-key.txt"
FORMAT = "ffc-whmcs-reply-batch-v1"
SALT_LEN = 16


def _load(name: str, file: str):
    spec = importlib.util.spec_from_file_location(name, HERE / file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


crypto = _load("whmcs_ticket_thread_decrypt", "whmcs-ticket-thread-decrypt.py")
batch = _load("whmcs_ticket_reply_batch", "whmcs_ticket_reply_batch.py")
ALG = crypto.ALG_V2


class SealError(Exception):
    pass


def parse_public_line(line: str):
    line = line.strip()
    if not line.startswith(crypto.V2_PREFIX):
        raise SealError("public key must be a `v2.<rsa spki>.<ml-kem spki>` line (keygen in whmcs-ticket-thread-decrypt.py)")
    rsa_b64, kem_b64 = line[len(crypto.V2_PREFIX):].split(".")
    rsa_pub = serialization.load_der_public_key(base64.b64decode(rsa_b64))
    kem_pub = serialization.load_der_public_key(base64.b64decode(kem_b64))
    return rsa_pub, kem_pub


def committed_public_line(path: pathlib.Path = PUBLIC_KEY_FILE) -> str:
    lines = [l.strip() for l in path.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]
    if not lines:
        raise SealError(f"{path.name} holds no key yet: the 246 batch key has not been set up")
    return lines[0]


def _aad(fp: str, count: int, sha: str) -> bytes:
    return f"{FORMAT}|{fp}|{count}|{sha}".encode("utf-8")


def _content_key(rsa_secret: bytes, kem_secret: bytes, fp: str, wrapped: bytes, kem_ct: bytes) -> bytes:
    info = f"{FORMAT}|{fp}".encode("utf-8") + hashlib.sha256(wrapped + kem_ct).digest()
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=info).derive(rsa_secret + kem_secret)


def seal(plain: bytes, public_line: str) -> dict:
    plan = batch.build_plan(plain.decode("utf-8"))  # refuse a bad batch before sealing it
    rsa_pub, kem_pub = parse_public_line(public_line)
    fp = crypto.fingerprint_v2(rsa_pub, kem_pub)
    salt = os.urandom(SALT_LEN)
    sha = hashlib.sha256(salt + plain).hexdigest()
    rsa_secret = os.urandom(32)
    wrapped = rsa_pub.encrypt(rsa_secret, crypto.OAEP)
    kem_secret, kem_ct = kem_pub.encapsulate()
    key = _content_key(rsa_secret, kem_secret, fp, wrapped, kem_ct)
    nonce = os.urandom(12)
    ct = AESGCM(key).encrypt(nonce, salt + plain, _aad(fp, len(plan), sha))
    b = lambda x: base64.b64encode(x).decode("ascii")  # noqa: E731
    env = {"format": FORMAT, "alg": ALG, "key_fingerprint": fp, "count": len(plan), "sha256": sha,
           "wrapped_key": b(wrapped), "kem_ciphertext": b(kem_ct), "nonce": b(nonce), "ciphertext": b(ct)}
    sealed = base64.b64encode(json.dumps(env, separators=(",", ":")).encode("utf-8")).decode("ascii")
    return {"replies_sealed": sealed, "batch_count": len(plan), "batch_sha256": sha}


def _envelope(sealed: str) -> dict:
    try:
        env = json.loads(base64.b64decode(sealed.strip(), validate=True))
    except Exception as exc:  # noqa: BLE001
        raise SealError("replies_sealed is not a sealed batch (output of `seal`)") from exc
    if not isinstance(env, dict) or env.get("format") != FORMAT or env.get("alg") != ALG:
        raise SealError("replies_sealed is not a 246 batch envelope")
    return env


def inspect(sealed: str, count: str, sha: str, public_line: str) -> dict:
    env = _envelope(sealed)
    fp = crypto.fingerprint_v2(*parse_public_line(public_line))
    if env.get("key_fingerprint") != fp:
        raise SealError("the batch is sealed to a different key than the committed 246 batch key")
    if str(env.get("count")) != str(count).strip() or env.get("sha256") != sha.strip().lower():
        raise SealError("batch_count or batch_sha256 does not match the sealed batch")
    return {"count": env["count"], "sha256": env["sha256"], "key_fingerprint": fp}


def open_sealed(sealed: str, count: str, sha: str, keys: dict) -> list[dict]:
    env = _envelope(sealed)
    fp = crypto.fingerprint_v2(keys["rsa"].public_key(), keys["mlkem"].public_key())
    if env.get("key_fingerprint") != fp:
        raise SealError("the batch is sealed to a different key than the one in Key Vault")
    if str(env.get("count")) != str(count).strip() or env.get("sha256") != sha.strip().lower():
        raise SealError("batch_count or batch_sha256 does not match the sealed batch")
    b = lambda k: base64.b64decode(env[k])  # noqa: E731
    wrapped, kem_ct = b("wrapped_key"), b("kem_ciphertext")
    key = _content_key(keys["rsa"].decrypt(wrapped, crypto.OAEP), keys["mlkem"].decapsulate(kem_ct), fp, wrapped, kem_ct)
    try:
        salted = AESGCM(key).decrypt(b("nonce"), b("ciphertext"), _aad(fp, int(env["count"]), env["sha256"]))
    except Exception as exc:  # noqa: BLE001
        raise SealError("the sealed batch failed its integrity check") from exc
    if len(salted) <= SALT_LEN or hashlib.sha256(salted).hexdigest() != env["sha256"]:
        raise SealError("the opened batch does not match its fingerprint")
    plain = salted[SALT_LEN:]
    plan = batch.build_plan(plain.decode("utf-8"))
    if len(plan) != int(env["count"]):
        raise SealError("the opened batch holds a different number of entries than sealed")
    return plan


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("seal")
    s.add_argument("replies", help="JSON file: the batch exactly as the approver read it")
    s.add_argument("--public-key-file", default=str(PUBLIC_KEY_FILE))
    i = sub.add_parser("inspect")
    i.add_argument("--summary")
    o = sub.add_parser("open")
    o.add_argument("--key", required=True, help="the 246 batch private key PEM (from Key Vault)")
    o.add_argument("--plan-out", required=True)
    a = ap.parse_args(argv)
    sealed = os.environ.get("REPLIES_SEALED", "")
    count, sha = os.environ.get("BATCH_COUNT", ""), os.environ.get("BATCH_SHA256", "")
    try:
        if a.cmd == "seal":
            out = seal(pathlib.Path(a.replies).read_bytes(), committed_public_line(pathlib.Path(a.public_key_file)))
            print(json.dumps(out))
        elif a.cmd == "inspect":
            info = inspect(sealed, count, sha, committed_public_line())
            print(f"sealed batch: {info['count']} entr{'y' if info['count'] == 1 else 'ies'}, fingerprint {info['sha256']}")
            if a.summary:
                with open(a.summary, "a", encoding="utf-8", newline="\n") as fh:
                    fh.write(f"### Sealed reply batch\n\n- Entries: {info['count']}\n- Fingerprint (SHA-256): `{info['sha256']}`\n"
                             f"- Sealed to key: `{info['key_fingerprint']}`\n\nThe reply text is not shown here on purpose. "
                             "Approve only if this fingerprint matches the one you were given with the replies you read.\n")
        else:
            plan = open_sealed(sealed, count, sha, crypto._load_key(a.key))
            with open(a.plan_out, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(plan, fh, ensure_ascii=False)
            print(f"opened {len(plan)} entr{'y' if len(plan) == 1 else 'ies'}; fingerprint verified")
    except (SealError, batch.PlanError, ValueError) as exc:
        print(f"::error::{exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
