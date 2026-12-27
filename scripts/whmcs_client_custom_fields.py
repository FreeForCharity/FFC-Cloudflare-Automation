#!/usr/bin/env python3
"""List one WHMCS client's Custom Client Fields BY NAME, with which are empty (workflow 249).

WHMCS's GetClientsDetails returns a client's custom fields as bare ids ({"id": 12, "value": ...}),
so no workflow could say "the EIN field is empty" without opening the admin page in a browser.
This joins those values with the field definitions (tblcustomfields, type=client) read through the
FFC Admin API add-on's `customfield.list`, and reports every field as id, name, and set or empty.

The repository is public, so its Actions logs are too. A value is printed only when the field's
NAME marks it as something a charity publishes (EIN, mission, website, socials, brand ...) and the
name does not also mark it as personal (email, phone, address, officer, contact, birth ...). Every
other set field is reported as "set, hidden" with its length. E-mail addresses and phone numbers
inside a printed value are masked as well.

Read-only: one admin-add-on read and one GetClientsDetails call. Standard library only.

Environment:
  WHMCS_API_URL                default https://apim-ffc-gateway-prod.azure-api.net/whmcs/api.php
  WHMCS_API_IDENTIFIER / WHMCS_API_SECRET / WHMCS_APIM_SUBSCRIPTION_KEY   from whmcs-secrets-from-kv
  FFC_ADMIN_API_KEY_ID / FFC_ADMIN_API_KEY                                 the add-on READ key

Usage:
  whmcs_client_custom_fields.py --client-id 74 [--output fields.json] [--markdown fields.md]
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import pathlib
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_API_URL = "https://apim-ffc-gateway-prod.azure-api.net/whmcs/api.php"
USER_AGENT = "FFC-WHMCS-Client-Fields/1.0 (+https://github.com/FreeForCharity/FFC-Cloudflare-Automation)"

# A field is printed only if its name matches PUBLIC and does not match PRIVATE.
PUBLIC_NAME = re.compile(
    r"\b(ein|tax ?id|mission|vision|tagline|slogan|description|summary|about|program|website|url|"
    r"domain|facebook|instagram|twitter|youtube|tiktok|x\.com|social|brand|colou?r|logo|founded|"
    r"founding|year|candid|guidestar|legal|status|501|category|cause|ntee|template|donat|volunteer|"
    r"keyword|seo|alternate|dba|organi[sz]ation name|charity name|registrar|github)\b",
    re.IGNORECASE,
)
PRIVATE_NAME = re.compile(
    r"(e-?mail|phone|mobile|cell|fax|address|street|zip|postal|officer|board|contact|leader|"
    r"president|director|treasurer|secretary|member|person|first name|last name|full name|"
    r"birth|dob|ssn|social security|password|passcode|pin\b|bank|routing|account number|card|"
    r"linkedin|personal|home)",
    re.IGNORECASE,
)
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# GetClientsDetails returns a "link" field already rendered, <a href="URL" target="_blank">URL</a>,
# and an empty one as <a href="" target="_blank"></a>, which would otherwise read as filled.
ANCHOR = re.compile(r'^\s*<a\s+href="([^"]*)"[^>]*>.*</a>\s*$', re.IGNORECASE | re.DOTALL)
PHONE = re.compile(r"(?<!\d)(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}(?!\d)")


class FieldsError(Exception):
    pass


def is_public(name: str) -> bool:
    return bool(PUBLIC_NAME.search(name)) and not PRIVATE_NAME.search(name)


def unwrap_link(value: str) -> str:
    m = ANCHOR.match(value)
    return m.group(1).strip() if m else value


def mask(value: str) -> str:
    value = EMAIL.sub("[email hidden]", value)
    return PHONE.sub("[phone hidden]", value)


def client_values(detail: dict) -> dict[str, str]:
    """{field id: value} from a GetClientsDetails JSON response (top level or under "client")."""
    nodes: Any = detail.get("customfields")
    if nodes is None and isinstance(detail.get("client"), dict):
        nodes = detail["client"].get("customfields")
    if isinstance(nodes, dict):  # some versions nest the list: {"customfield": [...]}
        nodes = nodes.get("customfield", list(nodes.values()))
    if isinstance(nodes, dict):
        nodes = [nodes]
    out: dict[str, str] = {}
    for n in nodes or []:
        if isinstance(n, dict) and "id" in n:
            out[str(n["id"])] = "" if n.get("value") is None else str(n["value"])
    return out


def build_report(client_id: int, definitions: list[dict], values: dict[str, str]) -> dict:
    fields = []
    for d in sorted(definitions, key=lambda r: (int(r.get("sortorder") or 0), int(r["id"]))):
        fid = str(d["id"])
        name = str(d.get("fieldname") or "").strip()
        raw = values.get(fid, "")
        value = unwrap_link(raw).strip()
        row: dict[str, Any] = {"id": int(fid), "name": name, "type": d.get("fieldtype", "")}
        if not value:
            row["state"] = "empty"
        elif is_public(name):
            row["state"] = "set"
            row["value"] = mask(value)
        else:
            row["state"] = "set, hidden"
            row["length"] = len(value)
        if d.get("adminonly") in ("on", 1, "1", True):
            row["adminOnly"] = True
        fields.append(row)
    known = {str(d["id"]) for d in definitions}
    unknown = sorted(k for k in values if k not in known)
    return {
        "schema": "whmcs-client-custom-fields/v1",
        "clientId": client_id,
        "fieldCount": len(fields),
        "emptyCount": sum(1 for f in fields if f["state"] == "empty"),
        "fields": fields,
        "emptyFields": [f"{f['id']}: {f['name']}" for f in fields if f["state"] == "empty"],
        "valuesWithoutDefinition": unknown,
    }


def markdown(report: dict, run_url: str = "") -> str:
    lines = [f"## WHMCS client {report['clientId']}: custom client fields", ""]
    lines.append(f"{report['fieldCount']} fields, {report['emptyCount']} empty. "
                 "To fill one, dispatch 230 with target `client`, field `customfield:<id>`.")
    if run_url:
        lines += ["", f"Run: {run_url}"]
    lines += ["", "| id | field | state | value |", "|---|---|---|---|"]
    for f in report["fields"]:
        shown = f.get("value", f"({f['length']} characters)" if "length" in f else "")
        shown = shown.replace("|", "\\|").replace("\n", " ")
        if len(shown) > 200:
            shown = shown[:200] + "..."
        lines.append(f"| {f['id']} | {f['name'].replace('|', '/')} | {f['state']} | {shown} |")
    return "\n".join(lines) + "\n"


Post = Callable[[str, dict], dict]


def http_post(url: str, form: dict) -> dict:
    headers = {"User-Agent": USER_AGENT, "Content-Type": "application/x-www-form-urlencoded"}
    apim = os.environ.get("WHMCS_APIM_SUBSCRIPTION_KEY", "")
    if apim:
        headers["Ocp-Apim-Subscription-Key"] = apim
    req = urllib.request.Request(url, data=urllib.parse.urlencode(form).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as e:
        raise FieldsError(f"WHMCS API answered HTTP {e.code}") from None
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise FieldsError("WHMCS API did not return JSON") from None


def get_client_detail(client_id: int, post: Post = http_post) -> dict:
    ident, secret = os.environ.get("WHMCS_API_IDENTIFIER", ""), os.environ.get("WHMCS_API_SECRET", "")
    if not ident or not secret:
        raise FieldsError("WHMCS_API_IDENTIFIER / WHMCS_API_SECRET are not set")
    url = os.environ.get("WHMCS_API_URL") or DEFAULT_API_URL
    resp = post(url, {"identifier": ident, "secret": secret, "action": "GetClientsDetails",
                      "clientid": str(client_id), "stats": "false", "responsetype": "json"})
    if resp.get("result") != "success":
        raise FieldsError(f"GetClientsDetails failed: {str(resp.get('message', ''))[:200]}")
    return resp


def get_definitions(admin_client: Any) -> list[dict]:
    resp = admin_client.call("customfield.list", {"type": "client"})
    if resp.get("result") != "success":
        raise FieldsError(f"customfield.list failed: {resp.get('error', '')} {str(resp.get('message', ''))[:200]}")
    rows = (resp.get("data") or {}).get("rows")
    if not isinstance(rows, list):
        raise FieldsError("customfield.list returned no rows list")
    return rows


def load_admin_api_module():
    spec = importlib.util.spec_from_file_location("whmcs_admin_api", REPO_ROOT / "scripts" / "whmcs-admin-api.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--client-id", required=True)
    ap.add_argument("--output", default="")
    ap.add_argument("--markdown", default="")
    args = ap.parse_args(argv)
    if not re.fullmatch(r"[1-9][0-9]{0,9}", args.client_id):
        print(f"::error::client id must be digits (got {args.client_id!r})")
        return 1
    cid = int(args.client_id)
    try:
        definitions = get_definitions(load_admin_api_module().client_from_env())
        detail = get_client_detail(cid)
    except FieldsError as exc:
        print(f"::error::{exc}")
        return 1
    report = build_report(cid, definitions, client_values(detail))
    text = json.dumps(report, indent=2, ensure_ascii=False)
    run_url = os.environ.get("GITHUB_RUN_URL", "")
    for path, body in ((args.output, text + "\n"), (args.markdown, markdown(report, run_url))):
        if path:
            pathlib.Path(path).parent.mkdir(parents=True, exist_ok=True)
            pathlib.Path(path).write_text(body, encoding="utf-8", newline="\n")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
