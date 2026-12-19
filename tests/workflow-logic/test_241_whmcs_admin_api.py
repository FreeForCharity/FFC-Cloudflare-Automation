"""Workflow 241/242 and the FFC Admin API add-on, end to end.

The Python client (scripts/whmcs-admin-api.py) talks over real HTTP to the add-on's
own Endpoint::process path, served by `php -S` from tests/whmcs-addon/fake_endpoint.php
(an in-memory WHMCS stand-in). So the signature format, the dry-run default, the hash
precondition and the plan/apply flow are checked across both languages, not mocked.

Structural checks pin the workflow shape: the plan job holds only the READ key and is
ungated; the WRITE key is minted only inside the whmcs-prod gate, and only when
dry_run is false; 242 shares 227's FTPS concurrency group.

The PHP unit tests for the add-on itself are tests/whmcs-addon/run.php (also run here).
"""

from __future__ import annotations

import contextlib
import importlib.util
import json
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_extract import load_workflow
from wf_report import harden_report_streams

REPO = pathlib.Path(__file__).resolve().parents[2]
CLIENT_PATH = REPO / "scripts" / "whmcs-admin-api.py"
READ_KEY = "r" * 48
WRITE_KEY = "w" * 48


def _client_module():
    spec = importlib.util.spec_from_file_location("whmcs_admin_api", CLIENT_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


CLIENT = _client_module()


@contextlib.contextmanager
def server():
    """Starts php -S on a free port with a fresh in-memory WHMCS; yields the URL."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    tmp = tempfile.mkdtemp()
    env = dict(os.environ)
    env.update({"FFC_TEST_STATE": os.path.join(tmp, "state.bin"),
                "FFC_TEST_READ_KEY": READ_KEY, "FFC_TEST_WRITE_KEY": WRITE_KEY})
    proc = subprocess.Popen(
        ["php", "-S", f"127.0.0.1:{port}", str(REPO / "tests" / "whmcs-addon" / "fake_endpoint.php")],
        cwd=str(REPO), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            with contextlib.suppress(OSError), socket.create_connection(("127.0.0.1", port), 0.1):
                break
            time.sleep(0.05)
        yield f"http://127.0.0.1:{port}/"
    finally:
        proc.terminate()
        proc.wait(5)
        shutil.rmtree(tmp, ignore_errors=True)


def client(url: str, key_id: str = "read"):
    return CLIENT.Client(url, key_id, READ_KEY if key_id == "read" else WRITE_KEY, apim_key="test")


def changes_file(tmpdir: str, changes: list) -> str:
    p = os.path.join(tmpdir, "c.json")
    with open(p, "w", encoding="utf-8") as fh:
        json.dump({"description": "test", "changes": changes}, fh)
    return p


TOS = [{"action": "product.set", "id": 41,
        "set": {"description": '<a href="https://freeforcharity.org/terms-of-service/">Terms</a>'}}]


# ---------------------------------------------------------------- client <-> PHP


def test_php_unit_suite_passes():
    r = subprocess.run(["php", "tests/whmcs-addon/run.php"], cwd=REPO, capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stdout[-1500:] + r.stderr[-500:]
    assert " passed, 0 failed" in r.stdout, r.stdout[-300:]


def test_python_signature_matches_php():
    body = b'{"action":"selftest"}'
    py = CLIENT.sign("k" * 40, "1764945000", "ab" * 16, "write", body)
    php = subprocess.run(
        ["php", "-r", "require 'whmcs/addons/ffc_admin_api/src/Signature.php';"
         " echo FfcAdminApi\\Signature::sign(str_repeat('k', 40), '1764945000', str_repeat('ab', 16), 'write', $argv[1]);",
         body.decode()], cwd=REPO, capture_output=True, text=True, encoding="utf-8")
    assert php.returncode == 0, php.stderr
    assert py == php.stdout.strip(), (py, php.stdout)


def test_selftest_over_http():
    with server() as url:
        r = client(url).call("selftest")
    assert r["result"] == "success" and r["http_status"] == 200, r
    assert r["data"]["schema_problems"] == [], r


def test_wrong_key_is_refused_401():
    with server() as url:
        bad = CLIENT.Client(url, "read", "x" * 48, apim_key="")
        r = bad.call("selftest")
    assert r["http_status"] == 401 and r["error"] == "unauthorized", r


def test_plan_previews_and_writes_nothing():
    with server() as url, tempfile.TemporaryDirectory() as d:
        ok, steps = CLIENT.run_changes(client(url), CLIENT.load_changes(changes_file(d, TOS)), apply=False)
        after = client(url).call("product.get", {"id": 41})
    assert ok, steps
    assert steps[0]["status"] == "previewed", steps
    diff = steps[0]["response"]["data"]["diff"]["description"]
    assert "onlineimpacts.org" in diff["before"] and "freeforcharity.org" in diff["after"], diff
    assert "onlineimpacts.org" in after["data"]["record"]["description"], after


def test_export_reads_bodies_and_writes_nothing():
    with server() as url:
        ok, data = CLIENT.export_templates(client(url), {9})
        after = client(url).call("template.get", {"id": 9})
    assert ok, data
    t = {x["id"]: x for x in data["templates"]}[9]
    assert t["message"] == "<p>Contact Online Impacts</p>" and len(t["sha256"]) == 64, t
    assert after["data"]["sha256"] == t["sha256"], after


def test_export_withholds_discount_codes():
    body = ("<p>Use coupon code <strong>FFC2026FREE</strong> at checkout.</p>"
            "<p>Your code: ffcfree99 (discount applied)</p><p>Use the discount code from this email.</p>"
            "<p>Text Clarke at 520-222-8104.</p>")
    out, n = CLIENT.withhold_codes(body)
    assert "FFC2026FREE" not in out and "ffcfree99" not in out and n >= 2, out
    assert "Use the discount code from this email." in out and "520-222-8104" in out, out


def test_export_withholds_codes_in_links_and_mixed_case():
    body = ('<p>Order here: <a href="https://example.org/cart.php?a=add&pid=39&promocode=Charity2026">cart</a></p>'
            "<p>Enter coupon Charity2026 at checkout, then text 520-222-8104.</p>")
    out, n = CLIENT.withhold_codes(body)
    assert "Charity2026" not in out and n >= 2, out
    assert "pid=39" in out and "520-222-8104" in out, out


def test_export_drops_the_live_hash_when_a_code_is_withheld():
    """The live hash covers the code; next to the masked body it would confirm a guess."""
    class Stub:
        def call(self, action, params=None):
            if action == "template.list":
                return {"result": "success", "data": {"rows": [
                    {"id": 5, "type": "general", "name": "Welcome", "subject": "Coupon FFC2026FREE inside"},
                    {"id": 6, "type": "general", "name": "Plain", "subject": "Hello"}]}}
            body = {5: "<p>Use coupon code FFC2026FREE at checkout.</p>", 6: "<p>Hi</p>"}[params["id"]]
            return {"result": "success", "data": {"sha256": "a" * 64, "record": {
                "custom": "1", "subject": {5: "Coupon FFC2026FREE inside", 6: "Hello"}[params["id"]],
                "message": body}}}
    ok, data = CLIENT.export_templates(Stub(), set())
    t = {x["id"]: x for x in data["templates"]}
    assert ok and "FFC2026FREE" not in json.dumps(data), data
    assert "sha256" not in t[5] and len(t[5]["sha256_masked"]) == 64 and t[5]["codes_withheld"] >= 1, t[5]
    assert t[6]["sha256"] == "a" * 64 and "sha256_masked" not in t[6], t[6]


def test_apply_writes_then_rerun_is_already_applied():
    with server() as url, tempfile.TemporaryDirectory() as d:
        changes = CLIENT.load_changes(changes_file(d, TOS))
        ok, steps = CLIENT.run_changes(client(url, "write"), changes, apply=True)
        after = client(url).call("product.get", {"id": 41})
        audit = client(url).call("audit.list")
        ok2, steps2 = CLIENT.run_changes(client(url, "write"), changes, apply=True)
    assert ok and steps[0]["status"] == "applied", steps
    assert "freeforcharity.org" in after["data"]["record"]["description"], after
    assert audit["data"]["rows"][0]["action"] == "product.set", audit
    assert ok2 and steps2[0]["status"] == "already applied", steps2


def test_revert_from_a_changes_file_restores_the_record():
    with server() as url, tempfile.TemporaryDirectory() as d:
        ok, _ = CLIENT.run_changes(client(url, "write"), CLIENT.load_changes(changes_file(d, TOS)), apply=True)
        audit_id = client(url).call("audit.list")["data"]["rows"][0]["id"]
        revert = [{"action": "revert", "params": {"audit_id": audit_id}}]
        ok2, steps = CLIENT.run_changes(client(url, "write"), CLIENT.load_changes(changes_file(d, revert)), apply=True)
        after = client(url).call("product.get", {"id": 41})
    assert ok and ok2 and steps[0]["status"] == "applied", steps
    assert "onlineimpacts.org" in after["data"]["record"]["description"], after


def test_read_key_cannot_apply():
    with server() as url, tempfile.TemporaryDirectory() as d:
        ok, steps = CLIENT.run_changes(client(url, "read"), CLIENT.load_changes(changes_file(d, TOS)), apply=True)
        after = client(url).call("product.get", {"id": 41})
    assert not ok and steps[0]["status"] == "failed" and "forbidden" in steps[0]["error"], steps
    assert "onlineimpacts.org" in after["data"]["record"]["description"], after


def test_pinned_hash_from_an_old_plan_stops_apply():
    pinned = [dict(TOS[0], expected_sha256="0" * 64)]
    with server() as url, tempfile.TemporaryDirectory() as d:
        ok, steps = CLIENT.run_changes(client(url, "write"), CLIENT.load_changes(changes_file(d, pinned)), apply=True)
    assert not ok and "changed since the plan" in steps[0]["error"], steps


def test_apply_stops_at_the_first_error():
    bad_then_good = [{"action": "customfield.set", "id": 390, "set": {"showinvoice": False}}] + TOS
    with server() as url, tempfile.TemporaryDirectory() as d:
        ok, steps = CLIENT.run_changes(client(url, "write"), CLIENT.load_changes(changes_file(d, bad_then_good)), apply=True)
        after = client(url).call("product.get", {"id": 41})
    assert not ok and len(steps) == 1 and "policy" in steps[0]["error"], steps
    assert "onlineimpacts.org" in after["data"]["record"]["description"], after


def test_client_sends_its_own_user_agent():
    # Cloudflare answers urllib's default User-Agent with error 1010 (403) before WHMCS sees it.
    seen = {}

    def fake(url, body, headers):
        seen.update(headers)
        return 200, {"result": "success"}

    c = CLIENT.Client("https://example.invalid/", "read", READ_KEY, apim_key="k", transport=fake)
    c.call("selftest")
    ua = seen.get("User-Agent", "")
    assert ua.startswith("FFC-Admin-API-Client/") and "urllib" not in ua.lower(), seen


def test_file_values_must_live_under_whmcs():
    try:
        CLIENT.resolve_values({"message_file": "../../etc/passwd"})
    except ValueError as e:
        assert "not inside whmcs/" in str(e)
    else:
        raise AssertionError("a path outside whmcs/ was accepted")
    got = CLIENT.resolve_values({"message_file": "whmcs/email-templates/README.md", "subject": "s"})
    assert set(got) == {"message", "subject"} and len(got["message"]) > 0, got


def test_changes_file_rejects_unknown_actions():
    with tempfile.TemporaryDirectory() as d:
        try:
            CLIENT.load_changes(changes_file(d, [{"action": "tblclients.delete"}]))
        except ValueError as e:
            assert "unsupported action" in str(e)
        else:
            raise AssertionError("an unknown action was accepted")


# ---------------------------------------------------------------- workflow shape


def _on(wf: dict) -> dict:
    # PyYAML (YAML 1.1) reads the bare key `on` as the boolean True.
    return wf.get("on", wf.get(True))


def _jobs(name: str) -> dict:
    return load_workflow(name)["jobs"]


def test_241_plan_job_is_read_only_and_ungated():
    plan = _jobs("241-whmcs-admin-api.yml")["plan"]
    assert plan["environment"] == "whmcs-prod-read", plan["environment"]
    text = json.dumps(plan)
    assert "wr-all-" not in text, "the plan job must never load a writer secret"
    kv = [s for s in plan["steps"] if "whmcs-secrets-from-kv" in str(s.get("uses", ""))]
    assert kv and kv[0]["with"]["scope"] == "read", kv
    assert "read-all-ffc-whmcs-adminapi-read-key" in text


def test_241_write_key_only_inside_the_gate_and_only_live():
    apply = _jobs("241-whmcs-admin-api.yml")["apply"]
    assert apply["environment"] == "whmcs-prod", apply["environment"]
    cond = apply["if"].replace(" ", "")
    assert "inputs.mode=='apply'" in cond and "inputs.dry_run!=true" in cond, apply["if"]
    assert apply["needs"] == "plan", "apply must run after the plan job shows the diff"
    assert "wr-all-ffc-whmcs-adminapi-write-key" in json.dumps(apply)


def test_241_dry_run_defaults_true():
    inputs = _on(load_workflow("241-whmcs-admin-api.yml"))["workflow_dispatch"]["inputs"]
    assert inputs["dry_run"]["default"] is True and inputs["dry_run"]["type"] == "boolean", inputs["dry_run"]


def test_242_shares_the_227_ftps_group_and_defaults_to_verify():
    wf = load_workflow("242-whmcs-admin-api-deploy.yml")
    hooks = load_workflow("227-whmcs-hooks-deploy.yml")
    assert wf["concurrency"]["group"] == hooks["name"], (wf["concurrency"], hooks["name"])
    assert _on(wf)["workflow_dispatch"]["inputs"]["mode"]["default"] == "verify"
    assert wf["jobs"]["deploy_addon"]["environment"] == "whmcs-prod"


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
# The client-only and workflow-shape cases need no PHP; the HTTP and suite cases do.
NEEDS_PHP = {
    "test_php_unit_suite_passes",
    "test_python_signature_matches_php",
    "test_selftest_over_http",
    "test_wrong_key_is_refused_401",
    "test_plan_previews_and_writes_nothing",
    "test_apply_writes_then_rerun_is_already_applied",
    "test_read_key_cannot_apply",
    "test_pinned_hash_from_an_old_plan_stops_apply",
    "test_apply_stops_at_the_first_error",
    "test_revert_from_a_changes_file_restores_the_record",
    "test_export_reads_bodies_and_writes_nothing",
}

if __name__ == "__main__":
    harden_report_streams()
    have_php = shutil.which("php") is not None
    failures = 0
    for t in TESTS:
        if t.__name__ in NEEDS_PHP and not have_php:
            print(f"  SKIP {t.__name__} (php not installed; ubuntu-latest has it)")
            continue
        try:
            t()
            print(f"  PASS {t.__name__}")
        except AssertionError as e:
            failures += 1
            print(f"  FAIL {t.__name__}: {str(e)[:400]}")
    sys.exit(1 if failures else 0)
