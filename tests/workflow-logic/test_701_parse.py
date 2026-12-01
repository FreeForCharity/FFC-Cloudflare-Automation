"""Unit tests for the 701 website-provision resolve/parse script.

Covers the three event paths (workflow_dispatch, repository_dispatch,
issues) end to end at the parse level — the layer where every prior
silent failure in this workflow started (refs issue #419).
"""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_extract import child_env, step_github_script
from wf_report import harden_report_streams

HARNESS = pathlib.Path(__file__).resolve().parent / "harness" / "github_script_shim.mjs"


def run_parse(context: dict, **extra_env: str) -> dict:
    script = step_github_script("701-website-provision.yml", "resolve", "Parse Website Request")
    with tempfile.TemporaryDirectory() as td:
        script_file = pathlib.Path(td) / "script.js"
        context_file = pathlib.Path(td) / "context.json"
        script_file.write_text(script, encoding="utf-8")
        context_file.write_text(json.dumps(context), encoding="utf-8")
        proc = subprocess.run(
            ["node", str(HARNESS)],
            env=child_env(
                TEST_SCRIPT_FILE=str(script_file), TEST_CONTEXT_FILE=str(context_file), **extra_env
            ),
            capture_output=True,
            text=True, encoding="utf-8",
            timeout=60,
        )
    if proc.returncode != 0:
        raise AssertionError(f"harness crashed: {proc.stderr}")
    return json.loads(proc.stdout.strip().splitlines()[-1])


def ctx(event_name: str, payload: dict, actor: str = "test-actor") -> dict:
    return {
        "eventName": event_name,
        "actor": actor,
        "payload": payload,
        "repo": {"owner": "FreeForCharity", "repo": "FFC-Cloudflare-Automation"},
    }


def test_manual_dispatch_valid_domain():
    r = run_parse(ctx("workflow_dispatch", {"inputs": {"domain": "example.org"}}))
    assert r["failed"] is None, r
    assert r["threw"] is None, r
    assert r["outputs"]["domain"] == "example.org", r
    assert r["outputs"]["repo_name"] == "FFC-EX-example.org", r
    assert r["outputs"].get("skip") != "true", r
    # Manual runs must never try to comment on a (nonexistent) issue.
    assert r["outputs"]["post_comments"] == "false", r


def test_manual_dispatch_strips_scheme_and_www():
    r = run_parse(ctx("workflow_dispatch", {"inputs": {"domain": "https://www.example.org/"}}))
    assert r["failed"] is None, r
    assert r["outputs"]["domain"] == "example.org", r


def test_repository_dispatch_reads_client_payload():
    payload = {
        "action": "ffcadmin-website-provision",
        "client_payload": {
            "domain": "charity.org",
            "technical_poc_github_username": "@some-user",
            "charity_title": "Some Charity",  # extra keys must be ignored, not fatal
            "ffcadmin_issue": 123,  # non-string values must coerce safely
        },
    }
    r = run_parse(ctx("repository_dispatch", payload))
    assert r["failed"] is None, r
    assert r["threw"] is None, r
    assert r["outputs"]["domain"] == "charity.org", r
    assert r["outputs"]["repo_name"] == "FFC-EX-charity.org", r
    assert r["outputs"]["technical_poc_github_username"] == "some-user", r
    assert r["outputs"]["post_comments"] == "false", r


def test_repository_dispatch_missing_domain_fails_loudly():
    r = run_parse(ctx("repository_dispatch", {"client_payload": {"sponsor": "someone"}}))
    assert r["failed"] is not None and "Missing required field: domain" in r["failed"], r


def test_repository_dispatch_empty_payload_fails_loudly():
    r = run_parse(ctx("repository_dispatch", {}))
    assert r["failed"] is not None and "Missing required field: domain" in r["failed"], r
    assert r["threw"] is None, r


def test_issues_event_non_website_request_skips():
    payload = {
        "issue": {
            "number": 42,
            "title": "Unrelated bug report",
            "body": "something else",
            "labels": [],
            "user": {"login": "reporter"},
        }
    }
    r = run_parse(ctx("issues", payload))
    assert r["outputs"].get("skip") == "true", r
    assert r["outputs"].get("post_comments") == "false", r
    assert r["failed"] is None, r


def test_manual_dispatch_carries_domain_registrar():
    r = run_parse(
        ctx(
            "workflow_dispatch",
            {"inputs": {"domain": "example.org", "domain_registrar": "Wix"}},
        )
    )
    assert r["failed"] is None, r
    assert r["outputs"]["domain_registrar"] == "Wix", r


def test_domain_registrar_defaults_to_empty_when_absent():
    # The field is optional; omitting it must not fail the parse.
    r = run_parse(ctx("workflow_dispatch", {"inputs": {"domain": "example.org"}}))
    assert r["failed"] is None, r
    assert r["outputs"]["domain_registrar"] == "", r


def test_domain_registrar_label_matches_the_issue_template():
    # The issue path reads this field by its rendered label. If the template
    # label and the extractSection() argument ever drift apart the field
    # silently parses as empty -- which is exactly how a Wix domain would slip
    # through intake unnoticed, the failure this field exists to prevent.
    import re

    import yaml

    root = pathlib.Path(__file__).resolve().parents[2]
    label = "Domain Registrar (who holds the domain today)"

    workflow = (root / ".github" / "workflows" / "701-website-provision.yml").read_text(
        encoding="utf-8"
    )
    assert f"extractSection('{label}')" in workflow, "parser does not read the registrar label"

    template = yaml.safe_load(
        (root / ".github" / "ISSUE_TEMPLATE" / "02-website-request.yml").read_text(
            encoding="utf-8"
        )
    )
    fields = [
        b for b in template["body"] if b.get("type") in ("input", "dropdown", "textarea")
    ]
    field = next(
        (f for f in fields if f["attributes"].get("label") == label), None
    )
    assert field is not None, f"issue template is missing the {label!r} field"

    # The option list must stay in sync with the registrar families the inbound
    # preflight knows how to classify.
    options = " ".join(field["attributes"]["options"]).lower()
    for family in ("wix", "squarespace", "godaddy"):
        assert family in options, f"registrar dropdown lost the {family} option"
    assert re.search(r"enom|cloudflare", options), "dropdown lost the already-FFC option"


def test_footer_mission_and_links_from_manual_dispatch():
    r = run_parse(
        ctx(
            "workflow_dispatch",
            {
                "inputs": {
                    "domain": "example.org",
                    "mission": "We feed families.\nEvery week.",
                    "donation_url": "https://www.zeffy.com/donate/example",
                    "volunteer_url": "",
                }
            },
        )
    )
    assert r["failed"] is None, r
    # A pasted multi-line mission collapses to the single footer line.
    assert r["outputs"]["mission"] == "We feed families. Every week.", r
    assert r["outputs"]["donation_url"] == "https://www.zeffy.com/donate/example", r
    # Blank is valid: the footer link then emails the charity.
    assert r["outputs"]["volunteer_url"] == "", r


def test_footer_link_must_be_https():
    r = run_parse(
        ctx(
            "workflow_dispatch",
            {"inputs": {"domain": "example.org", "volunteer_url": "http://example.org/help"}},
        )
    )
    assert r["failed"] and "Volunteer Page URL must be an https:// URL" in r["failed"], r


def test_a_bare_or_spaced_url_is_rejected_where_the_requester_sees_why():
    # The content script only accepts ^https://\S+$; anything else would be
    # silently dropped there, so the parse must refuse it here.
    for bad in ("https://", "https://ok.org/donate page"):
        r = run_parse(ctx("workflow_dispatch", {"inputs": {"domain": "example.org", "donation_url": bad}}))
        assert r["failed"] and "Donation Page URL" in r["failed"], (bad, r)


def test_either_template_can_be_requested_by_dispatch():
    for repo in (
        "FreeForCharity/FFC-IN-Footer_Only_Template",
        "FreeForCharity/FFC-IN-FFC_Single_Page_Template",
    ):
        for event, payload in (
            ("workflow_dispatch", {"inputs": {"domain": "example.org", "template_repo": repo}}),
            ("repository_dispatch", {"client_payload": {"domain": "example.org", "template_repo": repo}}),
        ):
            r = run_parse(ctx(event, payload))
            assert r["failed"] is None, (event, r)
            assert r["outputs"]["template_repo"] == repo, (event, r)


def test_an_unlisted_template_repo_is_refused():
    # client_payload is not constrained by the dispatch choice list, and the
    # value reaches `gh repo create --template`.
    payload = {"client_payload": {"domain": "example.org", "template_repo": "SomeoneElse/evil-template"}}
    r = run_parse(ctx("repository_dispatch", payload))
    assert r["failed"] and "Unknown template_repo" in r["failed"], r
    assert "template_repo" not in r["outputs"], r


def test_the_resolved_template_is_allowlisted_whatever_its_source():
    # The job-level WEBSITE_TEMPLATE_REPO default must not bypass the allowlist
    # that guards `gh repo create --template` (issue-triggered runs use it).
    for event, payload in (
        ("workflow_dispatch", {"inputs": {"domain": "example.org"}}),
        ("repository_dispatch", {"client_payload": {"domain": "example.org"}}),
    ):
        r = run_parse(ctx(event, payload), WEBSITE_TEMPLATE_REPO="SomeoneElse/evil-template")
        assert r["failed"] and "is not an allowed template" in r["failed"], (event, r)
        assert "template_repo" not in r["outputs"], (event, r)
    r = run_parse(
        ctx("workflow_dispatch", {"inputs": {"domain": "example.org"}}),
        WEBSITE_TEMPLATE_REPO="FreeForCharity/FFC-IN-FFC_Single_Page_Template",
    )
    assert r["failed"] is None, r
    assert r["outputs"]["template_repo"] == "FreeForCharity/FFC-IN-FFC_Single_Page_Template", r


def test_the_contact_email_must_be_one_plain_address():
    for good in ("info@example.org", "o'brien+give@example.org"):
        r = run_parse(ctx("workflow_dispatch", {"inputs": {"domain": "example.org", "footer_email": good}}))
        assert r["failed"] is None, (good, r)
    for bad in ("a@example.org,b@example.com", "a b@example.org", "a@example.org?cc=b@x.org", "a@x"):
        r = run_parse(ctx("workflow_dispatch", {"inputs": {"domain": "example.org", "footer_email": bad}}))
        assert r["failed"] and "not a single plain email address" in r["failed"], (bad, r)


def test_an_issue_form_address_uses_real_newlines():
    body = "\n\n".join(
        [
            "### Website Domain (no http://)\n\nexample.org",
            "### Footer Mailing Address Line 1\n\n12 Main St",
            "### Footer Mailing City\n\nSpringfield",
            "### Footer Mailing State/Province\n\nIL",
            "### Footer Mailing Postal Code\n\n62701",
        ]
    )
    payload = {
        "action": "assigned",
        "issue": {
            "number": 8,
            "title": "[WEBSITE REQUEST] example.org",
            "body": body,
            "labels": [{"name": "website-request"}, {"name": "admin-provision"}],
            "user": {"login": "reporter"},
        },
    }
    r = run_parse(ctx("issues", payload))
    assert r["failed"] is None, r
    address = json.loads(r["outputs"]["footer_address_json"])
    assert address == "12 Main St\nSpringfield, IL, 62701\nUnited States", repr(address)


def test_footer_fields_from_repository_dispatch_payload():
    payload = {
        "action": "ffcadmin-website-provision",
        "client_payload": {"domain": "charity.org", "mission": "We shelter families."},
    }
    r = run_parse(ctx("repository_dispatch", payload))
    assert r["failed"] is None, r
    assert r["outputs"]["mission"] == "We shelter families.", r
    assert r["outputs"]["donation_url"] == "", r


def test_footer_fields_from_issue_form():
    body = "\n\n".join(
        [
            "### Website Domain (no http://)\n\nexample.org",
            "### Mission Statement (one sentence)\n\nWe feed families.",
            "### Donation Page URL (optional)\n\nhttps://www.zeffy.com/donate/example",
            "### Volunteer Page URL (optional)\n\n_No response_",
        ]
    )
    payload = {
        "action": "assigned",
        "issue": {
            "number": 7,
            "title": "[WEBSITE REQUEST] example.org",
            "body": body,
            "labels": [{"name": "website-request"}, {"name": "admin-provision"}],
            "user": {"login": "reporter"},
        },
    }
    r = run_parse(ctx("issues", payload))
    assert r["failed"] is None, r
    assert r["outputs"]["mission"] == "We feed families.", r
    assert r["outputs"]["donation_url"] == "https://www.zeffy.com/donate/example", r
    assert r["outputs"]["volunteer_url"] == "", r


def test_footer_field_labels_match_the_issue_template():
    # The issue path reads these by rendered label; a drift between template
    # and parser would silently drop the charity's mission and links.
    import yaml

    root = pathlib.Path(__file__).resolve().parents[2]
    workflow = (root / ".github" / "workflows" / "701-website-provision.yml").read_text(
        encoding="utf-8"
    )
    template = yaml.safe_load(
        (root / ".github" / "ISSUE_TEMPLATE" / "02-website-request.yml").read_text(
            encoding="utf-8"
        )
    )
    labels = {b["attributes"].get("label") for b in template["body"] if b.get("type") == "input"}
    for label in (
        "Mission Statement (one sentence)",
        "Donation Page URL (optional)",
        "Volunteer Page URL (optional)",
    ):
        assert f"extractSection('{label}')" in workflow, f"parser does not read {label!r}"
        assert label in labels, f"issue template is missing the {label!r} field"


def test_default_template_is_footer_only():
    r = run_parse(ctx("workflow_dispatch", {"inputs": {"domain": "example.org"}}))
    assert r["outputs"]["template_repo"] == "FreeForCharity/FFC-IN-Footer_Only_Template", r


def test_a_recognized_501c3_must_give_candid_links_and_a_pending_one_need_not():
    # The form's values contain "501(c)(3)" in BOTH options, so the check is
    # anchored; before, it matched neither and never required the links.
    recognized = {"domain": "example.org", "irs_status": "501(c)(3) (approved)"}
    r = run_parse(ctx("workflow_dispatch", {"inputs": recognized}))
    assert r["failed"] and "Candid / GuideStar Profile URL is required" in r["failed"], r

    pending = {"domain": "example.org", "irs_status": "Not yet / pending (pre-501(c)(3))"}
    r = run_parse(ctx("workflow_dispatch", {"inputs": pending}))
    assert r["failed"] is None, r


def test_manual_footer_address_accepts_a_city_state_location():
    # pid 33 asks only "City & state to show in your website footer"; that is the
    # charity's confirmed public location and must not be refused for lacking a ZIP.
    for good in ("Santa Clarita, CA", "Gainesville, Florida", "Lincoln, NE", "St. Louis, MO",
                 "6245 L St, Lincoln, NE 68510"):
        r = run_parse(ctx("workflow_dispatch", {"inputs": {"domain": "example.org", "footer_address": good}}))
        assert r["failed"] is None, (good, r)
        assert json.loads(r["outputs"]["footer_address_json"]) == good, (good, r)
    for bad in ("12 Main St, Springfield", "Springfield", "Main Street, Lincoln, NE",
                "Apt B, Springfield, Narnia", "a@example.org, Lincoln, NE"):
        r = run_parse(ctx("workflow_dispatch", {"inputs": {"domain": "example.org", "footer_address": bad}}))
        assert r["failed"] and "ZIP" in r["failed"], (bad, r)


def _manual_address(value: str) -> dict:
    return run_parse(ctx("workflow_dispatch", {"inputs": {"domain": "example.org", "footer_address": value}}))


def test_manual_footer_address_accepts_a_street_line_then_city_state_without_a_zip():
    # The footer address rule: the application's optional PUBLIC street address
    # followed by its City & state answer. Neither carries a ZIP, and the
    # onboarding routine passes them as "<street>, <City, ST>".
    for good, want in (
        ("123 Main St, Raleigh, NC", "123 Main St, Raleigh, NC"),
        ("123 Main St, Suite 4, Raleigh, NC", "123 Main St, Suite 4, Raleigh, NC"),
        ("PO Box 5, Lincoln, NE", "PO Box 5, Lincoln, NE"),
        ("123 Main St\nRaleigh, NC", "123 Main St\nRaleigh, NC"),
        ("123 Main St\nRaleigh, NC\nUnited States", "123 Main St\nRaleigh, NC"),
        ("4030 Wake Forest Road Suite 349, Raleigh, North Carolina",
         "4030 Wake Forest Road Suite 349, Raleigh, North Carolina"),
    ):
        r = _manual_address(good)
        assert r["failed"] is None, (good, r)
        assert json.loads(r["outputs"]["footer_address_json"]) == want, (good, r)


def test_manual_footer_location_without_a_comma_is_normalised_like_234_accepts_it():
    # 234's location type takes "Raleigh NC"; 701 used to refuse it. It is now
    # accepted and normalised to the "City, ST" shape the footer shows.
    for good, want in (
        ("Raleigh NC", "Raleigh, NC"),
        ("Wake Forest North Carolina", "Wake Forest, North Carolina"),
        ("123 Main St, Raleigh NC", "123 Main St, Raleigh, NC"),
        ("123 Main St, Apt B, Raleigh NC", "123 Main St, Apt B, Raleigh, NC"),
    ):
        r = _manual_address(good)
        assert r["failed"] is None, (good, r)
        assert json.loads(r["outputs"]["footer_address_json"]) == want, (good, r)


def _issue_with(sections: list[str], admin_minimal: bool = False) -> dict:
    labels = [{"name": "website-request"}]
    if admin_minimal:
        labels.append({"name": "admin-provision"})
    payload = {
        "action": "assigned",
        "issue": {
            "number": 9,
            "title": "[WEBSITE REQUEST] example.org",
            "body": "\n\n".join(["### Website Domain (no http://)\n\nexample.org", *sections]),
            "labels": labels,
            "user": {"login": "reporter"},
        },
    }
    return run_parse(ctx("issues", payload))


def test_issue_form_footer_location_needs_only_city_and_state():
    r = _issue_with(
        [
            "### Footer Street Address (optional)\n\n_No response_",
            "### Footer City\n\nRaleigh",
            "### Footer State\n\nNC",
            "### Footer ZIP Code (optional)\n\n_No response_",
        ],
        admin_minimal=True,
    )
    assert r["failed"] is None, r
    assert json.loads(r["outputs"]["footer_address_json"]) == "Raleigh, NC", r

    r = _issue_with(
        [
            "### Footer Street Address (optional)\n\n123 Main St",
            "### Footer City\n\nRaleigh",
            "### Footer State\n\nNC",
        ],
        admin_minimal=True,
    )
    assert r["failed"] is None, r
    assert json.loads(r["outputs"]["footer_address_json"]) == "123 Main St\nRaleigh, NC", r


FULL_REQUEST_SECTIONS = [
    "### Organization Name (as displayed)\n\nExample Pantry",
    "### Footer Contact Email\n\ninfo@example.org",
    "### Footer Contact Phone\n\n(520) 555-0100",
    "### EIN / Tax ID\n\n12-3456789",
    "### IRS 501(c)(3) Status\n\nNot yet / pending (pre-501(c)(3))",
    "### Technical POC GitHub Username\n\njane-doe",
    "### Facebook URL\n\nhttps://www.facebook.com/examplepantry",
    "### X / Twitter URL\n\nhttps://x.com/examplepantry",
    "### LinkedIn URL\n\nhttps://www.linkedin.com/company/examplepantry",
    "### GitHub URL\n\nhttps://github.com/examplepantry",
    "### Board / Leadership\n\nAna Smith | President\nBo Lee | Secretary\nCy Diaz | Treasurer",
]


def test_issue_form_full_request_no_longer_requires_a_street_or_zip():
    city_state = ["### Footer City\n\nRaleigh", "### Footer State\n\nNC"]
    r = _issue_with([*FULL_REQUEST_SECTIONS, *city_state])
    assert r["failed"] is None, r
    assert json.loads(r["outputs"]["footer_address_json"]) == "Raleigh, NC", r

    r = _issue_with([*FULL_REQUEST_SECTIONS, "### Footer City\n\nRaleigh"])
    assert r["failed"] and "Footer State" in r["failed"], r

    r = _issue_with([*FULL_REQUEST_SECTIONS, *city_state, "### Footer ZIP Code (optional)\n\n2760"])
    assert r["failed"] and "ZIP" in r["failed"], r

    r = _issue_with([*FULL_REQUEST_SECTIONS, *city_state, "### Footer Street Address (optional)\n\nMain Street"])
    assert r["failed"] and "street line" in r["failed"], r

    r = _issue_with([*FULL_REQUEST_SECTIONS, "### Footer City\n\nRaleigh", "### Footer State\n\nNarnia"])
    assert r["failed"] and "US city and state" in r["failed"], r


def test_issue_filed_on_the_old_mailing_address_form_still_parses():
    r = _issue_with(
        [
            *FULL_REQUEST_SECTIONS,
            "### Footer Mailing Address Line 1\n\n12 Main St",
            "### Footer Mailing City\n\nSpringfield",
            "### Footer Mailing State/Province\n\nIL",
            "### Footer Mailing Postal Code\n\n62701",
        ]
    )
    assert r["failed"] is None, r
    assert json.loads(r["outputs"]["footer_address_json"]) == "12 Main St\nSpringfield, IL, 62701\nUnited States", r


def test_footer_location_labels_match_the_issue_template():
    import yaml

    root = pathlib.Path(__file__).resolve().parents[2]
    workflow = (root / ".github" / "workflows" / "701-website-provision.yml").read_text(
        encoding="utf-8"
    )
    template = yaml.safe_load(
        (root / ".github" / "ISSUE_TEMPLATE" / "02-website-request.yml").read_text(
            encoding="utf-8"
        )
    )
    inputs = {b["attributes"]["label"]: b for b in template["body"] if b.get("type") == "input"}
    for label, required in (
        ("Footer Street Address (optional)", False),
        ("Footer City", True),
        ("Footer State", True),
        ("Footer ZIP Code (optional)", False),
    ):
        assert f"'{label}'" in workflow, f"parser does not read {label!r}"
        assert label in inputs, f"issue template is missing the {label!r} field"
        assert bool(inputs[label].get("validations", {}).get("required")) is required, label
    text = (root / ".github" / "ISSUE_TEMPLATE" / "02-website-request.yml").read_text(encoding="utf-8")
    assert "Wake Forrest" not in text
    assert "Footer Mailing Address" not in text


def test_an_invalid_maintainer_username_fails_instead_of_dropping_the_maintainer():
    for bad in ("https://github.com/jane-doe", "jane@example.org", "-jane", "jane-", "ja--ne", "a" * 40):
        r = run_parse(
            ctx("workflow_dispatch", {"inputs": {"domain": "example.org", "technical_poc_github_username": bad}})
        )
        assert r["failed"] and "is not a GitHub username" in r["failed"], (bad, r)
        assert "maintainers_csv" not in r["outputs"], (bad, r)
    for good in ("jane-doe", "@jane-doe", "J4ne", "a" * 39):
        r = run_parse(
            ctx("workflow_dispatch", {"inputs": {"domain": "example.org", "technical_poc_github_username": good}})
        )
        assert r["failed"] is None, (good, r)
        assert good.lstrip("@") in r["outputs"]["maintainers_csv"].split(" "), (good, r)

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
            print(f"  FAIL {t.__name__}: {e}")
    sys.exit(1 if failures else 0)

