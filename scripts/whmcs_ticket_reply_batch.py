#!/usr/bin/env python3
"""Plan a batch of in-place WHMCS ticket replies and status changes for workflow 246.

246 replies on EXISTING tickets (AddTicketReply), each with its own hand-written
text, and/or sets each ticket's status (UpdateTicket), in ONE run behind ONE
whmcs-prod approval. Clarke, 2026-12-12: "Why are you not working these tickets
in WHMCS?" 207 replies in place but always prepends a canned template, takes one
ticket per run and one gate per run; 238 batches free text but opens NEW
tickets, so the original stays Open and is double-counted. Nothing could set a
ticket to Answered or Closed, so tickets answered by plain email stayed Open.

This script is the ungated `plan` half. It validates the dispatched JSON and
writes every entry, verbatim, to the job summary so the approver reads the exact
text and status before approving, then writes the plan the `send` job runs.

The repo is PUBLIC, so the same text checks as 238 apply: a plan is refused when
any message carries an email address or a phone number other than FFC's
published 520-222-8104 (shared with scripts/whmcs_custom_ticket_batch.py).

Input: a JSON array of objects:
  {"ticket": "#483339", "message": "Hi ...", "status": "Answered"}
- ticket: the customer-facing number with a leading '#' (resolved in WHMCS with
  GetTicket ticketnum, the same lookup 207 and 235 use).
- message: optional. When present it is posted as a client-visible reply from
  the admin user; when absent only the status changes.
- status: optional, one of Open, Answered, Customer-Reply, On Hold,
  In Progress, Closed.
- emailed: optional date (YYYY-MM-DD) on which the ticket was answered by a
  direct email outside WHMCS. Adds a staff-only note with fixed wording, so
  other staff and agents see that the charity has been answered. Only the date
  comes from the input: never put the email itself here, this repo is public.
At least one of message, status or emailed is required.
"""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import os
import pathlib
import re
import sys

_HERE = pathlib.Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("whmcs_custom_ticket_batch", _HERE / "whmcs_custom_ticket_batch.py")
_custom = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_custom)

PlanError = _custom.PlanError
MAX_ENTRIES = 40
MAX_MESSAGE = _custom.MAX_MESSAGE
STATUSES = ("Open", "Answered", "Customer-Reply", "On Hold", "In Progress", "Closed")
TICKET_RE = re.compile(r"#[0-9A-Za-z-]{1,32}")
DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
EMAILED_NOTE = "Answered by direct email on {date}, outside this ticket. The email is in the sender's Sent Items."


def emailed_note(value: object, i: int) -> str:
    """The fixed staff-only note for a ticket answered by direct email ('' when not given)."""
    if value is None or value == "":
        return ""
    if not isinstance(value, str) or not DATE_RE.fullmatch(value):
        raise PlanError(f"entry {i}: emailed must be a date like 2026-12-26")
    try:
        day = dt.date.fromisoformat(value)
    except ValueError as exc:
        raise PlanError(f"entry {i}: emailed must be a date like 2026-12-26") from exc
    if day > dt.datetime.now(dt.timezone.utc).date():
        raise PlanError(f"entry {i}: emailed is in the future")
    return EMAILED_NOTE.format(date=value)


def build_plan(raw: str) -> list[dict]:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise PlanError(f"replies_json is not valid JSON: {exc}") from exc
    if not isinstance(data, list) or not data:
        raise PlanError("replies_json must be a non-empty JSON array")
    if len(data) > MAX_ENTRIES:
        raise PlanError(f"at most {MAX_ENTRIES} entries per run, got {len(data)}")
    plan, seen = [], set()
    for i, entry in enumerate(data, 1):
        if not isinstance(entry, dict):
            raise PlanError(f"entry {i} is not an object")
        extra = set(entry) - {"ticket", "message", "status", "emailed"}
        if extra:
            raise PlanError(f"entry {i} has unknown keys: {sorted(extra)}")
        ticket = entry.get("ticket")
        if not isinstance(ticket, str) or not TICKET_RE.fullmatch(ticket.strip()):
            raise PlanError(f"entry {i}: ticket must be the customer-facing number with a leading '#', e.g. #483339")
        ticket = ticket.strip()
        if ticket in seen:
            raise PlanError(f"entry {i} repeats ticket {ticket}")
        seen.add(ticket)

        message = entry.get("message", "")
        if message is None:
            message = ""
        if not isinstance(message, str):
            raise PlanError(f"entry {i}: message must be a string")
        message = message.replace("\r\n", "\n").strip()
        status = entry.get("status", "")
        if status is None:
            status = ""
        if not isinstance(status, str) or (status and status not in STATUSES):
            raise PlanError(f"entry {i}: status must be one of {', '.join(STATUSES)}")
        note = emailed_note(entry.get("emailed"), i)
        if not message and not status and not note:
            raise PlanError(f"entry {i}: give a message, a status, an emailed date, or a mix of them")
        if message:
            if len(message) > MAX_MESSAGE:
                raise PlanError(f"entry {i}: message must be at most {MAX_MESSAGE} characters")
            if _custom.CONTROL_RE.search(message) or "\r" in message:
                raise PlanError(f"entry {i}: message contains control or invisible formatting characters")
            if message[0] in _custom.DASHES:
                raise PlanError(f"entry {i}: message must not start with '-' (pwsh would read it as a parameter)")
            _custom._check_text(f"entry {i} message", message)
        plan.append({"n": i, "ticket": ticket, "message": message, "status": status, "note": note})
    return plan


def summary(plan: list[dict]) -> str:
    """Every entry verbatim; each message in a fence longer than any backtick run in it."""
    replies = sum(1 for p in plan if p["message"])
    notes = sum(1 for p in plan if p["note"])
    out = [
        f"### {len(plan)} ticket(s): {replies} reply/replies, {len(plan) - replies} without a reply, {notes} staff-only note(s)",
        "",
        "Re-running this run after a send posts every reply and note in it again; check the table at the end first.",
        "",
    ]
    for p in plan:
        status = p["status"] or "(unchanged)"
        out += [f"#### {p['n']}. ticket {p['ticket']}, status after: {status}", ""]
        if p["message"]:
            fence = _custom._fence(p["message"])
            out += [f"{fence}text", p["message"], fence, ""]
        else:
            out += ["_No reply to the client._", ""]
        if p["note"]:
            out += [f"Staff-only note: {p['note']}", ""]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan-out", required=True)
    ap.add_argument("--summary")
    args = ap.parse_args(argv)
    try:
        plan = build_plan(os.environ.get("REPLIES_JSON", ""))
    except PlanError as exc:
        print(f"::error::{exc}")
        return 1
    with open(args.plan_out, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(plan, fh, ensure_ascii=False, indent=1)
    if args.summary:
        with open(args.summary, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(summary(plan) + "\n")
    print(f"planned {len(plan)} entr{'y' if len(plan) == 1 else 'ies'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
