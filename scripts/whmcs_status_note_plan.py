#!/usr/bin/env python3
"""Plan step for workflow 240 (WHMCS status notes).

Clarke (2026-12-05) wants the REASON behind each order's status kept in WHMCS,
because the status alone cannot tell "cancelled as international" from
"cancelled as duplicate", and actual fraud stays in Fraud for year-over-year
fraud velocity. 240 adds one tagged line per order to the client's Admin Notes
(and to the service notes where the order created a service). It never changes
an order's status.

Line format (approved by Clarke, 2026-12-05):
  [FFC status 2026-12-05] Order 881: cancelled, outside the US, ticket sent (CANCEL-INTERNATIONAL). Run <url>

The text is built ONLY from a fixed phrase per reason code, so no free text
(and no personal data) reaches WHMCS or the public log through this input.

Input: env ENTRIES, one entry per line or separated by ';':  <order id>,<CODE>[,ticket]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys

MAX_ENTRIES = 50
ID_RE = re.compile(r"^[1-9][0-9]{0,8}$")

PHRASES = {
    "FRAUD-FAKE-ORG": "kept in Fraud, organization looks fake",
    "FRAUD-JUNK-DATA": "kept in Fraud, junk data",
    "FRAUD-TEST": "kept in Fraud, test order",
    "FRAUD-FOREIGN-NETWORK-NO-CONTACT": "kept in Fraud, US address on a foreign network, never in contact",
    "FP-RELEASED": "released from Fraud to Pending, false positive",
    "CANCEL-INTERNATIONAL": "cancelled, outside the US",
    "CANCEL-DUPLICATE": "cancelled, duplicate of an approved order",
    "CANCEL-DOMAIN-ONLY": "cancelled, domain-only order",
    "CANCEL-NO-RESPONSE": "cancelled, no reply after 30 days",
    "CANCEL-UNPAID": "cancelled automatically, invoice not paid",
    "CANCEL-WITHDRAWN": "cancelled, withdrawn by the applicant",
    "DECLINED": "declined",
    "ACCEPTED": "accepted",
    # Not a status: where the site runs, when it is on a server FFC does not own
    # (Clarke, 2026-12-25, for American Legion Post 64).
    "HOST-OWN-INTERSERVER": "site runs on the charity's own individual InterServer account, not an FFC one",
    # Not a status either: the applicant was answered from a mailbox, not from
    # WHMCS, so staff and agents would not see it otherwise (Clarke, 2026-12-26).
    "EMAILED-APPLICANT": "answered by direct email, waiting on the applicant",
}


class PlanError(ValueError):
    pass


def build_plan(raw: str, date: str, run_url: str) -> dict:
    parts = [p.strip() for p in re.split(r"[;\n]+", raw or "") if p.strip()]
    if not parts:
        raise PlanError("entries is empty")
    if len(parts) > MAX_ENTRIES:
        raise PlanError(f"at most {MAX_ENTRIES} entries per run, got {len(parts)}")
    seen: set[str] = set()
    out = []
    for p in parts:
        f = [x.strip() for x in p.split(",")]
        if len(f) not in (2, 3):
            raise PlanError(f"'{p}' must be <order id>,<CODE>[,ticket]")
        oid, code = f[0], f[1].upper()
        if not ID_RE.match(oid):
            raise PlanError(f"'{oid}' is not a numeric WHMCS order id")
        if oid in seen:
            raise PlanError(f"order {oid} is listed twice")
        if code not in PHRASES:
            raise PlanError(f"'{code}' is not a known reason code")
        ticket = len(f) == 3
        if ticket and f[2].lower() != "ticket":
            raise PlanError(f"third field of '{p}' may only be 'ticket'")
        seen.add(oid)
        phrase = PHRASES[code] + (", ticket sent" if ticket else "")
        key = f"Order {oid}: {phrase} ({code})."
        line = f"[FFC status {date}] {key}" + (f" Run {run_url}" if run_url else "")
        out.append({"order": oid, "code": code, "key": key, "line": line})
    return {"entries": out}


def render_summary(plan: dict) -> str:
    lines = [
        f"### Status notes: {len(plan['entries'])} order(s)",
        "",
        "Approving the send job adds exactly these lines to each order's client Admin Notes",
        "(and service notes where one exists). Existing notes are kept; a line already present is skipped.",
        "No order status changes.",
        "",
        "| order | line |",
        "| --- | --- |",
    ]
    lines += [f"| {e['order']} | `{e['line']}` |" for e in plan["entries"]]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan-out", required=True)
    ap.add_argument("--summary")
    args = ap.parse_args(argv)
    run_url = ""
    if os.environ.get("GITHUB_RUN_ID"):
        run_url = f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/{os.environ.get('GITHUB_REPOSITORY', '')}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
    date = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    try:
        plan = build_plan(os.environ.get("ENTRIES", ""), date, run_url)
    except PlanError as e:
        print(f"::error::{e}")
        return 1
    with open(args.plan_out, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(plan, fh)
    if args.summary:
        with open(args.summary, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(render_summary(plan))
    print(f"planned {len(plan['entries'])} status note(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
