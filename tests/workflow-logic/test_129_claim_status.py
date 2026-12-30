"""Workflow 129's status job and scripts/pages-claim-status.py.

The list it prints is what a person acts on, and pressing Verify on the wrong name takes a live site
down. So what is pinned here: a name no repo of ours holds is never offered as one to claim, a repo
that could not be read fails the run instead of vanishing from the list, and the job holds no secret.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import pathlib
import sys
import tempfile

import yaml

from wf_report import run_module_tests

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "pages-claim-status.py"
WORKFLOW = ROOT / ".github" / "workflows" / "129-pages-domain-challenge.yml"

_spec = importlib.util.spec_from_file_location("pages_claim_status", SCRIPT)
mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mod)

GITHUB = {"185.199.108.153", "2606:50c0:8000::153"}
OLD_HOST = {"203.0.113.9"}


class FakeGitHub:
    """`sites` maps a repo to (custom domain, claim state), or None for a Pages site without one."""

    def __init__(self, sites, without_pages=(), fail=None):
        self.sites, self.without_pages, self.fail = sites, without_pages, dict(fail or {})
        self.calls = []

    def __call__(self, args):
        assert args[:2] == ["gh", "api"] and len(args) == 3, f"not a plain read: {args}"
        path = args[2]
        self.calls.append(path)
        if path.startswith("orgs/"):
            rows = [{"name": n, "has_pages": True} for n in self.sites]
            rows += [{"name": n, "has_pages": False} for n in self.without_pages]
            return 0, json.dumps(rows), ""
        repo = path.split("/")[2]
        if self.fail.get(repo):
            return 1, "", self.fail[repo].pop(0)
        cname, state = self.sites[repo] or (None, None)
        return 0, json.dumps({"cname": cname, "protected_domain_state": state}), ""


def _run(fake, dns, *flags, behind_proxy=()):
    out, err = io.StringIO(), io.StringIO()
    with tempfile.TemporaryDirectory() as tmp:
        summary = pathlib.Path(tmp) / "summary.md"
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = mod.main(
                ["--summary", str(summary), *flags],
                runner=fake,
                resolver=lambda d: dns.get(d, set()),
                web=lambda d: d in behind_proxy,
                sleep=lambda _: None,
            )
        text = summary.read_text(encoding="utf-8") if summary.exists() else ""
    return rc, json.loads(out.getvalue() or "{}"), text, err.getvalue()


def _domains(rows):
    return [r["domain"] for r in rows]


def test_each_site_lands_in_its_group():
    fake = FakeGitHub(
        {
            "FFC-EX-done.org": ("done.org", "verified"),
            "FFC-EX-new.org": ("new.org", None),
            "FFC-EX-lapsed.org": ("www.lapsed.org", "unverified"),
            "FFC-EX-waiting.org": ("waiting.org", None),
            "FFC-EX-preview.org": None,
        }
    )
    dns = {"new.org": GITHUB, "lapsed.org": GITHUB, "waiting.org": OLD_HOST, "preview.org": OLD_HOST}
    rc, report, text, _ = _run(fake, dns)
    assert rc == 0
    assert _domains(report["claimed"]) == ["done.org"]
    assert _domains(report["claim"]) == ["lapsed.org", "new.org"]
    assert _domains(report["check_first"]) == ["waiting.org"]
    assert report["do_not_claim"] == []
    assert "```text\nlapsed.org\nnew.org\n```" in text
    assert "https://github.com/organizations/FreeForCharity/settings/pages" in text


def test_a_site_another_account_serves_is_never_offered():
    fake = FakeGitHub({"FFC-EX-theirs.org": None}, without_pages=("FFC-EX-alsotheirs.org",))
    rc, report, text, _ = _run(fake, {"theirs.org": GITHUB, "alsotheirs.org": GITHUB})
    assert rc == 0 and report["claim"] == [] and report["check_first"] == []
    assert _domains(report["do_not_claim"]) == ["alsotheirs.org", "theirs.org"]
    assert "Do not claim" in text and "```text" not in text


def test_a_domain_held_by_a_repo_with_another_name_is_ours():
    fake = FakeGitHub({"FFC-IN-Site": ("ours.org", None)}, without_pages=("FFC-EX-ours.org",))
    _, report, _, _ = _run(fake, {"ours.org": GITHUB})
    assert _domains(report["claim"]) == ["ours.org"] and report["do_not_claim"] == []


def test_a_proxy_does_not_hide_a_site_github_serves():
    fake = FakeGitHub({"FFC-EX-theirs.org": None, "FFC-EX-ours.org": ("ours.org", None)})
    proxied = {"theirs.org": OLD_HOST, "ours.org": OLD_HOST}
    _, report, _, _ = _run(fake, proxied, behind_proxy=("theirs.org", "ours.org"))
    assert _domains(report["do_not_claim"]) == ["theirs.org"]
    assert _domains(report["claim"]) == ["ours.org"]


def test_mixed_addresses_and_a_failed_lookup_are_not_called_safe():
    ips = mod.github_ips()

    def never(_):
        return False

    assert GITHUB <= ips
    assert mod.points_at("a.org", ips, lambda _: GITHUB, never) == "github"
    assert mod.points_at("a.org", ips, lambda _: GITHUB | OLD_HOST, never) == "elsewhere"
    assert mod.points_at("a.org", ips, lambda _: set(), never) == "nothing"

    def broken(_):
        raise OSError("resolver down")

    assert mod.points_at("a.org", ips, broken, never) == "unknown"


def test_a_repo_that_cannot_be_read_fails_the_run_and_is_named():
    fake = FakeGitHub(
        {"FFC-EX-a.org": ("a.org", None), "FFC-EX-b.org": ("b.org", "verified")},
        fail={"FFC-EX-a.org": ["gh: Server Error (HTTP 502)"] * mod.ATTEMPTS},
    )
    rc, report, text, err = _run(fake, {})
    assert rc == 1 and report["unread"] == ["FFC-EX-a.org"]
    assert _domains(report["claimed"]) == ["b.org"]
    assert "Could not read" in text and "::error::FFC-EX-a.org" in err


def test_one_server_error_is_retried():
    fake = FakeGitHub(
        {"FFC-EX-a.org": ("a.org", "verified")}, fail={"FFC-EX-a.org": ["gh: (HTTP 502)"]}
    )
    rc, report, _, _ = _run(fake, {})
    assert rc == 0 and _domains(report["claimed"]) == ["a.org"]


def test_an_answer_without_the_claim_field_is_not_read_as_unclaimed():
    def runner(args):
        return 0, json.dumps({"cname": "a.org"}), ""

    try:
        mod.read_pages("O", "R", runner, lambda _: None)
    except RuntimeError as exc:
        assert "protected_domain_state" in str(exc)
        return
    raise AssertionError("expected RuntimeError")


def test_confirm_is_green_only_when_every_name_is_claimed():
    sites = {
        "FFC-EX-a.org": ("a.org", "verified"),
        "FFC-EX-b.org": ("b.org", "pending"),
    }
    rc, report, _, _ = _run(FakeGitHub(sites), {}, "--confirm", "A.org")
    assert rc == 0 and report["confirm"] == {"a.org": "verified"}
    rc, _, text, err = _run(FakeGitHub(sites), {}, "--confirm", "a.org, b.org gone.org")
    assert rc == 1 and "- b.org: pending" in text
    assert "b.org is not claimed: pending" in err and "gone.org is not claimed: no public" in err


def test_a_confirm_that_is_not_a_domain_is_refused_before_any_read():
    fake = FakeGitHub({})
    rc, _, _, err = _run(fake, {}, "--confirm", "a.org `whoami`")
    assert rc == 1 and fake.calls == [] and "not a domain name" in err


def test_the_status_job_needs_no_approval_and_no_secret():
    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    job = wf["jobs"]["status"]
    assert "environment" not in job and "if" not in job and "needs" not in job
    assert job["permissions"] == {"contents": "read"}
    assert "secrets." not in json.dumps(job)


def test_an_empty_list_only_checks():
    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    on = wf.get("on") or wf.get(True)
    assert on["workflow_dispatch"]["inputs"]["domains"]["required"] is False
    # `apply` needs `preview`, so skipping `preview` skips the write job too.
    assert wf["jobs"]["preview"]["if"] == "inputs.domains != ''"
    assert wf["jobs"]["apply"]["needs"] == "preview"
    assert "always()" not in wf["jobs"]["apply"]["if"]
    # A check in the live group would cancel a live run that waits for its turn.
    assert "inputs.domains == '' && '-check'" in wf["concurrency"]["group"]


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    sys.exit(1 if run_module_tests(tests) else 0)
