"""Unit tests for the 228 fraud-review decision function (pwsh).

Exercises Get-FraudReviewRecommendation in scripts/fraudlabspro-api-common.ps1 — the pure policy
that turns a WHMCS order status + FraudLabs Pro verdict into a recommended action (issue #813). The
function is the one place a false positive is distinguished from real fraud, so its table is locked
down here rather than left to surface as a mis-cleared (or mis-held) charity order in production.

Skipped when pwsh is unavailable (local sandboxes); always runs in CI (ubuntu-latest ships
PowerShell). Mirrors test_720_owner_parse.py.
"""

from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_report import harden_report_streams

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
COMMON = REPO_ROOT / "scripts" / "fraudlabspro-api-common.ps1"


def recommend(
    whmcs_status: str, fraudlabs_status: str, amount: str, amount_known: bool | None = None
) -> str:
    """Dot-source the shipped script and return the Recommendation for one scenario."""
    known = "" if amount_known is None else f" -AmountKnown ${str(amount_known).lower()}"
    script = (
        f". '{COMMON}'; "
        f"$r = Get-FraudReviewRecommendation "
        f"-WhmcsStatus '{whmcs_status}' -FraudLabsStatus '{fraudlabs_status}' -Amount {amount}{known}; "
        f"Write-Output \"REC=$($r.Recommendation)\""
    )
    proc = subprocess.run(
        ["pwsh", "-NoProfile", "-Command", script],
        capture_output=True,
        text=True, encoding="utf-8",
        timeout=120,
    )
    if proc.returncode != 0:
        raise AssertionError(f"pwsh exited {proc.returncode}: {proc.stderr}")
    for line in proc.stdout.splitlines():
        if line.startswith("REC="):
            return line[len("REC=") :].strip()
    raise AssertionError(f"no REC= line in output: {proc.stdout!r}")


def test_fraud_approve_zero_dollar_recommends_clear():
    # The order-793 case: FraudLabs APPROVE on a $0 onboarding order held in WHMCS Fraud.
    assert recommend("Fraud", "APPROVE", "0") == "clear-recommended"


def test_approve_status_is_case_insensitive():
    assert recommend("Fraud", "approve", "0") == "clear-recommended"


def test_fraud_approve_nonzero_amount_needs_manual_review():
    # A non-$0 order is not the free onboarding pattern — never auto-cleared.
    assert recommend("Fraud", "APPROVE", "49.99") == "review-manually"


def test_fraud_approve_unknown_amount_needs_manual_review():
    # A missing/unparseable amount must NOT be treated as $0 — stay conservative (Copilot #817).
    assert recommend("Fraud", "APPROVE", "0", amount_known=False) == "review-manually"


def test_fraud_reject_holds_for_human():
    assert recommend("Fraud", "REJECT", "0") == "hold-for-human"


def test_fraud_review_verdict_needs_manual_review():
    assert recommend("Fraud", "REVIEW", "0") == "review-manually"


def test_fraud_no_verdict_needs_manual_review():
    assert recommend("Fraud", "", "0") == "review-manually"


def test_non_fraud_status_is_no_action():
    # Only orders WHMCS is actually holding in Fraud status are in scope for a clear.
    assert recommend("Pending", "APPROVE", "0") == "no-action"
    assert recommend("Active", "APPROVE", "0") == "no-action"


def signal(response_json: str) -> dict:
    """Dot-source the shipped script and return Get-FraudLabsSignal's output for one response."""
    script = (
        f". '{COMMON}'; "
        "$resp = if ($env:FLP_JSON) { $env:FLP_JSON | ConvertFrom-Json } else { $null }; "
        "Get-FraudLabsSignal $resp | ConvertTo-Json -Compress"
    )
    env = dict(os.environ)
    env["FLP_JSON"] = response_json
    proc = subprocess.run(
        ["pwsh", "-NoProfile", "-Command", script],
        capture_output=True,
        text=True, encoding="utf-8",
        timeout=120,
        env=env,
    )
    if proc.returncode != 0:
        raise AssertionError(f"pwsh exited {proc.returncode}: {proc.stderr}")
    lines = [ln for ln in proc.stdout.splitlines() if ln.startswith("{")]
    if not lines:
        raise AssertionError(f"no JSON in output: {proc.stdout!r}")
    return json.loads(lines[-1])


# A v2/order/result response shaped like order 894's (2026-12-05): held by the
# "Visitor IP Address EQUALS Anonymous Proxy" rule. The identifying values are fakes,
# and they are what the next test proves never reach the public review table.
ORDER_894_LIKE = json.dumps({
    "fraudlabspro_status": "REVIEW",
    "fraudlabspro_score": 79,
    "fraudlabspro_rules": ["Visitor IP Address EQUALS to Anonymous Proxy"],
    "ip_geolocation": {
        "ip": "203.0.113.77", "country_code": "us", "city": "Testville",
        "isp_name": "Example Mobile Inc.", "domain": "example-mobile.test",
        "usage_type": "Mobile ISP", "is_proxy": True, "proxy_type": "RES",
        "is_in_blacklist": False,
    },
    "billing_address": {"is_ip_country_match": True, "distance_in_km": 61},
    "email_address": {"is_free": True, "is_in_blacklist": False,
                      "email_domain": "applicant-mail.test"},
})


def test_signal_names_the_rule_and_the_proxy_reason():
    s = signal(ORDER_894_LIKE)
    assert s["Rules"] == "Visitor IP Address EQUALS to Anonymous Proxy"
    assert s["IpProxy"] == "yes" and s["IpProxyType"] == "RES"
    assert s["IpUsageType"] == "Mobile ISP" and s["IpCountry"] == "US"
    assert s["FreeEmail"] == "yes" and s["CountryMatch"] == "yes"
    assert s["Summary"].startswith("rules: Visitor IP Address EQUALS to Anonymous Proxy")
    assert "proxy IP (RES, Mobile ISP)" in s["Summary"]
    assert "outside the US" not in s["Summary"]


def test_signal_never_carries_identifying_values():
    # The review CSV and step summary are public Actions output (#1445).
    out = json.dumps(signal(ORDER_894_LIKE))
    for secret in ("203.0.113.77", "Testville", "Example Mobile", "example-mobile.test",
                   "applicant-mail.test", "61"):
        assert secret not in out, f"{secret!r} leaked into the signal: {out}"


def test_signal_flags_a_non_us_ip_and_object_shaped_rules():
    s = signal(json.dumps({
        "fraudlabspro_rules": [{"rule": "Country NOT EQUALS US"}],
        "ip_geolocation": {"country_code": "NP", "usage_type": "Fixed Line ISP", "is_proxy": False},
        "billing_address": {"is_ip_country_match": False},
    }))
    assert s["Rules"] == "Country NOT EQUALS US"
    assert "IP outside the US (NP)" in s["Summary"]
    assert "IP country differs from address" in s["Summary"]
    assert "proxy IP" not in s["Summary"]


def test_signal_cells_cannot_break_the_markdown_table():
    s = signal(json.dumps({"fraudlabspro_rules": ["a | b\nc `d` <e>"],
                           "ip_geolocation": {"country_code": "U|S"}}))
    assert "|" not in s["Rules"] and "\n" not in s["Rules"] and "`" not in s["Rules"]
    assert s["IpCountry"] == ""


def test_signal_degrades_to_blanks_without_a_response():
    s = signal("")
    assert all(v == "" for v in s.values()), s


def test_signal_rule_objects_and_strings_cannot_carry_identifiers():
    s = signal(json.dumps({"fraudlabspro_rules": [
        {"rule_name": "Velocity", "matched_value": "203.0.113.9 bob@example.test"},
        "Email contains bob@example.test",
        "Visitor IP Address EQUALS 198.51.100.4",
        "IP EQUALS 2001:db8::1",
    ]}))
    for secret in ("203.0.113.9", "bob@example.test", "198.51.100.4", "2001:db8::1"):
        assert secret not in json.dumps(s), f"{secret!r} leaked: {s}"
    # A bare name ("Velocity") has no '<field> <operator> <value>' shape, so it is withheld too:
    # unrecognised rule text defaults to withheld rather than echoed.
    assert s["Rules"].startswith("(rule text withheld: unrecognised shape); (rule text withheld")


def test_signal_not_available_location_is_not_foreign():
    s = signal(json.dumps({"ip_geolocation": {"country_code": "NA", "usage_type": "NA"}}))
    assert s["IpCountry"] == "" and s["IpUsageType"] == ""
    assert "outside the US" not in s["Summary"]


def test_signal_reads_a_flat_v1_shaped_result():
    # The WHMCS module screens through v1, and a stored result can come back flat under the v1
    # names WHMCS shows on the order page (2026-12-05: a live run left every v2-name column empty).
    s = signal(json.dumps({
        "fraudlabspro_status": "REVIEW", "ip_country": "US", "ip_usage_type": "Mobile ISP",
        "is_proxy_ip_address": "Y", "is_ip_blacklist": "N", "is_country_match": "Y",
        "is_free_email": "Y", "is_email_blacklist": "N", "ip_address": "203.0.113.5",
    }))
    assert s["IpProxy"] == "yes" and s["IpUsageType"] == "Mobile ISP" and s["IpCountry"] == "US"
    assert s["FreeEmail"] == "yes" and s["CountryMatch"] == "yes" and s["IpBlacklisted"] == "no"
    assert s["Summary"] == "proxy IP (Mobile ISP); free email"
    assert "203.0.113.5" not in json.dumps(s)


def stored(raw: str) -> dict:
    """Parse a stored WHMCS fraudoutput, then return the signal and the value-free shape."""
    script = (
        f". '{COMMON}'; "
        "$o = ConvertFrom-StoredFraudOutput $env:FLP_RAW; "
        "@{ signal = (Get-FraudLabsSignal $o); shape = (Get-StoredFraudOutputShape $env:FLP_RAW) } "
        "| ConvertTo-Json -Compress -Depth 4"
    )
    env = dict(os.environ)
    env["FLP_RAW"] = raw
    proc = subprocess.run(
        ["pwsh", "-NoProfile", "-Command", script],
        capture_output=True, text=True, encoding="utf-8", timeout=120, env=env,
    )
    if proc.returncode != 0:
        raise AssertionError(f"pwsh exited {proc.returncode}: {proc.stderr}")
    lines = [ln for ln in proc.stdout.splitlines() if ln.startswith("{")]
    if not lines:
        raise AssertionError(f"no JSON in output: {proc.stdout!r}")
    return json.loads(lines[-1])


V1_STORED = {
    "ip_country": "US", "ip_usage_type": "Mobile ISP", "is_proxy_ip_address": "Y",
    "is_free_email": "Y", "is_country_match": "Y", "ip_address": "203.0.113.9",
    "ip_isp_name": "Example Mobile Inc.", "ip_city": "Testville",
    "fraudlabspro_status": "REVIEW", "fraudlabspro_score": "79",
}


def test_stored_json_fraudoutput_yields_the_reasons_without_identifiers():
    # The order/result API returns every detail group empty on FFC's plan (2026-12-05); WHMCS's
    # stored result is the source. Its raw text carries the IP and ISP, which must not survive.
    r = stored(json.dumps(V1_STORED))
    assert r["signal"]["Summary"] == "proxy IP (Mobile ISP); free email"
    assert r["shape"] == "json with 10 field(s)"
    out = json.dumps(r)
    for leak in ("203.0.113.9", "Example Mobile", "Testville"):
        assert leak not in out, f"{leak!r} leaked: {out}"


def test_stored_html_encoded_and_line_shaped_fraudoutput_parse():
    html = json.dumps(V1_STORED).replace('"', "&quot;")
    assert stored(html)["signal"]["IpProxy"] == "yes"
    lines = "\n".join(f"{k} => {v}" for k, v in V1_STORED.items())
    r = stored(lines)
    assert r["signal"]["Summary"] == "proxy IP (Mobile ISP); free email"
    assert r["shape"].startswith("lines with ")


def test_unparseable_or_empty_fraudoutput_degrades_to_blank():
    for raw in ("", "   ", "{not json", "plain text with no keys"):
        r = stored(raw)
        assert r["signal"]["Summary"] == "", raw
        assert "not json" not in r["shape"] and "plain text" not in r["shape"], r["shape"]
    assert stored("")["shape"] == "empty"


def test_rule_operands_that_could_be_personal_data_are_withheld():
    s = signal(json.dumps({"fraudlabspro_rules": [
        "Phone EQUALS 555-867-5309",
        "Customer Name EQUALS John Smith",
        "Billing street EQUALS Elm Street Springfield",
        "Visitor IP EQUALS 2001:db8::",
        "Visitor IP Address EQUALS to Anonymous Proxy",
        "Fraud Score GREATER THAN 80",
        "Billing City = Springfield",
        "Billing Name MATCHES John Smith",
        "Distance BETWEEN 100 AND 500",
        "Username John.Smith",
        "IP Usage Type EQUALS to Data Center/Web Hosting/Transit",
    ]}))
    out = json.dumps(s)
    for leak in ("5309", "John Smith", "Elm Street", "2001:db8", "Springfield", "John.Smith", "500"):
        assert leak not in out, f"{leak!r} leaked: {out}"
    assert "Visitor IP Address EQUALS to Anonymous Proxy" in s["Rules"]
    assert "Fraud Score GREATER THAN 80" in s["Rules"]
    assert "Customer Name EQUALS (value withheld)" in s["Rules"]
    assert "Billing City = (value withheld)" in s["Rules"]
    assert "(rule text withheld: unrecognised shape)" in s["Rules"]
    assert "IP Usage Type EQUALS to Data Center/Web Hosting/Transit" in s["Rules"]


def test_usage_type_outside_the_fraudlabs_vocabulary_is_dropped():
    bad = signal(json.dumps({"ip_usage_type": "John Smith Residence Unit 4B", "is_proxy_ip_address": "Y"}))
    assert bad["IpUsageType"] == "" and "John" not in json.dumps(bad)
    good = signal(json.dumps({"ip_usage_type": "Fixed Line ISP/Mobile ISP"}))
    assert good["IpUsageType"] == "Fixed Line ISP/Mobile ISP"
    dc = signal(json.dumps({"ip_usage_type": "Data Center/Web Hosting/Transit"}))
    assert dc["IpUsageType"] == "Data Center/Web Hosting/Transit"


def row_fallback(row: dict, api: dict | None) -> dict | None:
    script = (
        f". '{COMMON}'; "
        "$row = $env:FLP_ROW | ConvertFrom-Json; "
        "$api = if ($env:FLP_API) { $env:FLP_API | ConvertFrom-Json } else { Get-FraudLabsSignal $null }; "
        "$r = Get-StoredFraudSignalFromRow -Row $row -ApiSignal $api; "
        "if ($null -eq $r) { 'NULL' } else { $r | ConvertTo-Json -Compress }"
    )
    env = dict(os.environ)
    env["FLP_ROW"] = json.dumps(row)
    env["FLP_API"] = json.dumps(api) if api else ""
    proc = subprocess.run(["pwsh", "-NoProfile", "-Command", script], capture_output=True,
                          text=True, encoding="utf-8", timeout=120, env=env)
    if proc.returncode != 0:
        raise AssertionError(f"pwsh exited {proc.returncode}: {proc.stderr}")
    last = [ln for ln in proc.stdout.splitlines() if ln.strip()][-1]
    return None if last == "NULL" else json.loads(last)


def test_review_falls_back_to_stored_columns_when_the_api_gives_nothing():
    row = {"id": "1", "fraud_flagged_because": "proxy IP (Mobile ISP); free email",
           "fraud_ip_usage_type": "Mobile ISP", "fraud_ip_proxy": "yes"}
    r = row_fallback(row, None)
    assert r and r["Summary"] == "proxy IP (Mobile ISP); free email" and r["IpProxy"] == "yes"
    # Nothing against the order still carries its detail columns (empty summary).
    r = row_fallback({"id": "2", "fraud_ip_country": "US", "fraud_ip_usage_type": "Residential",
                      "fraud_flagged_because": ""}, None)
    assert r and r["IpCountry"] == "US" and r["Summary"] == ""
    # The API wins when it carried anything; a row with no stored columns gives no fallback.
    assert row_fallback(row, {"Summary": "free email", "FreeEmail": "yes"}) is None
    assert row_fallback({"id": "3"}, None) is None
    # A partial API answer with no reason ('no', 'US') must not hide the stored reasons.
    r = row_fallback(row, {"Summary": "", "Rules": "", "FreeEmail": "no", "IpCountry": "US"})
    assert r and r["Summary"] == "proxy IP (Mobile ISP); free email"


EXPORTER = REPO_ROOT / "scripts" / "whmcs-orders-export.ps1"


def test_the_export_never_writes_or_logs_the_raw_stored_result():
    # The raw fraudoutput carries IP, email and city. Only Get-FraudLabsSignal's coarse fields
    # may leave the export: no column may hold it, and no log line may name the raw variable.
    import re
    text = EXPORTER.read_text(encoding="utf-8")
    assert "$rawFraud" in text and "Get-StoredFraudOutputShape $rawFraud" in text, "anchor moved"
    emitters = [ln for ln in text.splitlines()
                if re.search(r"\b(Write-Host|Write-Output|Write-Information|Write-Warning|Write-Error)\b", ln)]
    assert emitters, "no log lines found -- the scan is not looking"
    for ln in emitters:
        assert "rawFraud" not in ln and "fraudoutput" not in ln.lower(), f"raw result logged: {ln.strip()}"
    literal = text[text.index("[pscustomobject]@{"):]
    literal = literal[: literal.index("\n        }")]
    assert not re.search(r"^\s*fraudoutput\s*=", literal, re.MULTILINE | re.IGNORECASE)
    assert "$rawFraud" not in literal and "$o.fraudoutput" not in literal


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_")]

if __name__ == "__main__":
    harden_report_streams()
    if shutil.which("pwsh") is None:
        print("  SKIP all (pwsh not installed in this environment; runs in CI)")
        sys.exit(0)
    failures = 0
    for t in TESTS:
        try:
            t()
            print(f"  PASS {t.__name__}")
        except AssertionError as e:
            failures += 1
            print(f"  FAIL {t.__name__}: {str(e)[:400]}")
    sys.exit(1 if failures else 0)
