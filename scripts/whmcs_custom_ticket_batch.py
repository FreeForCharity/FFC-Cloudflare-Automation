#!/usr/bin/env python3
"""Plan a batch of custom-text WHMCS tickets for workflow 238.

238 opens one NEW ticket per entry, each with its own subject and message, in
ONE run behind ONE whmcs-prod approval (Clarke, 2026-11-15: "approve multiple
tickets at one time versus chaining them one after another"). 205 takes the
same free text but serializes on one concurrency group, so a burst of 205
dispatches parks one run at the gate, queues one more, and silently cancels the
rest.

This script is the ungated `plan` half. It validates the dispatched JSON and
writes every ticket, verbatim, to the job summary so the approver reads the
exact text before approving, then writes the plan the `send` job opens from.

The repo is PUBLIC and the run log is public, so a plan is refused when any
text carries an email address or a phone number other than FFC's published
520-222-8104. Applicant names cannot be detected mechanically; the dispatcher
owns that, and the summary shows the approver every word.

Input: a JSON array of {"client_id": "493", "subject": "...", "message": "..."}.
"""

from __future__ import annotations

import argparse
import json
import re
import sys

MAX_TICKETS = 25
MAX_SUBJECT = 200
MAX_MESSAGE = 6000
FFC_PHONE = "520-222-8104"

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# Ten-digit North American numbers in the common spellings.
PHONE_RE = re.compile(r"\(?\b\d{3}\)?[-. ]?\d{3}[-. ]\d{4}\b")


class PlanError(ValueError):
    pass


def _check_text(label: str, text: str) -> None:
    if EMAIL_RE.search(text):
        raise PlanError(f"{label} contains an email address; the run log is public")
    for m in PHONE_RE.finditer(text):
        digits = re.sub(r"\D", "", m.group(0))
        if digits != FFC_PHONE.replace("-", ""):
            raise PlanError(f"{label} contains a phone number other than {FFC_PHONE}")


def build_plan(raw: str) -> list[dict]:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise PlanError(f"tickets_json is not valid JSON: {exc}") from exc
    if not isinstance(data, list) or not data:
        raise PlanError("tickets_json must be a non-empty JSON array")
    if len(data) > MAX_TICKETS:
        raise PlanError(f"at most {MAX_TICKETS} tickets per run, got {len(data)}")
    plan, seen = [], set()
    for i, entry in enumerate(data, 1):
        if not isinstance(entry, dict):
            raise PlanError(f"entry {i} is not an object")
        extra = set(entry) - {"client_id", "subject", "message"}
        if extra:
            raise PlanError(f"entry {i} has unknown keys: {sorted(extra)}")
        cid = str(entry.get("client_id", "")).strip()
        subject = str(entry.get("subject", "")).strip()
        message = str(entry.get("message", "")).strip()
        if not re.fullmatch(r"[1-9][0-9]{0,8}", cid):
            raise PlanError(f"entry {i}: client_id must be digits")
        if not subject or len(subject) > MAX_SUBJECT or "\n" in subject:
            raise PlanError(f"entry {i}: subject must be one line of 1-{MAX_SUBJECT} characters")
        if not message or len(message) > MAX_MESSAGE:
            raise PlanError(f"entry {i}: message must be 1-{MAX_MESSAGE} characters")
        _check_text(f"entry {i} subject", subject)
        _check_text(f"entry {i} message", message)
        key = (cid, subject)
        if key in seen:
            raise PlanError(f"entry {i} repeats client {cid} with the same subject")
        seen.add(key)
        plan.append({"n": i, "client_id": cid, "subject": subject, "message": message})
    return plan


def summary(plan: list[dict]) -> str:
    out = [f"### {len(plan)} ticket(s) to open", ""]
    for p in plan:
        out += [f"#### {p['n']}. client {p['client_id']}: {p['subject']}", "", "```text", p["message"], "```", ""]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan-out", required=True)
    ap.add_argument("--summary")
    args = ap.parse_args(argv)
    import os

    try:
        plan = build_plan(os.environ.get("TICKETS_JSON", ""))
    except PlanError as exc:
        print(f"::error::{exc}")
        return 1
    with open(args.plan_out, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(plan, fh, ensure_ascii=False, indent=1)
    if args.summary:
        with open(args.summary, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(summary(plan) + "\n")
    print(f"planned {len(plan)} ticket(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
