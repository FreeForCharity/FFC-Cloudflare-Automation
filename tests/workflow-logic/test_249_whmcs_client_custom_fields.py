"""Unit tests for scripts/whmcs_client_custom_fields.py (workflow 249).

They pin the join of GetClientsDetails values with the add-on's field names, that only
public-by-name fields print a value (the repository and its logs are public), that e-mail
addresses and phone numbers inside a printed value are masked, and that the workflow stays
read-only on the ungated read lane. No network.
"""

from __future__ import annotations

import importlib.util
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_report import harden_report_streams

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "whmcs_client_custom_fields.py"
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "249-whmcs-client-custom-fields.yml"
spec = importlib.util.spec_from_file_location("client_custom_fields", SCRIPT)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

DEFS = [
    {"id": 5, "fieldname": "EIN (IRS tax ID)", "fieldtype": "text", "sortorder": 0},
    {"id": 6, "fieldname": "Mission statement", "fieldtype": "textarea", "sortorder": 1},
    {"id": 7, "fieldname": "Officer 1 email", "fieldtype": "text", "sortorder": 2},
    {"id": 8, "fieldname": "Website URL", "fieldtype": "text", "sortorder": 3},
    {"id": 9, "fieldname": "Board member LinkedIn URL", "fieldtype": "text", "sortorder": 4},
    {"id": 10, "fieldname": "Internal note", "fieldtype": "text", "sortorder": 5, "adminonly": "on"},
]


def report(values):
    return mod.build_report(74, DEFS, mod.client_values({"result": "success", "customfields": values}))


def by_id(rep):
    return {f["id"]: f for f in rep["fields"]}


def test_empty_fields_are_named():
    rep = report([{"id": 5, "value": ""}, {"id": 6, "value": "Help kids"}])
    assert "5: EIN (IRS tax ID)" in rep["emptyFields"]
    assert by_id(rep)[5]["state"] == "empty"
    assert by_id(rep)[6] == {"id": 6, "name": "Mission statement", "type": "textarea", "state": "set", "value": "Help kids"}


def test_a_field_missing_from_the_values_counts_as_empty():
    rep = report([])
    assert rep["emptyCount"] == len(DEFS)


def test_personal_fields_never_print_a_value():
    rep = report([
        {"id": 7, "value": "jane@example.org"},
        {"id": 9, "value": "https://linkedin.com/in/jane"},
        {"id": 10, "value": "call her"},
    ])
    f = by_id(rep)
    for fid in (7, 9, 10):
        assert f[fid]["state"] == "set, hidden"
        assert "value" not in f[fid]
    text = mod.markdown(rep)
    assert "jane" not in text and "call her" not in text


def test_contact_details_inside_a_public_value_are_masked():
    rep = report([{"id": 6, "value": "Write info@wonder.org or call (818) 231-0235."}])
    value = by_id(rep)[6]["value"]
    assert "@" not in value and "231-0235" not in value
    assert "[email hidden]" in value and "[phone hidden]" in value


def test_an_empty_rendered_link_is_empty_and_a_set_one_is_its_url():
    rep = report([
        {"id": 8, "value": '<a href="" target="_blank"></a>'},
        {"id": 6, "value": '<a href="https://wonder.org/" target="_blank">https://wonder.org/</a>'},
    ])
    assert by_id(rep)[8]["state"] == "empty"
    assert by_id(rep)[6]["value"] == "https://wonder.org/"


def test_the_ein_prints():
    assert by_id(report([{"id": 5, "value": "82-5116959"}]))[5]["value"] == "82-5116959"


def test_values_nested_under_client_and_customfield_are_read():
    assert mod.client_values({"client": {"customfields": {"customfield": [{"id": 5, "value": "x"}]}}}) == {"5": "x"}


def test_values_without_a_definition_are_reported_by_id_only():
    rep = report([{"id": 99, "value": "secret"}])
    assert rep["valuesWithoutDefinition"] == ["99"]
    assert "secret" not in str(rep)


def test_a_bad_client_id_is_refused_before_any_call():
    assert mod.main(["--client-id", "7; rm"]) == 1


def test_workflow_is_read_only_on_the_ungated_lane():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "environment: whmcs-prod-read" in text
    assert "environment: whmcs-prod\n" not in text
    assert "scope: read" in text and "READ_ALL_FFC_AZURE_KV_CLIENT_ID" in text
    assert "read-all-ffc-whmcs-adminapi-read-key" in text and "wr-all" not in text
    assert "FFC_ADMIN_API_KEY_ID: read" in text
    for line in text.splitlines():
        if "${{ inputs." in line:
            assert line.lstrip().startswith(("run-name:", "group:", "CLIENT_ID:")), line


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
