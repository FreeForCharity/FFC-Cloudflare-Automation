"""Tests for 235 (WHMCS ticket thread read, encrypted) and its decrypt helper.

235 reads full ticket threads in a PUBLIC repo. The claims that carry weight:

  * READ-ONLY, behind an approval: the gated `whmcs-prod` environment with
    `scope: read` on the READ_ALL_FFC_AZURE_* identity; the callee sends only
    read actions.
  * NO PLAINTEXT LEAVES THE JOB: every input arrives through env:, the upload
    step names a fixed path (no input reaches it), and the artifact is the
    encrypted envelope only.
  * POST-QUANTUM: the envelope sits in a PUBLIC log, so its key exchange is
    hybrid (RSA-OAEP + ML-KEM-768, combined with HKDF): a copy taken today
    must not open once RSA alone falls. The job runs where ML-KEM exists
    (ubuntu-latest), the callee refuses RSA-only keys, and the KDF matches the
    pwsh side byte for byte (shared vector with the Pester file).
  * The decrypt helper round-trips an envelope built to the documented format,
    refuses an envelope addressed to a different key, and still reads v1.

The pwsh side (key validation, thread shape, envelope) is covered by Pester in
tests/whmcs-ticket-thread-read.Tests.ps1.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import pathlib
import re
import sys
import tempfile

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_report import harden_report_streams

ROOT = pathlib.Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "235-whmcs-ticket-thread-read.yml"
CALLEE = ROOT / "scripts" / "whmcs-ticket-thread-read.ps1"
HELPER = ROOT / "scripts" / "whmcs-ticket-thread-decrypt.py"
FORMAT = "ffc-whmcs-ticket-threads-v1"
FORMAT_V2 = "ffc-whmcs-ticket-threads-v2"
ALG_V2 = "RSA-OAEP-SHA256+ML-KEM-768+HKDF-SHA256+A256GCM"
# Same fixed inputs and expected key as the Get-HybridContentKey Pester test.
HKDF_VECTOR = "b6596ddfea5cf3d93943afda572dadee05c39e22ccb66bdd74c95245f0ee4341"
PESTER = ROOT / "tests" / "whmcs-ticket-thread-read.Tests.ps1"


def _wf():
    with open(WORKFLOW, encoding="utf-8") as fh:
        return yaml.load(fh, Loader=yaml.BaseLoader)


def _job():
    return _wf()["jobs"]["thread_read"]


def _helper():
    spec = importlib.util.spec_from_file_location("ticket_thread_decrypt", HELPER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _envelope(public_key, plain: bytes) -> dict:
    """Build an envelope exactly as Protect-ThreadPayload does."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    spki = public_key.public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    fp = "SHA256:" + hashlib.sha256(spki).hexdigest()
    key, nonce = os.urandom(32), os.urandom(12)
    ct = AESGCM(key).encrypt(nonce, plain, f"{FORMAT}|{fp}".encode())
    wrapped = public_key.encrypt(
        key, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None)
    )
    b = lambda x: base64.b64encode(x).decode()  # noqa: E731
    return {
        "format": FORMAT,
        "alg": "RSA-OAEP-SHA256+A256GCM",
        "key_fingerprint": fp,
        "wrapped_key": b(wrapped),
        "nonce": b(nonce),
        "tag": b(ct[-16:]),
        "ciphertext": b(ct[:-16]),
    }


def _envelope_v2(rsa_public, kem_public, plain: bytes) -> dict:
    """Build a v2 envelope exactly as Protect-ThreadPayload does (independently
    of the helper, so a shared bug cannot make both sides agree)."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    der = lambda k: k.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)  # noqa: E731
    fp = "SHA256:" + hashlib.sha256(der(rsa_public) + der(kem_public)).hexdigest()
    rsa_secret = os.urandom(32)
    wrapped = rsa_public.encrypt(
        rsa_secret, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None)
    )
    kem_secret, kem_ct = kem_public.encapsulate()
    info = f"{FORMAT_V2}|{fp}".encode() + hashlib.sha256(wrapped + kem_ct).digest()
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=info).derive(rsa_secret + kem_secret)
    nonce = os.urandom(12)
    ct = AESGCM(key).encrypt(nonce, plain, f"{FORMAT_V2}|{fp}".encode())
    b = lambda x: base64.b64encode(x).decode()  # noqa: E731
    return {
        "format": FORMAT_V2,
        "alg": ALG_V2,
        "key_fingerprint": fp,
        "wrapped_key": b(wrapped),
        "kem_ciphertext": b(kem_ct),
        "nonce": b(nonce),
        "tag": b(ct[-16:]),
        "ciphertext": b(ct[:-16]),
    }


def test_gated_lane_and_read_scope():
    """The GATED environment, still on the READ-scoped credential.

    Both halves matter and they pull in opposite directions, which is why one
    test asserts them together. Full ticket TEXT waits for a human approval
    (Clarke, 2026-11-12) -- unlike the ungated subject/count reads -- so the
    environment must be the gated `whmcs-prod`. But gating must NOT be reached
    by promoting the credential: `whmcs-prod` is the lane every WRITE workflow
    uses, and the obvious way to make OIDC work there is to switch to
    `scope: write` on the WR_ALL identity, which would hand a read-only
    workflow a writer PAT. The reader identity instead needs its own federated
    credential for `environment:whmcs-prod` (no other workflow pairs the two --
    222's whmcs-prod job uses WR_ALL), and this test fails if a later edit takes
    the easy route.
    """
    job = _job()
    assert job["environment"] == "whmcs-prod", job["environment"]
    kv = [s for s in job["steps"] if s.get("uses") == "./.github/actions/whmcs-secrets-from-kv"]
    assert len(kv) == 1, kv
    assert kv[0]["with"]["scope"] == "read"
    assert "READ_ALL_FFC_AZURE_KV_CLIENT_ID" in kv[0]["with"]["azure-client-id"]
    assert "READ_ALL_FFC_AZURE_TENANT_ID" in kv[0]["with"]["azure-tenant-id"]


def test_no_write_permissions():
    assert _wf()["permissions"] == {"contents": "read", "id-token": "write"}


def test_inputs_reach_script_only_through_env():
    for step in _job()["steps"]:
        run = step.get("run", "")
        assert "inputs." not in run, f"step {step.get('name')!r} interpolates an input into script text"
    env = [s for s in _job()["steps"] if "run" in s][0]["env"]
    assert env["RECIPIENT_PUBLIC_KEY"] == "${{ inputs.recipient_public_key }}"


def test_run_name_interpolates_no_input():
    # run-name shows in the public run list, unvalidated.
    run_name = _wf()["run-name"]
    assert "${{" not in run_name, run_name


def test_upload_is_fixed_path_encrypted_file_one_day():
    up = [s for s in _job()["steps"] if str(s.get("uses", "")).startswith("actions/upload-artifact")]
    assert len(up) == 1, up
    w = up[0]["with"]
    assert "inputs." not in w["path"], w["path"]
    assert w["path"].endswith("whmcs-ticket-threads.enc.json"), w["path"]
    assert w["retention-days"] == "1", w
    assert w["if-no-files-found"] == "error"


def test_callee_sends_read_actions_only():
    actions = set(re.findall(r"action\s*=\s*'(\w+)'", CALLEE.read_text(encoding="utf-8")))
    assert actions == {"GetTickets", "GetTicket", "GetTicketNotes"}, actions


def test_callee_log_lines_carry_no_thread_fields():
    # The only Write-Host / Write-Output lines in the runner are the count
    # summary and the safe error; neither may reference a thread field.
    text = CALLEE.read_text(encoding="utf-8")
    runner = text.split("if ($MyInvocation.InvocationName -eq '.') { return }", 1)[1]
    for line in runner.splitlines():
        if re.search(r"Write-(Host|Output)", line):
            for field in ("subject", "message", "email", ".name", "replies[", "notes["):
                assert field not in line, line


def test_decrypt_helper_keygen_round_trip_and_wrong_key():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import mlkem, rsa

    helper = _helper()
    with tempfile.TemporaryDirectory() as d:
        pem = pathlib.Path(d) / "k.pem"
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            assert helper.keygen(str(pem), 3072) == 0
        pub_line = out.getvalue().strip()
        assert "PRIVATE" not in pub_line
        assert pub_line.startswith("v2."), pub_line[:10]
        rsa_b64, kem_b64 = pub_line[3:].split(".")
        rsa_pub = serialization.load_der_public_key(base64.b64decode(rsa_b64))
        kem_pub = serialization.load_der_public_key(base64.b64decode(kem_b64))
        assert isinstance(rsa_pub, rsa.RSAPublicKey) and rsa_pub.key_size == 3072
        assert isinstance(kem_pub, mlkem.MLKEM768PublicKey), type(kem_pub)
        if os.name == "posix":
            assert pem.stat().st_mode & 0o777 == 0o600, oct(pem.stat().st_mode)

        doc = {"tickets": [{"tid": "240055", "replies": [{"message": "héllo SENTINEL"}]}]}
        env = _envelope_v2(rsa_pub, kem_pub, json.dumps(doc).encode("utf-8"))
        assert "SENTINEL" not in json.dumps(env)
        keys = helper._load_key(str(pem))
        assert keys["mlkem"] is not None
        assert json.loads(helper.decrypt_envelope(env, keys)) == doc

        # Both halves feed the key: the right RSA key with the wrong ML-KEM key
        # (what an attacker who breaks only RSA would hold) must not decrypt.
        forged = {"rsa": keys["rsa"], "mlkem": mlkem.MLKEM768PrivateKey.generate()}
        try:
            helper.decrypt_envelope(env, forged)
        except ValueError as e:
            assert "envelope is for" in str(e), e
        else:
            raise AssertionError("decrypted with the wrong ML-KEM key")
        # ...and with the fingerprint check bypassed, AES-GCM still refuses it.
        bypass = dict(env, key_fingerprint=helper.fingerprint_v2(keys["rsa"].public_key(), forged["mlkem"].public_key()))
        try:
            helper.decrypt_envelope(bypass, forged)
        except Exception as e:  # cryptography raises InvalidTag
            assert "envelope is for" not in str(e), e
        else:
            raise AssertionError("an envelope opened without its ML-KEM secret")

        with contextlib.redirect_stderr(io.StringIO()):
            assert helper.keygen(str(pem), 3072) == 2, "keygen overwrote an existing key"

        other_rsa = rsa.generate_private_key(public_exponent=65537, key_size=3072)
        env2 = _envelope_v2(other_rsa.public_key(), kem_pub, b"{}")
        try:
            helper.decrypt_envelope(env2, keys)
        except ValueError as e:
            assert "envelope is for" in str(e), e
        else:
            raise AssertionError("decrypted an envelope addressed to another key")


def test_decrypt_helper_still_reads_v1_envelopes():
    # Envelopes from runs before v2 (RSA only) and v1 key files must still open.
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import mlkem, rsa

    helper = _helper()
    priv = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    doc = {"tickets": [{"tid": "1", "replies": [{"message": "SENTINEL"}]}]}
    env = _envelope(priv.public_key(), json.dumps(doc).encode("utf-8"))
    with tempfile.TemporaryDirectory() as d:
        pem = pathlib.Path(d) / "old.pem"
        pem.write_bytes(
            priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        )
        keys = helper._load_key(str(pem))
        assert keys["mlkem"] is None
        assert json.loads(helper.decrypt_envelope(env, keys)) == doc
        v2 = _envelope_v2(priv.public_key(), mlkem.MLKEM768PrivateKey.generate().public_key(), b"{}")
        try:
            helper.decrypt_envelope(v2, keys)
        except ValueError as e:
            assert "ML-KEM key" in str(e), e
        else:
            raise AssertionError("a v1 key file opened a v2 envelope")


def test_hybrid_kdf_matches_the_pwsh_vector():
    helper = _helper()
    got = helper.derive_key_v2(bytes(range(1, 33)), bytes(range(33, 65)), "SHA256:abc", bytes([1, 2, 3]), bytes([4, 5, 6]))
    assert got.hex() == HKDF_VECTOR, got.hex()
    assert HKDF_VECTOR in PESTER.read_text(encoding="utf-8"), "Pester vector drifted from this one"


def test_callee_is_hybrid_post_quantum_and_runs_where_ml_kem_exists():
    text = CALLEE.read_text(encoding="utf-8")
    assert f"$script:ThreadEnvelopeFormat = '{FORMAT_V2}'" in text
    assert f"$script:ThreadEnvelopeAlg = '{ALG_V2}'" in text
    assert "[System.Security.Cryptography.MLKem]::IsSupported" in text
    assert "Refusing to fall back to RSA only" in text
    runner = text.split("if ($MyInvocation.InvocationName -eq '.') { return }", 1)[1]
    assert "Import-RecipientKeyBundle -Text $RecipientPublicKey" in runner
    assert "Import-RecipientPublicKey -Base64 $RecipientPublicKey" not in runner
    # ML-KEM needs OpenSSL 3.5+ on Linux; windows-latest (Server 2025) does not
    # ship it. The job must stay on Linux.
    assert _job()["runs-on"] == "ubuntu-latest", _job()["runs-on"]


def _log_block(env: dict, width: int = 64, prefix: str = "2026-11-20T15:17:12.0000000Z ") -> list[str]:
    """Build the log block exactly as Format-EnvelopeLogBlock does."""
    b64 = base64.b64encode(json.dumps(env, separators=(",", ":")).encode()).decode()
    chunks = [b64[i : i + width] for i in range(0, len(b64), width)]
    sha = hashlib.sha256(b64.encode("ascii")).hexdigest()
    return (
        [f"{prefix}BEGIN-FFC-TICKET-ENVELOPE sha256={sha} chunks={len(chunks)}"]
        + [f"{prefix}FFC-ENV {c}" for c in chunks]
        + [f"{prefix}END-FFC-TICKET-ENVELOPE"]
    )


def test_decrypt_helper_reads_the_envelope_copy_in_a_job_log():
    from cryptography.hazmat.primitives.asymmetric import mlkem, rsa

    helper = _helper()
    priv = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    kem = mlkem.MLKEM768PrivateKey.generate()
    doc = {"tickets": [{"tid": "692991", "replies": [{"message": "SENTINEL"}]}]}
    env = _envelope_v2(priv.public_key(), kem.public_key(), json.dumps(doc).encode("utf-8"))
    keys = {"rsa": priv, "mlkem": kem}
    lines = _log_block(env)
    log = "\n".join(["noise before"] + lines + ["noise after"])
    assert "SENTINEL" not in log
    got = helper.envelope_from_log(log)
    assert json.loads(helper.decrypt_envelope(got, keys)) == doc

    def refused(text: str, why: str):
        try:
            helper.envelope_from_log(text)
        except ValueError as e:
            assert why in str(e), e
        else:
            raise AssertionError(f"accepted a log that should fail: {why}")

    damaged = list(lines)
    last = damaged[2][-1]
    damaged[2] = damaged[2][:-1] + ("A" if last != "A" else "B")
    refused("\n".join(damaged), "SHA-256")
    refused("\n".join(lines[:-1]), "no end marker")
    refused("\n".join(lines[:2] + lines[3:]), "chunks")
    refused("no block here", "no envelope block")
    refused("\n".join(lines + lines), "more than one")


def test_callee_also_logs_the_envelope_and_takes_client_numbers():
    text = CALLEE.read_text(encoding="utf-8")
    assert "Format-EnvelopeLogBlock -Envelope $envelope" in text
    assert "ticketnum = $num" in text
    wf = WORKFLOW.read_text(encoding="utf-8")
    assert "#692991" in wf and "decrypt-log" in wf


TESTS = [
    test_gated_lane_and_read_scope,
    test_no_write_permissions,
    test_inputs_reach_script_only_through_env,
    test_run_name_interpolates_no_input,
    test_upload_is_fixed_path_encrypted_file_one_day,
    test_callee_sends_read_actions_only,
    test_callee_log_lines_carry_no_thread_fields,
    test_decrypt_helper_keygen_round_trip_and_wrong_key,
    test_decrypt_helper_still_reads_v1_envelopes,
    test_hybrid_kdf_matches_the_pwsh_vector,
    test_callee_is_hybrid_post_quantum_and_runs_where_ml_kem_exists,
    test_decrypt_helper_reads_the_envelope_copy_in_a_job_log,
    test_callee_also_logs_the_envelope_and_takes_client_numbers,
]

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
