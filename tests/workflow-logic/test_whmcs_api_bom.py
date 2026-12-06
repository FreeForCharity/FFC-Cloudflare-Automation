"""Invoke-WhmcsApi must tolerate a leading byte-order mark on a JSON response.

After the WHMCS 9.1.2 upgrade GetActivityLog answered with a UTF-8 BOM in front of
valid JSON. Invoke-RestMethod then returns a string and ConvertFrom-Json rejects it,
which made workflow 243 (email health) unable to read the log (issue 1886).
"""

from __future__ import annotations

import pathlib
import sys

from wf_report import harden_report_streams

ROOT = pathlib.Path(__file__).resolve().parents[2]
SRC = (ROOT / "scripts" / "whmcs-api-common.ps1").read_text(encoding="utf-8")


def _string_branch() -> str:
    start = SRC.index("if ($resp -is [string]) {")
    return SRC[start : SRC.index("if (-not $transientReason)", start)]


def test_the_bom_is_stripped_before_the_json_parse():
    branch = _string_branch()
    trim = branch.index("$raw = $resp.TrimStart([char]0xFEFF)")
    parse = branch.index("$resp = $raw | ConvertFrom-Json -ErrorAction Stop")
    assert trim < parse


def test_only_the_bom_is_tolerated():
    # A broader clean-up (regex strip, Trim() of arbitrary text) could turn an HTML
    # challenge page or PHP error text into something that parses.
    branch = _string_branch()
    assert branch.count("TrimStart(") == 1
    assert "-replace" not in branch.split("ConvertFrom-Json")[0]


def test_a_response_that_still_fails_is_still_reported():
    assert "WHMCS API returned a non-JSON response:" in _string_branch()


if __name__ == "__main__":
    harden_report_streams()
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"  PASS {name}")
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print(f"  FAIL {name}: {exc}")
    sys.exit(1 if failed else 0)
