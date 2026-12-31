"""Workflow 120 pre-deployment group gate: fake GitHub only, no credentials."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import os
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("gate", ROOT / "scripts/predeployment-cutover-gate.py")
gate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gate)
ORIGINAL = f"{gate.ORG}/FFC-EX-example.org"
SECOND = f"{gate.ORG}/FFC-EX-other.org"
TEAM = f"{gate.PREFIX}/{gate.TEAM}"


class Fake:
    def __init__(self, repos=(), team_exists=True):
        self.calls = []
        self.team = {"id": 100, "slug": gate.TEAM, "parent": None}
        self.team_exists = team_exists
        self.repos = list(repos)
        self.org_teams = []
        self.children = []
        self.deny = {}
        self.delete_noop = False
        self.membership = {"role": "admin", "state": "active"}

    def request(self, method, path):
        self.calls.append((method, path))
        if (method, path) in self.deny:
            return self.deny[(method, path)]
        if path == "user":
            return 200, {"login": "owner"}
        if path == f"orgs/{gate.ORG}/memberships/owner":
            return 200, self.membership
        if path.startswith(gate.PREFIX + "?"):
            rows = self.org_teams + ([self.team] if self.team_exists else [])
        elif path == TEAM:
            return (200, self.team) if self.team_exists else (404, None)
        elif path.startswith(TEAM + "/teams?"):
            rows = self.children
        elif path.startswith(TEAM + "/repos?"):
            rows = [{"id": i + 1, "full_name": r} for i, r in enumerate(self.repos)]
        elif path.startswith(TEAM + "/repos/"):
            repo = path.removeprefix(TEAM + "/repos/")
            if method == "GET":
                return (204, None) if repo in self.repos else (404, None)
            assert method == "DELETE", method
            assert repo in self.repos, repo
            if not self.delete_noop:
                self.repos.remove(repo)
            return 204, None
        elif path.startswith("repos/"):
            return 200, {"full_name": path.removeprefix("repos/"), "permissions": {"admin": True}}
        else:
            raise AssertionError(path)
        page = int(path.rsplit("=", 1)[1])
        return 200, rows[(page - 1) * gate.PAGE_SIZE : page * gate.PAGE_SIZE]

    def deleted(self):
        return [path for method, path in self.calls if method == "DELETE"]


def refused(api, repos=(ORIGINAL,)):
    try:
        gate.remove_access(api, repos)
    except gate.Refusal:
        return
    raise AssertionError("unsafe state was allowed")


def test_only_the_target_association_is_removed_then_verified():
    api = Fake([ORIGINAL, SECOND])
    assert gate.remove_access(api, [ORIGINAL]) == [(ORIGINAL, "revoked and verified")]
    assert api.deleted() == [f"{TEAM}/repos/{ORIGINAL}"]
    assert api.repos == [SECOND]
    assert api.calls[-1] == ("GET", f"{TEAM}/repos/{ORIGINAL}")
    assert gate.remove_access(api, [ORIGINAL]) == [(ORIGINAL, "absent (verified)")]
    assert len(api.deleted()) == 1


def test_team_absent_requires_owner_and_complete_org_inventory():
    api = Fake(team_exists=False)
    api.org_teams = [{"id": i + 1000, "slug": f"other-{i}"} for i in range(100)]
    assert gate.remove_access(api, [ORIGINAL]) == [(ORIGINAL, "team absent (verified before rollout)")]
    assert ("GET", f"{gate.PREFIX}?per_page=100&page=2") in api.calls
    assert not api.deleted()
    api.membership["role"] = "member"
    refused(api)
    assert not api.deleted()


def test_second_page_team_lookup_is_not_a_missing_team():
    api = Fake([ORIGINAL])
    api.org_teams = [{"id": i + 1000, "slug": f"other-{i}"} for i in range(100)]
    assert gate.remove_access(api, [ORIGINAL]) == [(ORIGINAL, "revoked and verified")]
    assert api.deleted()


def test_later_page_repository_and_absent_verification():
    other = [f"{gate.ORG}/FFC-EX-other-{i}.org" for i in range(100)]
    api = Fake(other + [ORIGINAL])
    assert gate.remove_access(api, [ORIGINAL]) == [(ORIGINAL, "revoked and verified")]
    assert api.repos == other
    assert api.calls.count(("GET", f"{TEAM}/repos?per_page=100&page=2")) == 2


def test_second_page_denial_never_means_absent():
    api = Fake([ORIGINAL])
    api.org_teams = [{"id": i + 1000, "slug": f"other-{i}"} for i in range(100)]
    api.deny[("GET", f"{gate.PREFIX}?per_page=100&page=2")] = 403, None
    refused(api)
    assert not api.deleted()
    api = Fake([SECOND] * 100 + [ORIGINAL])
    api.deny[("GET", f"{TEAM}/repos?per_page=100&page=2")] = 403, None
    refused(api)
    assert not api.deleted()


def test_hidden_team_does_not_mean_missing():
    api = Fake([ORIGINAL])
    api.deny[("GET", TEAM)] = 404, None
    refused(api)
    assert not api.deleted()


def test_unreadable_org_inventory_does_not_mean_missing():
    api = Fake(team_exists=False)
    api.deny[("GET", f"{gate.PREFIX}?per_page=100&page=1")] = 403, None
    refused(api)
    assert not api.deleted()


def test_parent_child_or_stale_team_identity_refused():
    api = Fake([ORIGINAL])
    api.team["parent"] = {"id": 999}
    refused(api)
    api.team["parent"] = None
    api.children = [{"id": 999}]
    refused(api)
    assert not api.deleted()


def test_no_delete_until_every_target_preflight_passes():
    api = Fake([ORIGINAL, SECOND])
    api.deny[("GET", f"repos/{SECOND}")] = 403, None
    refused(api, [ORIGINAL, SECOND])
    assert not api.deleted()


def test_direct_lookup_disagrees_with_list_fails_closed():
    api = Fake([ORIGINAL])
    api.deny[("GET", f"{TEAM}/repos/{ORIGINAL}")] = 404, None
    refused(api)
    assert not api.deleted()


def test_delete_denial_or_noop_fails_closed():
    api = Fake([ORIGINAL])
    api.deny[("DELETE", f"{TEAM}/repos/{ORIGINAL}")] = 403, None
    refused(api)
    api = Fake([ORIGINAL])
    api.delete_noop = True
    refused(api)
    assert api.deleted()


def test_domains_come_from_validated_input_or_same_fleet_list():
    assert gate.targets("Example.org, example.org OTHER.org", []) == [ORIGINAL, SECOND]
    assert gate.targets("", ["example.org"]) == [ORIGINAL]
    for bad in (" ", "../other.org", "https://example.org", "example.org?x=1", ";", "evil.org/.."):
        try:
            gate.targets(bad, ["example.org"])
        except gate.Refusal:
            continue
        raise AssertionError(f"Accepted unsafe or ambiguous domain: {bad}")


def workflow_jobs():
    return yaml.safe_load((ROOT / ".github/workflows/120-bulk-cutover-to-github-pages.yml").read_text())["jobs"]


def test_workflow_preserves_gate_for_dns_only_and_refuses_skipped_live_gate():
    jobs = workflow_jobs()
    first = jobs["cname-flip"]
    assert first["environment"] == "github-prod"
    assert first["needs"] == ["ready-check"]
    assert first["if"] == "${{ inputs.skip_cname != true || (inputs.dry_run != true && inputs.skip_dns != true) }}"
    assert jobs["dns-flip"]["needs"] == ["ready-check", "cname-flip"]
    dns_if = " ".join(jobs["dns-flip"]["if"].split())
    assert "(needs.cname-flip.result == 'success' || (inputs.dry_run == true && needs.cname-flip.result == 'skipped'))" in dns_if
    assert jobs["post-cutover-smoke"]["needs"] == ["cname-flip", "dns-flip"]
    assert "needs.dns-flip.result == 'success'" in jobs["post-cutover-smoke"]["if"]


def test_workflow_revocation_precedes_cname_and_never_runs_on_dry_run():
    steps = workflow_jobs()["cname-flip"]["steps"]
    revoke = next(i for i, s in enumerate(steps) if s.get("name", "").startswith("Revoke pre-deployment"))
    cname = next(i for i, s in enumerate(steps) if s.get("name", "").startswith("Flip public/CNAME"))
    writer = next(i for i, s in enumerate(steps) if s.get("name", "").startswith("Load the GitHub PAT"))
    assert writer < revoke < cname
    assert steps[revoke]["if"] == "${{ inputs.dry_run != true }}"
    assert steps[revoke]["env"]["IN_DOMAINS"] == "${{ inputs.domains }}"
    assert steps[revoke]["env"]["IN_DRY_RUN"] == "${{ inputs.dry_run }}"
    assert "python scripts/predeployment-cutover-gate.py --apply" in steps[revoke]["run"]
    assert steps[cname]["if"] == "${{ inputs.skip_cname != true }}"


def test_helper_itself_refuses_preview_or_implicit_apply():
    with patch.dict(os.environ, {"IN_DRY_RUN": "true", "IN_DOMAINS": "example.org"}, clear=True):
        with patch.object(sys, "argv", ["helper", "--apply"]):
            assert gate.main() == 1
    with patch.dict(os.environ, {"IN_DRY_RUN": "false", "IN_DOMAINS": "example.org"}, clear=True):
        with patch.object(sys, "argv", ["helper"]):
            assert gate.main() == 1


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_")]

if __name__ == "__main__":
    failures = 0
    for t in TESTS:
        try:
            t()
            print(f"  PASS {t.__name__}")
        except AssertionError as exc:
            failures += 1
            print(f"  FAIL {t.__name__}: {exc}")
    sys.exit(1 if failures else 0)
