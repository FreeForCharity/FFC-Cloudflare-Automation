#!/usr/bin/env python3
"""Client for the FFC Admin API WHMCS add-on (whmcs/addons/ffc_admin_api).

Signs each request with HMAC-SHA256 and sends it through APIM. Standard library only.

Environment:
  WHMCS_ADMIN_API_URL          default https://apim-ffc-gateway-prod.azure-api.net/whmcs/ffc-admin
  WHMCS_APIM_SUBSCRIPTION_KEY  APIM subscription key (whmcs-ops), from whmcs-secrets-from-kv
  FFC_ADMIN_API_KEY_ID         "read" or "write"
  FFC_ADMIN_API_KEY            the matching signing key, from Key Vault
  GITHUB_RUN_URL               optional; recorded in the add-on's audit table

Commands:
  call ACTION [--params JSON] [--apply]   one raw action (reads, or a single write)
  plan CHANGES_FILE                       read live state and preview every change (no writes)
  apply CHANGES_FILE                      re-read, then write every change; stops at the first error
  export-templates [--ids 7,16]           read-only: every email template's name, subject and hash,
                                          plus the full body of FFC-custom, support and listed ones

A changes file lives under whmcs/admin-api/changes/ and looks like:

  {
    "description": "Point the 1 Day Site ToS link at freeforcharity.org",
    "changes": [
      {"action": "product.set", "id": 41, "set": {"description_file": "whmcs/admin-api/text/pid41.html"}},
      {"action": "customfield.set", "id": 390, "set": {"description": "Only if you want ..."}},
      {"action": "customfield.add", "params": {"type": "product", "relid": 33, "fieldtype": "text",
                                               "fieldname": "GitHub username"}}
    ]
  }

A "<column>_file" key reads that column's value from a file in this repository (under whmcs/).
A change may pin "expected_sha256" (from a plan) so apply refuses if the record moved since.
Output is one JSON document on stdout; the exit code is 0 only if every step succeeded.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import pathlib
import re
import secrets
import sys
import time
import urllib.error
import urllib.request
from typing import Any, Callable

DEFAULT_URL = "https://apim-ffc-gateway-prod.azure-api.net/whmcs/ffc-admin"
REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SET_ACTIONS = {"template.set", "product.set", "productgroup.set", "customfield.set"}
GET_FOR = {
    "template.set": "template.get",
    "product.set": "product.get",
    "productgroup.set": "productgroup.get",
    "customfield.set": "customfield.get",
}

Transport = Callable[[str, bytes, dict], "tuple[int, dict]"]


def sign(key: str, timestamp: str, nonce: str, key_id: str, body: bytes) -> str:
    """Must match FfcAdminApi\\Signature::sign in the add-on."""
    msg = "\n".join([timestamp, nonce, key_id, hashlib.sha256(body).hexdigest()])
    return hmac.new(key.encode(), msg.encode(), hashlib.sha256).hexdigest()


USER_AGENT = "FFC-Admin-API-Client/1.0 (+https://github.com/FreeForCharity/FFC-Cloudflare-Automation)"


def http_transport(url: str, body: bytes, headers: dict) -> "tuple[int, dict]":
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            status, raw = resp.status, resp.read()
    except urllib.error.HTTPError as e:
        status, raw = e.code, e.read()
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        data = {"result": "error", "error": "not_json", "message": raw[:300].decode("utf-8", "replace")}
    if not isinstance(data, dict):
        data = {"result": "error", "error": "not_json", "message": "response was not a JSON object"}
    return status, data


class Client:
    def __init__(self, url: str, key_id: str, key: str, apim_key: str, run_url: str = "",
                 transport: Transport = http_transport):
        if key_id not in ("read", "write"):
            raise SystemExit("FFC_ADMIN_API_KEY_ID must be 'read' or 'write'")
        if len(key) < 32:
            raise SystemExit("FFC_ADMIN_API_KEY is missing or shorter than 32 characters")
        self.url, self.key_id, self.key, self.apim_key = url, key_id, key, apim_key
        self.run_url, self.transport = run_url, transport

    def call(self, action: str, params: dict | None = None, dry_run: bool = True) -> dict:
        payload: dict[str, Any] = {"action": action, "params": params or {}, "dry_run": dry_run}
        if self.run_url:
            payload["run_url"] = self.run_url
        body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        ts, nonce = str(int(time.time())), secrets.token_hex(16)
        headers = {
            # Cloudflare's Browser Integrity Check refuses urllib's default "Python-urllib/x.y"
            # with error 1010 before the request reaches WHMCS (seen on the first live selftest).
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json",
            "X-FFC-Key-Id": self.key_id,
            "X-FFC-Timestamp": ts,
            "X-FFC-Nonce": nonce,
            "X-FFC-Signature": sign(self.key, ts, nonce, self.key_id, body),
        }
        if self.apim_key:
            headers["Ocp-Apim-Subscription-Key"] = self.apim_key
        status, data = self.transport(self.url, body, headers)
        data.setdefault("result", "error")
        data["http_status"] = status
        return data


def resolve_values(values: dict, base: pathlib.Path = REPO_ROOT) -> dict:
    """Expands "<col>_file" keys into file contents, refusing paths outside whmcs/."""
    out: dict[str, Any] = {}
    allowed = (base / "whmcs").resolve()
    for k, v in values.items():
        if k.endswith("_file"):
            path = (base / str(v)).resolve()
            if allowed not in path.parents:
                raise ValueError(f"{k}: {v} is not inside whmcs/")
            out[k[: -len("_file")]] = path.read_text(encoding="utf-8")
        else:
            out[k] = v
    return out


def load_changes(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    changes = doc.get("changes") if isinstance(doc, dict) else None
    if not isinstance(changes, list) or not changes:
        raise ValueError("changes file needs a non-empty 'changes' list")
    for i, c in enumerate(changes):
        if not isinstance(c, dict) or c.get("action") not in SET_ACTIONS | {"customfield.add", "revert"}:
            raise ValueError(f"change {i}: unsupported action {c.get('action') if isinstance(c, dict) else c!r}")
    return changes


def run_changes(client: Client, changes: list[dict], apply: bool) -> "tuple[bool, list[dict]]":
    """Plan (apply=False) or apply each change. Returns (all ok, per-step results)."""
    results: list[dict] = []
    ok = True
    for i, c in enumerate(changes):
        action = c["action"]
        step: dict[str, Any] = {"step": i, "action": action}
        try:
            if action in SET_ACTIONS:
                rid = int(c["id"])
                current = client.call(GET_FOR[action], {"id": rid})
                if current["result"] != "success":
                    raise RuntimeError(f"read failed: {current.get('error')}: {current.get('message')}")
                live_hash = current["data"]["sha256"]
                pinned = c.get("expected_sha256")
                if pinned and pinned != live_hash:
                    raise RuntimeError(f"record {rid} changed since the plan (pinned {pinned[:12]}, live {live_hash[:12]})")
                params = {"id": rid, "expected_sha256": live_hash, **resolve_values(c.get("set") or {})}
            elif action == "customfield.add":
                params = resolve_values(c.get("params") or {})
            else:  # revert: the server needs the target's live hash, exactly as for *.set
                params = dict(c.get("params") or {})
                audit = client.call("audit.get", {"id": int(params.get("audit_id", 0))})
                if audit["result"] != "success":
                    raise RuntimeError(f"audit read failed: {audit.get('error')}: {audit.get('message')}")
                row = audit["data"]["row"]
                current = client.call(f"{row['target']}.get", {"id": int(row["target_id"])})
                if current["result"] != "success":
                    raise RuntimeError(f"read failed: {current.get('error')}: {current.get('message')}")
                live_hash = current["data"]["sha256"]
                pinned = c.get("expected_sha256")
                if pinned and pinned != live_hash:
                    raise RuntimeError(f"record changed since the plan (pinned {pinned[:12]}, live {live_hash[:12]})")
                params["expected_sha256"] = live_hash
            resp = client.call(action, params, dry_run=not apply)
            step["response"] = resp
            if resp["result"] != "success":
                # Already-applied changes are not a failure on re-run.
                if resp.get("error") == "no_change":
                    step["status"] = "already applied"
                    results.append(step)
                    continue
                raise RuntimeError(f"{resp.get('error')}: {resp.get('message')}")
            step["status"] = "applied" if apply else "previewed"
        except Exception as e:  # noqa: BLE001 - report every failure kind the same way
            step["status"] = "failed"
            step["error"] = str(e)
            ok = False
            results.append(step)
            if apply:
                break
            continue
        results.append(step)
    return ok, results


# Words that mark a sentence as carrying the onboarding discount code. The code may be in
# this public repo but must never be published elsewhere (whmcs/email-templates/README.md),
# so the export withholds any code-like token in such a sentence instead of printing it.
CODE_CONTEXT = re.compile(r"coupon|promo|discount", re.I)
CODE_TOKEN = re.compile(r"\b(?=[A-Z0-9_-]*[A-Z0-9])[A-Z0-9][A-Z0-9_-]{3,}\b")
AFTER_CODE_WORD = re.compile(r"(\bcode\b\s*(?:is\s*)?[:=-]?\s*(?:<[^>]+>\s*)*)([A-Za-z0-9_-]{4,})", re.I)
COMMON_AFTER_CODE = {"from", "below", "above", "that", "this", "when", "will", "with", "into", "here"}
# A code can also ride in a link (cart.php?...&promocode=X) or be mixed case (Charity2026) and not
# follow the word "code"; mask those too. Tags are not skipped for the URL parameter form.
URL_CODE_PARAM = re.compile(r"((?:promo(?:code)?|coupon(?:code)?|discount(?:code)?)=)([^&\"'\s<>]+)", re.I)
MIXED_TOKEN = re.compile(r"\b(?=[A-Za-z0-9_-]*[A-Za-z])(?=[A-Za-z0-9_-]*\d)[A-Za-z0-9][A-Za-z0-9_-]{4,}\b")
SEGMENT = re.compile(r"(<br\s*/?>|</p>|</li>|\n)", re.I)


def withhold_codes(body: str) -> "tuple[str, int]":
    """Mask discount-code-like tokens in sentences that talk about a coupon or discount."""
    count = 0
    out = []

    def url_param(m: "re.Match[str]") -> str:
        nonlocal count
        count += 1
        return m.group(1) + "[CODE WITHHELD]"

    body = URL_CODE_PARAM.sub(url_param, body or "")
    for part in SEGMENT.split(body):
        if CODE_CONTEXT.search(part):
            def after(m: "re.Match[str]") -> str:
                nonlocal count
                if m.group(2).lower() in COMMON_AFTER_CODE:
                    return m.group(0)
                count += 1
                return m.group(1) + "[CODE WITHHELD]"
            part = AFTER_CODE_WORD.sub(after, part.replace("[CODE WITHHELD]", "\x00")).replace("\x00", "[CODE WITHHELD]")
            text_only = re.split(r"(<[^>]+>)", part)
            for i, chunk in enumerate(text_only):
                if chunk.startswith("<"):
                    continue
                # A US phone number (520-222-8104) is not a code; anything else code-like is masked.
                new, n = CODE_TOKEN.subn(lambda m: m.group(0) if re.fullmatch(r"\d{3}-\d{3}-\d{4}", m.group(0))
                                         else "[CODE WITHHELD]", chunk.replace("[CODE WITHHELD]", "\x00"))
                n -= sum(1 for m in CODE_TOKEN.finditer(chunk.replace("[CODE WITHHELD]", "\x00"))
                         if re.fullmatch(r"\d{3}-\d{3}-\d{4}", m.group(0)))
                new, n2 = MIXED_TOKEN.subn("[CODE WITHHELD]", new)
                text_only[i] = new.replace("\x00", "[CODE WITHHELD]")
                count += n + n2
            part = "".join(text_only)
        out.append(part)
    return "".join(out), count


def export_templates(client: Client, ids: "set[int]") -> "tuple[bool, dict]":
    """Read every template; full bodies only for FFC-custom, support and listed ids."""
    listing = client.call("template.list")
    if listing["result"] != "success":
        return False, {"error": listing.get("error"), "message": listing.get("message")}
    rows = sorted(listing["data"]["rows"], key=lambda r: int(r["id"]))
    templates = []
    ok = True
    for row in rows:
        rid = int(row["id"])
        item: dict[str, Any] = {k: row.get(k) for k in ("id", "type", "name", "language", "subject", "disabled")}
        item["subject"], listed_masked = withhold_codes(item.get("subject") or "")
        if listed_masked:
            item["codes_withheld"] = listed_masked
        if row.get("type") == "admin":
            item["body"] = "not read (admin notification)"
            templates.append(item)
            continue
        got = client.call("template.get", {"id": rid})
        if got["result"] != "success":
            item["error"] = got.get("error")
            ok = False
            templates.append(item)
            continue
        rec = got["data"]["record"]
        item["sha256"] = got["data"]["sha256"]
        item["custom"] = rec.get("custom")
        item["plaintext"] = rec.get("plaintext")
        if str(rec.get("custom")) == "1" or row.get("type") == "support" or rid in ids:
            body, masked = withhold_codes(rec.get("message") or "")
            subject, masked_subject = withhold_codes(rec.get("subject") or "")
            item["subject"] = subject
            item["message"] = body
            if masked or masked_subject or item.get("codes_withheld"):
                item["codes_withheld"] = masked + masked_subject
                # The live hash covers the code itself. Printed next to the masked text it
                # would let anyone confirm a guessed code offline, so print a hash of the
                # masked text instead (still changes whenever the wording changes).
                item.pop("sha256", None)
                item["sha256_masked"] = hashlib.sha256(
                    (subject + "\n" + body).encode("utf-8")).hexdigest()
        templates.append(item)
    return ok, {"count": len(templates), "templates": templates}


def client_from_env() -> Client:
    run_url = os.environ.get("GITHUB_RUN_URL", "")
    if not run_url and os.environ.get("GITHUB_RUN_ID"):
        run_url = "{}/{}/actions/runs/{}".format(
            os.environ.get("GITHUB_SERVER_URL", "https://github.com"),
            os.environ.get("GITHUB_REPOSITORY", ""), os.environ["GITHUB_RUN_ID"])
    return Client(
        url=os.environ.get("WHMCS_ADMIN_API_URL") or DEFAULT_URL,
        key_id=os.environ.get("FFC_ADMIN_API_KEY_ID", ""),
        key=os.environ.get("FFC_ADMIN_API_KEY", ""),
        apim_key=os.environ.get("WHMCS_APIM_SUBSCRIPTION_KEY", ""),
        run_url=run_url,
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("call")
    c.add_argument("action")
    c.add_argument("--params", default="{}")
    c.add_argument("--apply", action="store_true", help="send dry_run=false (writes)")
    for name in ("plan", "apply"):
        sub.add_parser(name).add_argument("changes_file")
    e = sub.add_parser("export-templates")
    e.add_argument("--ids", default="", help="comma-separated template ids whose full body to include")
    args = ap.parse_args(argv)

    client = client_from_env()
    if args.cmd == "export-templates":
        ids = {int(x) for x in re.split(r"[,\s]+", args.ids.strip()) if x}
        ok, data = export_templates(client, ids)
        print(json.dumps({"result": "success" if ok else "error", "mode": "export", **data},
                         indent=2, ensure_ascii=False))
        return 0 if ok else 1
    if args.cmd == "call":
        resp = client.call(args.action, json.loads(args.params), dry_run=not args.apply)
        print(json.dumps(resp, indent=2, ensure_ascii=False))
        return 0 if resp["result"] == "success" else 1
    changes = load_changes(args.changes_file)
    if args.cmd == "apply" and client.key_id != "write":
        print(json.dumps({"result": "error", "message": "apply needs the write key"}))
        return 1
    ok, results = run_changes(client, changes, apply=args.cmd == "apply")
    print(json.dumps({"result": "success" if ok else "error", "mode": args.cmd,
                      "changes_file": args.changes_file, "steps": results}, indent=2, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
