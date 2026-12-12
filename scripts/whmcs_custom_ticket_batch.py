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

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+\s*(?:@|\(at\)|\[at\])\s*[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}", re.I)
# Phone-shaped numbers. Text is first normalized (no-break spaces, Unicode
# dashes and middle dots become ASCII) so copy-pasted numbers cannot slip past.
# Matched: North American numbers with or without area code and with spaces,
# dots, dashes or a slash between groups (9145550123, 914 - 555 - 0123,
# (914) 555-0123, 914/555-0123x12, 555-0123), and international numbers
# starting with + or 00. Not matched: digits right after "#", "/", "=" or a
# letter (ticket numbers, URLs), ISO dates, EINs, and a bare digit run that
# follows a word such as "run", "order" or "invoice". Best effort: a number
# spelled out or spaced digit by digit is the dispatcher's to catch.
_SEP = r"\s*[.\-/]?\s*"
PHONE_RE = re.compile(
    r"(?<![\w#/=.+$-])(?:\+?1" + _SEP + r")?(?:\(\s*\d{3}\s*\)\s*|\d{3}" + _SEP + r")\d{3}" + _SEP + r"\d{4}(?!\d)"
    r"|(?<![\w#/=.+$-])\d{3}[.-]\d{4}(?![\d-])"
    r"|(?<![\w#/=])(?:\+|00)\d{1,3}(?:\s*\(0\))?(?:" + _SEP + r"\d){6,14}(?!\d)"
)
ID_WORDS = re.compile(r"\b(?:run|runs|order|orders|invoice|ticket|txn|transaction|account|id|ein|since|page|pages)\s*[:#]?\s*$", re.I)
_NORMALIZE = str.maketrans({c: " " for c in "\u00a0\u2007\u2009\u202f"} | {c: "-" for c in "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"} | {"\u00b7": "."})
CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")
DASHES = "-\u2013\u2014\u2015"


# Placeholder addresses that show an applicant the shape of an address to
# create (Clarke, 2026-12-12: "It is a dummy email and can be used without
# issue across our reports"). Only these local parts, only at these providers.
PLACEHOLDER_EMAIL_LOCALS = {"yourcharityname", "yourcharity", "yourname"}
PLACEHOLDER_EMAIL_DOMAINS = {"gmail.com", "outlook.com"}


def _is_placeholder_email(match: str) -> bool:
    parts = re.split(r"\s*(?:@|\(at\)|\[at\])\s*", match, maxsplit=1)
    return len(parts) == 2 and parts[0].lower() in PLACEHOLDER_EMAIL_LOCALS and parts[1].lower() in PLACEHOLDER_EMAIL_DOMAINS


class PlanError(ValueError):
    pass


def _check_text(label: str, text: str) -> None:
    for m in EMAIL_RE.finditer(text):
        if not _is_placeholder_email(m.group(0)):
            raise PlanError(f"{label} contains an email address at character {m.start()}; the run log is public")
    norm = text.translate(_NORMALIZE)
    for m in PHONE_RE.finditer(norm):
        if ID_WORDS.search(norm[: m.start()]) and re.fullmatch(r"\d+(?:[.-]\d+)?", m.group(0)):
            continue
        digits = re.sub(r"\D", "", m.group(0))
        if digits not in (FFC_PHONE.replace("-", ""), "1" + FFC_PHONE.replace("-", "")):
            raise PlanError(f"{label} contains a phone number other than {FFC_PHONE} at character {m.start()}")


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
        for k in ("subject", "message"):
            if not isinstance(entry.get(k), str):
                raise PlanError(f"entry {i}: {k} must be a string")
        cid = str(entry.get("client_id", "")).strip()
        subject = entry["subject"].strip()
        message = entry["message"].replace("\r\n", "\n").strip()
        if not re.fullmatch(r"[1-9][0-9]{0,8}", cid):
            raise PlanError(f"entry {i}: client_id must be digits")
        if not subject or len(subject) > MAX_SUBJECT or "\n" in subject:
            raise PlanError(f"entry {i}: subject must be one line of 1-{MAX_SUBJECT} characters")
        if CONTROL_RE.search(subject) or "\r" in subject:
            raise PlanError(f"entry {i}: subject must be one line of 1-{MAX_SUBJECT} characters")
        if not message or len(message) > MAX_MESSAGE:
            raise PlanError(f"entry {i}: message must be 1-{MAX_MESSAGE} characters")
        if CONTROL_RE.search(message.replace("\r", "")) or "\r" in message:
            raise PlanError(f"entry {i}: message contains control or invisible formatting characters")
        if subject[0] in DASHES or message[0] in DASHES:
            raise PlanError(f"entry {i}: subject and message must not start with '-' (pwsh would read it as a parameter)")
        _check_text(f"entry {i} subject", subject)
        _check_text(f"entry {i} message", message)
        key = (cid, subject)
        if key in seen:
            raise PlanError(f"entry {i} repeats client {cid} with the same subject")
        seen.add(key)
        plan.append({"n": i, "client_id": cid, "subject": subject, "message": message})
    return plan


def _fence(text: str) -> str:
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


def summary(plan: list[dict]) -> str:
    """Every ticket verbatim. Subject and message sit in fences longer than any
    backtick run they contain, so neither can close its fence or hide text."""
    out = [
        f"### {len(plan)} ticket(s) to open",
        "",
        "Re-running this run after a send opens every ticket in it again; check the table at the end first.",
        "",
    ]
    for p in plan:
        sf, mf = _fence(p["subject"]), _fence(p["message"])
        out += [f"#### {p['n']}. client {p['client_id']}", "", f"{sf}text", p["subject"], sf, "", f"{mf}text", p["message"], mf, ""]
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
