#!/usr/bin/env python3
"""Client-data run artifacts must be uploaded encrypted (public repo, #1919).

This repository is public: anyone signed in to GitHub can download a run
artifact. The 2026-12-06 audit found WHMCS and Zeffy exports (names, emails,
addresses, phones) sitting in plain artifacts. Those workflows now encrypt the
files with `.github/actions/encrypt-artifact` and upload only the resulting
`.ffcenc` bundle; only the holder of the private key can read it
(docs/artifact-encryption.md).

This check keeps it that way. For every `actions/upload-artifact` step in a
WHMCS (2xx) or Zeffy (4xx) workflow, one of these must hold:

- its `path:` is the `output:` of an `encrypt-artifact` step in the same job,
  that step reads the public key from `vars.FFC_ARTIFACT_PUBLIC_KEY`, and the
  upload keeps the bundle for at most MAX_ENCRYPTED_DAYS; or
- (workflow, artifact name) is in PLAINTEXT_OK, with the reason it holds no
  client data or why it cannot be encrypted yet.

A new client-data upload therefore fails CI until it is encrypted or a reviewer
signs off on a reason. Exit 0 = clean, 1 = findings, 2 = unreadable workflow.
"""

from __future__ import annotations

import pathlib
import sys

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
WORKFLOW_DIR = ROOT / ".github" / "workflows"
ENCRYPT_ACTION = "./.github/actions/encrypt-artifact"
PUBLIC_KEY_EXPR = "${{ vars.FFC_ARTIFACT_PUBLIC_KEY }}"
MAX_ENCRYPTED_DAYS = 7
IN_SCOPE_PREFIXES = ("2", "4")

# (workflow file, artifact name) -> why a plaintext upload is acceptable.
# Keep reasons specific: a reviewer must be able to check them against the
# script that writes the file.
PLAINTEXT_OK: dict[tuple[str, str], str] = {
    ("201-whmcs-export-domains.yml", "whmcs_domains"): "domain records keyed by client id, no names or emails; 703 downloads it automatically (phase 2)",
    ("214-whmcs-clients-metrics.yml", "whmcs_clients_metrics"): "aggregate counts only",
    ("215-whmcs-nonprofit-clients-metrics.yml", "whmcs_nonprofit_clients_metrics"): "aggregate counts only",
    ("216-whmcs-activity-metrics.yml", "whmcs_activity_metrics"): "aggregate counts only",
    ("220-whmcs-served-metrics.yml", "whmcs_served_metrics"): "aggregate counts only",
    ("222-whmcs-product-alignment.yml", "cloudflare-registrar-domains"): "domain names only; handed to the align job",
    ("222-whmcs-product-alignment.yml", "whmcs-product-alignment"): "domain/product alignment, no contact data",
    ("223-whmcs-import-cloudflare-domains.yml", "whmcs-import-cloudflare-domains"): "domain names only",
    ("224-whmcs-github-pages-product-alignment.yml", "github-pages-domains"): "domain names only; handed to the align job",
    ("224-whmcs-github-pages-product-alignment.yml", "whmcs-github-pages-alignment"): "domain/product alignment, no contact data",
    ("228-whmcs-fraud-review.yml", "fraud-orders"): "masked by 228 (Format-MaskedName/Email); handed to the review job",
    ("228-whmcs-fraud-review.yml", "whmcs_fraud_review"): "masked by 228; the tracking_issue job downloads it (phase 2: needs the key in Key Vault)",
    ("232-whmcs-charity-lane-verdicts.yml", "charity-lane-verdicts-unscreened"): "verdict ids, 1-day handoff inside the run",
    ("232-whmcs-charity-lane-verdicts.yml", "charity-lane-fraud-lookups"): "1-day handoff inside the run",
    ("232-whmcs-charity-lane-verdicts.yml", "charity-lane-fraud-results"): "1-day handoff inside the run",
    ("232-whmcs-charity-lane-verdicts.yml", "charity-lane-verdicts"): "753 downloads it automatically (phase 2)",
    ("234-whmcs-charity-lane-site-fields.yml", "charity-lane-site-fields"): "fields the charity submitted for publication on its public site footer",
    ("235-whmcs-ticket-thread-read.yml", "whmcs-ticket-threads-encrypted"): "already encrypted by 235's own hybrid scheme",
    ("236-whmcs-ticket-batch.yml", "ticket-plan"): "plan handed to the gated apply job (phase 2)",
    ("237-whmcs-application-ein-check.yml", "site-eins"): "EINs are public record; 1-day handoff",
    ("237-whmcs-application-ein-check.yml", "application-ein-check"): "PII-free by design (see the workflow header)",
    ("238-whmcs-ticket-custom-batch.yml", "ticket-plan"): "plan handed to the gated send job (phase 2)",
    ("239-whmcs-order-batch.yml", "order-plan"): "plan handed to the gated apply job (phase 2)",
    ("240-whmcs-status-notes.yml", "note-plan"): "plan handed to the gated apply job (phase 2)",
    ("243-whmcs-email-health.yml", "whmcs-email-health"): "counts and status only",
    ("245-whmcs-email-resend.yml", "email-plan"): "plan handed to the gated send job (phase 2)",
    ("246-whmcs-ticket-reply-batch.yml", "reply-plan"): "plan handed to the gated send job (phase 2)",
    ("401-zeffy-campaigns-export.yml", "zeffy_campaigns"): "campaign titles and totals, no donor data",
}


def _uploads(doc: dict):
    for job_id, job in (doc.get("jobs") or {}).items():
        if not isinstance(job, dict):
            continue
        steps = [s for s in job.get("steps") or [] if isinstance(s, dict)]
        for step in steps:
            if "actions/upload-artifact" in str(step.get("uses") or ""):
                yield job_id, steps, step


def _encrypt_step(steps: list, path: str) -> dict | None:
    for step in steps:
        if step.get("uses") != ENCRYPT_ACTION:
            continue
        if str((step.get("with") or {}).get("output", "")).strip() == path:
            return step
    return None


def scan(workflow_dir: pathlib.Path = WORKFLOW_DIR) -> tuple[list, list, set]:
    """(findings, unreadable, plaintext keys actually seen)."""
    findings: list[str] = []
    unreadable: list[str] = []
    seen_plain: set = set()
    for wf in sorted(workflow_dir.glob("*.y*ml")):
        if not wf.name.startswith(IN_SCOPE_PREFIXES):
            continue
        try:
            doc = yaml.safe_load(wf.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError) as exc:
            unreadable.append(f"{wf.name}: {exc}")
            continue
        for job_id, steps, upload in _uploads(doc):
            w = upload.get("with") or {}
            name = str(w.get("name", ""))
            path = str(w.get("path", "")).strip()
            where = f"{wf.name} job {job_id!r} artifact {name!r}"
            enc = _encrypt_step(steps, path) if path.endswith(".ffcenc") else None
            if enc is None:
                if (wf.name, name) in PLAINTEXT_OK:
                    seen_plain.add((wf.name, name))
                    continue
                findings.append(
                    f"{where}: uploaded in plaintext from a public repo. Encrypt it "
                    f"with {ENCRYPT_ACTION} first, or add it to PLAINTEXT_OK with "
                    f"the reason it holds no client data."
                )
                continue
            ew = enc.get("with") or {}
            if str(ew.get("public-key", "")).strip() != PUBLIC_KEY_EXPR:
                findings.append(
                    f"{where}: the encrypt step must take public-key: {PUBLIC_KEY_EXPR}"
                )
            if "if" in enc and enc.get("if") != upload.get("if"):
                findings.append(
                    f"{where}: the encrypt step's if: differs from the upload's, so "
                    f"a run could upload a stale or missing bundle"
                )
            days = w.get("retention-days")
            try:
                ok = days is not None and int(days) <= MAX_ENCRYPTED_DAYS
            except (TypeError, ValueError):
                ok = False
            if not ok:
                findings.append(
                    f"{where}: retention-days {days!r}; encrypted client data is "
                    f"kept at most {MAX_ENCRYPTED_DAYS} days"
                )
    return findings, unreadable, seen_plain


def main() -> int:
    findings, unreadable, seen_plain = scan()
    stale = sorted(set(PLAINTEXT_OK) - seen_plain)
    for s in stale:
        findings.append(
            f"PLAINTEXT_OK entry {s} matches no plaintext upload any more; remove it"
        )
    if unreadable:
        print("Could not read:", *unreadable, sep="\n  ")
        return 2
    if findings:
        print("Artifact encryption check failed:", *findings, sep="\n  ")
        return 1
    print(
        f"OK: every WHMCS/Zeffy upload is encrypted or allowlisted "
        f"({len(seen_plain)} allowlisted plaintext uploads)."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
