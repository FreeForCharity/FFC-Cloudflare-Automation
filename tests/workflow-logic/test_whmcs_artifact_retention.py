#!/usr/bin/env python3
"""Every WHMCS / Zeffy run artifact declares a short retention (public-data audit, 2026-12-06).

This repository is public, so a run artifact can be downloaded by any signed-in
GitHub user for as long as it lives. An `upload-artifact` step without
`retention-days` lives for the repository default (90 days). The 2026-12-06
audit found 231 artifacts from 208/210/213/228 holding client names, emails,
addresses or IPs, every one of them on that default.

Rule for the WHMCS (2xx) and Zeffy (4xx) workflows, plus the three domain
inventories that read WHMCS (104, 115, 601):

- every upload step states `retention-days` explicitly, and
- it is at most 30, except the uploads in LONG_RETENTION_OK, which carry
  aggregate counts only.

EXEMPT_PENDING lists uploads whose retention is being changed by another open
PR; the stale-exemption test fails once they comply (or the workflow is gone),
so the list cannot rot. Whichever of this guard and #1923 lands second removes
the 208/213 entries.
"""
from __future__ import annotations

import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_extract import load_workflow  # noqa: E402
from wf_report import harden_report_streams  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parents[2]
WORKFLOWS = REPO / ".github" / "workflows"
IN_SCOPE = re.compile(r"^(2\d\d|4\d\d|104|115|601)-.*\.ya?ml$")
MAX_DAYS = 30

# (workflow file, artifact name) -> why a longer retention is fine.
LONG_RETENTION_OK = {
    ("243-whmcs-email-health.yml", "whmcs-email-health"): "send/failure counts only; no recipient or subject (see the lib's PRIVACY note)",
}

# (workflow file prefix) -> the PR that sets their retention. Remove when it merges.
EXEMPT_PENDING = {
    "208-": "PR #1923 sets retention-days: 1 on every 208 upload",
    "213-": "PR #1923 sets retention-days: 1 on every 213 upload",
}


def _uploads():
    for wf in sorted(WORKFLOWS.iterdir()):
        if not IN_SCOPE.match(wf.name):
            continue
        doc = load_workflow(wf.name)
        for job_id, job in (doc.get("jobs") or {}).items():
            for step in job.get("steps") or []:
                if "actions/upload-artifact" in str(step.get("uses", "")):
                    w = step.get("with") or {}
                    yield wf.name, job_id, str(w.get("name", "")), w.get("retention-days")


def _exempt(filename: str) -> bool:
    return any(filename.startswith(p) for p in EXEMPT_PENDING)


def test_the_scan_finds_the_uploads_it_is_about():
    names = {(f, n) for f, _, n, _ in _uploads()}
    for expected in [
        ("209-whmcs-tickets-triage.yml", "whmcs_tickets_triage"),
        ("210-whmcs-orders-triage.yml", "whmcs_orders_triage"),
        ("228-whmcs-fraud-review.yml", "fraud-orders"),
        ("403-zeffy-contacts-export.yml", "zeffy_contacts"),
    ]:
        assert expected in names, f"scan did not reach {expected}; found {len(names)} uploads"


def test_every_in_scope_upload_declares_a_short_retention():
    bad = []
    for f, job, name, days in _uploads():
        if _exempt(f):
            continue
        if days is None:
            bad.append(f"{f} job {job} artifact {name!r}: no retention-days (defaults to 90)")
            continue
        try:
            n = int(str(days).strip())
        except ValueError:
            bad.append(f"{f} job {job} artifact {name!r}: retention-days {days!r} is not a number")
            continue
        limit = 90 if (f, name) in LONG_RETENTION_OK else MAX_DAYS
        if n > limit:
            bad.append(f"{f} job {job} artifact {name!r}: retention-days {n} > {limit}")
    assert not bad, "public artifacts must expire quickly:\n  " + "\n  ".join(bad)


def test_no_exemption_is_stale():
    stale = []
    in_scope = [wf.name for wf in WORKFLOWS.iterdir() if IN_SCOPE.match(wf.name)]
    for prefix, why in EXEMPT_PENDING.items():
        if not any(name.startswith(prefix) for name in in_scope):
            stale.append(f"{prefix} ({why}) matches no in-scope workflow; remove it from EXEMPT_PENDING")
            continue
        ups = [(f, d) for f, _, _, d in _uploads() if f.startswith(prefix)]
        if ups and all(d is not None and str(d).strip().isdigit() and int(str(d)) <= MAX_DAYS for _, d in ups):
            stale.append(f"{prefix} ({why}) now complies; remove it from EXEMPT_PENDING")
    for (f, name) in LONG_RETENTION_OK:
        if not any(f == g and name == n for g, _, n, _ in _uploads()):
            stale.append(f"LONG_RETENTION_OK names {f} / {name!r}, which no longer exists")
    assert not stale, "\n".join(stale)


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_")]

if __name__ == "__main__":
    harden_report_streams()
    failed = 0
    for fn in TESTS:
        try:
            fn()
            print(f"  PASS {fn.__name__}")
        except AssertionError as e:
            failed += 1
            print(f"  FAIL {fn.__name__}: {str(e)[:600]}")
    sys.exit(1 if failed else 0)
