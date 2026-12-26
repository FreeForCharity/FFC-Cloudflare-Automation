"""Guards for the Sites List's EIN Status column (Clarke 2026-12-14).

`scripts/sites-list-ein-status.mjs` turns 237's PII-free report into one public
label per site. The site list and ffcadmin.org are public, so the guards here
pin what may and may not reach the file:

  * labels only, never an EIN (the report carries none, and the output must not
    invent one from anywhere);
  * a reinstated org on the revocation list that is in Pub 78 reads Valid
    (237's label already prefers Pub 78; the label map must not undo it);
  * the live application speaks for a domain, the site's own EIN fills in only
    when the application has none;
  * no report, or IRS lists not loaded -> the files are left alone;
  * 703 dispatches 237, downloads its report and runs the step, and the
    generator carries last week's values over.

Run: python3 tests/workflow-logic/test_703_sites_list_ein_status.py
"""

from __future__ import annotations

import csv
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_extract import load_workflow  # noqa: E402
from wf_report import harden_report_streams  # noqa: E402

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
LIB = REPO_ROOT / "scripts" / "sites-list-ein-status.mjs"
GENERATOR = REPO_ROOT / "scripts" / "update-sites-data.mjs"
CALLEE = REPO_ROOT / "scripts" / "whmcs-application-ein-check.ps1"
NODE = shutil.which("node") or "node"


def _node(expr_body: str, payload: object) -> object:
    code = (
        f"import({json.dumps(LIB.as_uri())}).then((l)=>{{"
        "const input=JSON.parse(process.argv[1]);"
        f"{expr_body}"
        "}).catch((e)=>{console.error(e);process.exit(2);});"
    )
    proc = subprocess.run(
        [NODE, "-e", code, json.dumps(payload)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    if proc.returncode != 0:
        raise AssertionError(f"node failed (rc={proc.returncode}): {proc.stderr}")
    return json.loads(proc.stdout)


def labels(report: dict) -> dict:
    return _node(
        "process.stdout.write(JSON.stringify(Object.fromEntries(l.statusByDomain(input))));",
        report,
    )


def app(domain, irs="pub78", status="Active", order="1", has_ein=True, revoked="", finding="ok"):
    return {
        "order_id": order,
        "status": status,
        "domain": domain,
        "has_ein": has_ein,
        "irs": irs,
        "irs_revoked_on": revoked,
        "finding": finding,
    }


def test_labels_for_each_irs_result():
    got = labels(
        {
            "applications": [
                app("a.org"),
                app("b.org", irs="revoked", revoked="15-MAY-2026", finding="revoked"),
                app("c.org", irs="not listed", finding="not in Pub 78"),
                app("d.org", irs="not listed", finding="in no IRS list or ProPublica"),
                app("e.org", irs="", has_ein=False, finding="no EIN on the application"),
                app("f.org", irs="not checked", finding="IRS lists not checked"),
            ]
        }
    )
    assert got == {
        "a.org": "Valid (Pub 78)",
        "b.org": "Revoked 2026-05-15",
        "c.org": "Not in Pub 78",
        "d.org": "Not found at IRS",
        "e.org": "No EIN on file",
    }, got


def test_the_live_application_speaks_for_the_domain():
    got = labels(
        {
            "applications": [
                app("x.org", irs="revoked", status="Cancelled", order="9", revoked="15-MAY-2022"),
                app("x.org", irs="pub78", status="Active", order="3"),
            ]
        }
    )
    assert got == {"x.org": "Valid (Pub 78)"}, got


def test_site_ein_fills_in_when_there_is_no_application_or_no_ein():
    got = labels(
        {
            "applications": [app("y.org", irs="", has_ein=False)],
            "site_checks": [
                {"domain": "y.org", "site_shows_ein": True, "irs": "pub78", "irs_revoked_on": ""},
                {
                    "domain": "z.org",
                    "site_shows_ein": True,
                    "irs": "revoked",
                    "irs_revoked_on": "15-FEB-2026",
                },
                {"domain": "w.org", "site_shows_ein": False, "irs": "", "irs_revoked_on": ""},
            ],
        }
    )
    assert got == {"y.org": "Valid (Pub 78)", "z.org": "Revoked 2026-02-15"}, got


def test_237_prefers_pub78_over_a_blank_reinstatement():
    # The revocation list keeps some reinstated orgs with a blank reinstatement
    # date (Hollywood-Sunset Free Clinic, Friends of Mar Vista Library). If the
    # label said revoked for those, the public page would wrongly say so.
    src = CALLEE.read_text(encoding="utf-8")
    assert "if ($Status.Revoked -and -not $Status.InPub78) { return 'revoked' }" in src


def test_site_checks_write_no_ein():
    src = CALLEE.read_text(encoding="utf-8")
    block = src.split("$siteChecks = @(", 1)[1].split("$report = [ordered]@{", 1)[0]
    row = re.split(r"\n\s*\}\s*\n", block.split("[pscustomobject][ordered]@{", 1)[1], maxsplit=1)[0]
    keys = set(re.findall(r"^\s*([a-z_]+)\s*=", row, re.M))
    assert keys == {"domain", "site_repo", "site_shows_ein", "irs", "irs_revoked_on"}, keys
    assert "site_checks" in src.split("$report = [ordered]@{", 1)[1].split("}", 1)[0]


def _run_cli(tmp: pathlib.Path, report: dict | None) -> tuple[list[dict], str]:
    rows = [
        {"Domain": "a.org", "Status": "Active"},
        {"Domain": "a.com", "Status": "Active"},
        {"Domain": "q.org", "Status": "Active", "EIN Status": "Valid (Pub 78)", "EIN Checked": "2026-12-07"},
    ]
    csv_path, json_path = tmp / "sites_list.csv", tmp / "sites_list.json"
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["Domain", "Status", "EIN Status", "EIN Checked"])
        w.writeheader()
        w.writerows(rows)
    json_path.write_text(json.dumps(rows), encoding="utf-8")
    rpt = tmp / "report.json"
    if report is not None:
        rpt.write_text(json.dumps(report), encoding="utf-8")
    proc = subprocess.run(
        [NODE, str(LIB), "--report", str(rpt), "--csv", str(csv_path), "--json", str(json_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=REPO_ROOT,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    with csv_path.open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh)), proc.stdout


def _csv_libs_available() -> bool:
    return (REPO_ROOT / "node_modules" / "csv-parse").exists()


def test_cli_writes_labels_and_dates_and_pairs_com_with_org():
    if not _csv_libs_available():
        print("    (skipped: npm install csv-parse csv-stringify to run)")
        return
    with tempfile.TemporaryDirectory() as d:
        out, _ = _run_cli(
            pathlib.Path(d),
            {
                "generated_at": "2026-12-14T09:00:00Z",
                "irs_lists_loaded": True,
                "applications": [app("a.org")],
            },
        )
    by = {r["Domain"]: r for r in out}
    assert by["a.org"]["EIN Status"] == "Valid (Pub 78)" and by["a.org"]["EIN Checked"] == "2026-12-14"
    assert by["a.com"]["EIN Status"] == "Valid (Pub 78)"
    # A run with a report clears a domain the report no longer speaks for.
    assert by["q.org"]["EIN Status"] == "" and by["q.org"]["EIN Checked"] == ""
    assert not any(re.search(r"\d{2}-?\d{7}", v or "") for r in out for v in r.values())


def test_cli_leaves_the_files_alone_without_a_usable_report():
    if not _csv_libs_available():
        print("    (skipped: npm install csv-parse csv-stringify to run)")
        return
    for report in (None, {"irs_lists_loaded": False, "applications": [app("a.org")]}):
        with tempfile.TemporaryDirectory() as d:
            out, stdout = _run_cli(pathlib.Path(d), report)
        assert "::warning::" in stdout, stdout
        assert {r["Domain"]: r["EIN Status"] for r in out} == {
            "a.org": "",
            "a.com": "",
            "q.org": "Valid (Pub 78)",
        }, out


def test_generator_carries_last_weeks_ein_columns():
    src = GENERATOR.read_text(encoding="utf-8")
    assert "newItem['EIN Status'] = manualEntry['EIN Status'] || '';" in src
    assert "newItem['EIN Checked'] = manualEntry['EIN Checked'] || '';" in src


def test_703_dispatches_237_and_runs_the_step_before_the_pr():
    steps = load_workflow("703-sites-list-generate.yml")["jobs"]["generate"]["steps"]
    names = [s.get("name", "") for s in steps]
    collect = next(s for s in steps if s.get("name", "").startswith("Collect export artifacts"))
    assert "237-whmcs-application-ein-check.yml" in collect["run"].split("for wf in", 1)[1].split(";", 1)[0]
    assert re.search(
        r"download_latest\s+237-whmcs-application-ein-check\.yml\s+application-ein-check\s+"
        r"tmp_data/application-ein-check",
        collect["run"],
    )
    i = names.index("Add EIN status to the sites list")
    assert i > names.index("Generate sites list (CSV + JSON)")
    assert i < names.index("Open data update PR")
    assert "tmp_data/application-ein-check/application-ein-check.json" in steps[i]["run"]


def test_237_is_still_ungated_for_703_to_dispatch():
    # 703 waits on 237 with `gh run watch`; a reviewer gate on 237 would park it.
    jobs = load_workflow("237-whmcs-application-ein-check.yml")["jobs"]
    envs = {j.get("environment") for j in jobs.values()} - {None}
    assert envs == {"whmcs-prod-read"}, envs


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_")]

if __name__ == "__main__":
    harden_report_streams()
    failures = 0
    for t in TESTS:
        try:
            t()
            print(f"  PASS {t.__name__}")
        except AssertionError as e:
            failures += 1
            print(f"  FAIL {t.__name__}: {str(e)[:400]}")
        except Exception as e:  # noqa: BLE001
            failures += 1
            print(f"  FAIL {t.__name__}: {type(e).__name__}: {str(e)[:400]}")
    sys.exit(1 if failures else 0)
