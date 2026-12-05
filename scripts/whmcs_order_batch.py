#!/usr/bin/env python3
"""Plan step for workflow 239 (WHMCS order batch: cancel or release).

239 changes the state of up to MAX_ORDERS WHMCS orders in ONE run behind ONE
whmcs-prod approval (Clarke, 2026-11-15: approve many at once, not one run per
item). 211 stays the single-order path and keeps its no-bulk rule for accept.

Only two actions are allowed here, on purpose:
  - cancel : CancelOrder (no WHMCS email; the script suppresses it)
  - release: PendingOrder, Fraud -> Pending only. Never accepts or provisions.
Accept and fraud are refused: accept goes through the quality gate one order at
a time (211 / the onboarding lane), and marking fraud is a human judgement.

This step validates the order list and writes the exact set to the run summary
so the approver reads it before approving. The send job re-checks the count.

Input: env ORDER_IDS (comma, space or newline separated) and ACTION.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

MAX_ORDERS = 50
ALLOWED_ACTIONS = ("cancel", "release")
ID_RE = re.compile(r"^[1-9][0-9]{0,8}$")


class PlanError(ValueError):
    pass


def build_plan(raw_ids: str, action: str) -> dict:
    action = (action or "").strip()
    if action not in ALLOWED_ACTIONS:
        raise PlanError(f"action must be one of {', '.join(ALLOWED_ACTIONS)}; got '{action}'")
    tokens = [t for t in re.split(r"[\s,]+", raw_ids or "") if t]
    if not tokens:
        raise PlanError("order_ids is empty")
    seen: list[str] = []
    for t in tokens:
        if not ID_RE.match(t):
            raise PlanError(f"'{t}' is not a numeric WHMCS order id")
        if t in seen:
            raise PlanError(f"order {t} is listed twice")
        seen.append(t)
    if len(seen) > MAX_ORDERS:
        raise PlanError(f"at most {MAX_ORDERS} orders per run, got {len(seen)}")
    return {"action": action, "orders": seen}


def render_summary(plan: dict) -> str:
    verb = {"cancel": "Cancel", "release": "Release from Fraud to Pending"}[plan["action"]]
    lines = [
        f"### {verb}: {len(plan['orders'])} order(s)",
        "",
        "Approving the send job changes exactly these orders. Each live change re-reads the order first",
        "and skips it if it is not in a state this action applies to (release: only Fraud orders).",
        "",
        "| # | order |",
        "| --- | --- |",
    ]
    lines += [f"| {i} | {o} |" for i, o in enumerate(plan["orders"], 1)]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan-out", required=True)
    ap.add_argument("--summary")
    args = ap.parse_args(argv)
    try:
        plan = build_plan(os.environ.get("ORDER_IDS", ""), os.environ.get("ACTION", ""))
    except PlanError as e:
        print(f"::error::{e}")
        return 1
    with open(args.plan_out, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(plan, fh)
    if args.summary:
        with open(args.summary, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(render_summary(plan))
    print(f"planned {len(plan['orders'])} order(s) to {plan['action']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
