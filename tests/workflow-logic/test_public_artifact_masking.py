#!/usr/bin/env python3
"""Personal data must not reach public run artifacts or job summaries (#1919).

This repository is public: any signed-in GitHub user can download a run's
artifacts and read its job summary. Two scripts wrote client names and emails
into exactly those places:

- scripts/whmcs-tickets-export.ps1 (208 `whmcs_tickets`, 209
  `whmcs_tickets_triage`): requester `name` and `email` per ticket.
- scripts/zeffy-payments-import-draft.ps1 (213): the validation and transforms
  REPORTS repeated firstName / lastName / email in a markdown table appended to
  GITHUB_STEP_SUMMARY and in report CSVs uploaded as artifacts.

Both now mask by the shared shapes in docs/pii-classification.md: a person name
to its initial (`J***`), an email to `***@domain`. The tickets export keeps an
opt-in `-IncludePii` switch, and no workflow may pass it.

The pwsh cases run the real functions and SKIP on a host without pwsh; the
static cases always run.
"""
from __future__ import annotations

import json
import pathlib
import re
import shutil
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_report import harden_report_streams  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parents[2]
TICKETS = REPO / "scripts" / "whmcs-tickets-export.ps1"
ZEFFY = REPO / "scripts" / "zeffy-payments-import-draft.ps1"
COMMON = REPO / "scripts" / "whmcs-api-common.ps1"
WORKFLOWS = REPO / ".github" / "workflows"
PWSH = shutil.which("pwsh")

# Synthetic people only. Never put a real client in a fixture.
NAME = "Jane Doe"
EMAIL = "jane.doe@example.org"


def _read(p: pathlib.Path) -> str:
    return p.read_text(encoding="utf-8")


def _pwsh(script: str) -> str:
    r = subprocess.run(
        [PWSH, "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert r.returncode == 0, f"pwsh failed rc={r.returncode}\nstdout={r.stdout}\nstderr={r.stderr}"
    return r.stdout


# --- tickets export ---------------------------------------------------------


def test_tickets_export_masks_name_and_email_unless_include_pii():
    src = _read(TICKETS)
    name_line = re.search(r"^\s*name\s*=\s*(.+)$", src, re.M)
    email_line = re.search(r"^\s*email\s*=\s*(.+)$", src, re.M)
    assert name_line and email_line, "row construction not found in whmcs-tickets-export.ps1"
    assert "Format-MaskedName" in name_line.group(1), name_line.group(0)
    assert "Format-MaskedEmail" in email_line.group(1), email_line.group(0)
    assert "$IncludePii" in name_line.group(1) and "$IncludePii" in email_line.group(1)
    assert re.search(r"\[switch\]\$IncludePii", src), "-IncludePii must be an opt-in switch"
    # The masking helpers come from the shared classifier, dot-sourced here.
    assert "whmcs-api-common.ps1" in src


def test_no_workflow_passes_include_pii_to_a_public_export():
    offenders = []
    for wf in sorted(WORKFLOWS.glob("*.yml")):
        # Comments may say "No -IncludePii" (402, 403 do); only code counts.
        code = "\n".join(l.split("#", 1)[0] for l in _read(wf).splitlines())
        if re.search(r"-IncludePii\b", code):
            offenders.append(wf.name)
    assert not offenders, f"workflows must not pass -IncludePii (artifacts are public): {offenders}"


def test_shared_mask_shapes_are_the_ones_the_policy_documents():
    if not PWSH:
        print("SKIP: pwsh not on PATH")
        return
    out = _pwsh(
        f". '{COMMON}'; "
        f"Format-MaskedName '{NAME}'; Format-MaskedEmail '{EMAIL}'; "
        "Format-MaskedName ''; Format-MaskedEmail 'not-an-email'"
    )
    lines = [l for l in out.splitlines()]
    assert lines[0] == "J***", lines
    assert lines[1] == "***@example.org", lines
    assert lines[2] == "", lines
    assert lines[3] == "***", lines


# --- zeffy reports ----------------------------------------------------------

_HELPERS = ("Get-ReportMaskedName", "Get-ReportMaskedEmail", "Protect-ZeffyReportRow")


def _load_zeffy_helpers() -> str:
    """pwsh prelude that defines ONLY the report helpers, taken from the real
    script's AST, so the script's top-level code (which calls WHMCS) never runs."""
    names = ",".join(f"'{n}'" for n in _HELPERS)
    return (
        f"$ast = [System.Management.Automation.Language.Parser]::ParseFile('{ZEFFY}', [ref]$null, [ref]$null); "
        f"$want = @({names}); "
        "$defs = $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $want -contains $n.Name }, $true); "
        "if (@($defs).Count -ne $want.Count) { throw ('found ' + @($defs).Count + ' of ' + $want.Count + ' helpers') }; "
        "foreach ($d in $defs) { . ([scriptblock]::Create($d.Extent.Text)) }; "
    )


def test_every_zeffy_report_site_masks_before_writing():
    src = _read(ZEFFY)
    for h in _HELPERS:
        assert f"function {h}" in src, f"{h} missing from zeffy-payments-import-draft.ps1"
    # Validation report: rows are masked on entry, before the CSV, the md file
    # and the job summary are written.
    assert re.search(
        r"\$Errors\s*=\s*@\(\$Errors\s*\|\s*ForEach-Object\s*\{\s*Protect-ZeffyReportRow", src
    ), "Write-ValidationReport must mask $Errors before writing"
    # Both transforms reports export and summarize the masked copies only.
    assert "@($companyNameTransforms.ToArray()) | Export-Csv" not in src
    assert "@($personNameTransforms.ToArray()) | Export-Csv" not in src
    assert "$top = @($companyNameTransforms" not in src
    assert "$top = @($personNameTransforms" not in src
    assert re.search(r"\$maskedPerson\s*=.*Protect-ZeffyReportRow -Row \$_ -PersonValues", src)
    assert re.search(r"\$maskedCompany\s*=.*Protect-ZeffyReportRow -Row \$_", src)


def test_zeffy_report_rows_are_masked_by_the_real_helpers():
    if not PWSH:
        print("SKIP: pwsh not on PATH")
        return
    script = _load_zeffy_helpers() + (
        "$rows = @("
        f" [pscustomobject]@{{ csvRow=2; field='email'; reason='invalid'; value='{EMAIL}'; firstName='Jane'; lastName='Doe'; email='{EMAIL}'; whmcs_userid='7' }},"
        f" [pscustomobject]@{{ csvRow=3; field='lastName'; reason='digits'; value='Doe2'; firstName='Jane'; lastName='Doe2'; email='{EMAIL}'; whmcs_userid='8' }},"
        f" [pscustomobject]@{{ csvRow=4; field='companyName'; reason='quotes'; value='Helping Hands'; firstName='Jane'; lastName='Doe'; email='{EMAIL}'; whmcs_userid='9' }}"
        "); "
        "$person = [pscustomobject]@{ csvRow=5; field='firstName'; original='Jane3'; sanitized='Jane'; email='" + EMAIL + "'; whmcs_userid='10' }; "
        "$out = @($rows | ForEach-Object { Protect-ZeffyReportRow -Row $_ }) + @(Protect-ZeffyReportRow -Row $person -PersonValues); "
        "$out | ConvertTo-Json -Depth 3 -Compress; "
        # The input rows must be left untouched (the draft itself needs them raw).
        "'RAW=' + $rows[0].email"
    )
    out = _pwsh(script)
    json_line, raw_line = [l for l in out.splitlines() if l.strip()][-2:]
    data = json.loads(json_line)
    blob = json_line
    assert "jane.doe@" not in blob and "Jane" not in blob and "Doe" not in blob, blob
    assert data[0]["email"] == "***@example.org" and data[0]["value"] == "***@example.org"
    assert data[0]["firstName"] == "J***" and data[0]["lastName"] == "D***"
    assert data[1]["value"] == "D***"
    assert data[2]["value"] == "Helping Hands", "an organization name is public and stays"
    assert data[2]["whmcs_userid"] == "9", "ids stay so the row can be found in WHMCS"
    assert data[3]["original"] == "J***" and data[3]["sanitized"] == "J***"
    assert raw_line == f"RAW={EMAIL}", "Protect-ZeffyReportRow must return a copy"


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
            print(f"  FAIL {fn.__name__}: {str(e)[:400]}")
    sys.exit(1 if failed else 0)
