#!/usr/bin/env python3
"""Plan a batch of WHMCS email re-sends for workflow 245.

WHMCS never retries an email that failed to send. After the 2026-11-21 to
2026-12-05 mail outage (issue #1879, an expired Microsoft 365 client secret)
every one-time client email in that window was simply lost. 245 re-sends them
with the stock WHMCS `SendEmail` API: the EXISTING template is rendered again
for the EXISTING record (ticket, invoice, order, client), so no free text is
written here and nothing about a recipient is in the dispatch, the log or the
summary. Only template names and internal record ids are.

This script is the ungated `plan` half. It validates the dispatched JSON and
writes the plan the `send` job (whmcs-prod, one approval) sends from.

Input: a JSON object of {"<template name>": [record id, ...]}.

Only client-facing, one-time templates are allowed. Recurring notices (payment
due, payment failed, overdue) are deliberately absent: the WHMCS daily cron
sends them again by itself, so a re-send would be a duplicate. Admin
notifications are absent because they go to FFC, not to a charity.
"""

from __future__ import annotations

import argparse
import json
import sys

MAX_EMAILS = 200

# template name -> what its `id` is (shown to the approver).
# Left out on purpose, because SendEmail cannot replay them faithfully:
# "Order Confirmation" is a `general` template, so its id is a CLIENT id and the
# order merge fields are empty (an order id would email whichever client has
# that number); "Support Ticket Reply" by ticket id renders the ticket's
# original message, not the staff reply that was lost.
ALLOWED_TEMPLATES = {
    "Support Ticket Opened by Admin": "ticket id",
    "Invoice Created": "invoice id",
    "Invoice Payment Confirmation": "invoice id",
    "Credit Card Payment Confirmation": "invoice id",
    "Client Signup Email": "client id",
}


class PlanError(ValueError):
    pass


def build_plan(raw: str) -> list[dict]:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise PlanError(f"emails_json is not valid JSON: {exc.msg}") from None
    if not isinstance(data, dict) or not data:
        raise PlanError("emails_json must be a non-empty JSON object of {template: [ids]}")
    plan: list[dict] = []
    for template, ids in data.items():
        if template not in ALLOWED_TEMPLATES:
            raise PlanError(f"template {template!r} is not in the allowlist: {sorted(ALLOWED_TEMPLATES)}")
        if not isinstance(ids, list) or not ids:
            raise PlanError(f"{template!r}: ids must be a non-empty list")
        seen: set[int] = set()
        for value in ids:
            # bool is an int subclass; a true/false id is a typo, not record 1/0.
            if isinstance(value, bool) or not isinstance(value, int) or not 0 < value < 10**9:
                raise PlanError(f"{template!r}: id {value!r} is not a positive integer")
            if value in seen:
                raise PlanError(f"{template!r}: id {value} is listed twice (it would be emailed twice)")
            seen.add(value)
            plan.append({"n": len(plan) + 1, "template": template, "id": value})
    if len(plan) > MAX_EMAILS:
        raise PlanError(f"{len(plan)} emails exceed the limit of {MAX_EMAILS} per run")
    return plan


def summary(plan: list[dict]) -> str:
    lines = [f"### Email re-send plan: {len(plan)} email(s)", "", "| template | id is | count | ids |", "| --- | --- | --- | --- |"]
    for template, kind in ALLOWED_TEMPLATES.items():
        ids = [str(p["id"]) for p in plan if p["template"] == template]
        if ids:
            lines.append(f"| {template} | {kind} | {len(ids)} | {', '.join(ids)} |")
    lines += ["", "Each email is the stock WHMCS template rendered again for that record. No recipient data is in this run.", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    import os

    ap = argparse.ArgumentParser()
    ap.add_argument("--plan-out", required=True)
    ap.add_argument("--summary")
    args = ap.parse_args(argv)
    try:
        plan = build_plan(os.environ.get("EMAILS_JSON", ""))
    except PlanError as exc:
        print(f"::error::{exc}")
        return 1
    with open(args.plan_out, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(plan, fh)
    text = summary(plan)
    print(text)
    if args.summary:
        with open(args.summary, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(text + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
