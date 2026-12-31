"""Synthetic API fixtures; no external requests, writes or credentials."""
import importlib.util
import unittest
from datetime import datetime, timezone
from pathlib import Path

P = Path(__file__).resolve().parents[2] / "scripts/predeployment-team.py"
spec = importlib.util.spec_from_file_location("predeployment_team", P)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
NOW = datetime(2026, 12, 31, 16, 0, tzinfo=timezone.utc)
R = "FFC-EX-example.org"
H = "a" * 40
TEAM = {"id": 123, "slug": m.TEAM, "privacy": "closed", "parent": None}
ORG = m.ORG
ROOT = m.ROOT
RP = f"/repos/{ORG}/{R}"
TR = f"{ROOT}/{m.TEAM}/repos/{ORG}/{R}"


def registry(enabled=True):
    return {"version": 1, "team_slug": m.TEAM, "team_id": 123,
            "grants_enabled": enabled, "activation_paths_verified": enabled,
            "repositories": [{"repository": R, "repo_id": 42, "default_head_sha": H,
             "checked_at": "2026-12-31T15:30:00Z", **{k: True for k in m.GATES}}]}


def activation_fixture():
    path = P.parents[1] / "config/predeployment-activation-paths.json"
    import json
    register = json.loads(path.read_text())
    register["audit_completed"] = True
    register["reviewed_trees"] = {key:"b"*40 for key in m.REVIEWED_TREES}
    for row in register["paths"]:
        row["status"] = "verified-nonactivation" if row["kind"] in ("preview","staging") else "verified-guarded"
        row["verification"] = "synthetic fixture only"
    return register, dict(register["reviewed_trees"])


def run(api, registry, action, repo, dry, now):
    register, trees = activation_fixture()
    return m.run(api, registry, action, repo, dry, now, register, trees)


class Fake:
    def __init__(self, team=True):
        self.team = dict(TEAM) if team else None
        self.attached = []
        self.writes = []
        self.overrides = {}
        self.extra_teams = []
        self.children = []
        self.break_verify = False

    def list(self, path):
        if path == ROOT:
            return ([self.team] if self.team else []) + self.extra_teams
        if path == f"{ROOT}/{m.TEAM}/teams":
            return self.children
        if path == f"{ROOT}/{m.TEAM}/repos":
            return self.attached
        raise AssertionError(path)

    def get(self, path, **kwargs):
        if path in self.overrides:
            result = self.overrides[path]
            if isinstance(result, Exception):
                raise result
            return result
        if path == f"/user/memberships/orgs/{ORG}":
            return 200, {"state": "active", "role": "admin"}
        if path == f"{ROOT}/{m.TEAM}":
            return (200, self.team) if self.team else (404, None)
        if path == RP:
            return 200, {"full_name":f"{ORG}/{R}","id":42,"visibility":"public",
                         "archived":False,"disabled":False,"has_pages":True,"default_branch":"main"}
        if path == RP+"/branches/main":
            return 200, {"commit":{"sha":H},"protected":True}
        if path == RP+f"/git/trees/{H}?recursive=1":
            return 200, {"truncated":False,"tree":[{"path":"README.md"}]}
        if path == RP+"/pages":
            return 200, {"cname":None,"status":"built","html_url":f"https://freeforcharity.github.io/{R}/"}
        if path == TR:
            if self.attached and not self.break_verify:
                return 200, {"id":42,"role_name":"write","permissions":{"push":True,"admin":False,"maintain":False}}
            return 404, None
        raise AssertionError(path)

    def call(self, method, path, data=None, **kwargs):
        self.writes.append((method,path,data))
        if method == "POST" and path == ROOT:
            self.team = dict(TEAM)
            return 201, self.team, ""
        if method == "PUT" and path == TR:
            self.attached = [{"id":42,"full_name":f"{ORG}/{R}"}]
            return 204, None, ""
        if method == "DELETE" and path == TR:
            self.attached = []
            return 204, None, ""
        raise AssertionError("unexpected write")


class Tests(unittest.TestCase):
    def test_create_dry_and_live_idempotent(self):
        a=Fake(False)
        self.assertTrue(run(a,registry(),"create","",True,NOW)["dry_run"])
        self.assertFalse(a.writes)
        self.assertEqual(run(a,registry(),"create","",False,NOW)["repository_count"],0)
        self.assertTrue(run(a,registry(),"create","",False,NOW)["already_exists"])
        self.assertEqual(len(a.writes),1)
        self.assertNotIn("repo_names",a.writes[0][2])
        self.assertNotIn("maintainers",a.writes[0][2])

    def test_grant_dry_and_live_exact_idempotent(self):
        a=Fake()
        self.assertTrue(run(a,registry(),"grant",R,True,NOW)["dry_run"])
        self.assertEqual(a.writes,[])
        self.assertEqual(run(a,registry(),"grant",R,False,NOW)["verified_role"],"write")
        self.assertEqual(a.writes,[("PUT",TR,{"permission":"push"})])
        self.assertTrue(run(a,registry(),"grant",R,False,NOW)["already_write"])
        self.assertEqual(len(a.writes),1)

    def test_disabled_unknown_and_stale(self):
        for mutate in (lambda x:x.update(grants_enabled=False),
                       lambda x:x.update(activation_paths_verified=False),
                       lambda x:x.update(team_id=99),
                       lambda x:x["repositories"][0].update(workflow_secret_deploy_isolation=False),
                       lambda x:x["repositories"][0].update(checked_at="2026-12-30T00:00:00Z")):
            a=Fake(); p=registry(); mutate(p)
            with self.assertRaises(m.Blocked):
                run(a,p,"grant",R,False,NOW)
            self.assertFalse(a.writes)

    def test_no_nonowner_or_parent_or_children(self):
        a=Fake();a.overrides[f"/user/memberships/orgs/{ORG}"]=(200,{"role":"member","state":"active"})
        with self.assertRaises(m.Blocked): run(a,registry(),"grant",R,False,NOW)
        a=Fake();a.team["parent"]={"id":8}
        with self.assertRaises(m.Blocked): run(a,registry(),"grant",R,False,NOW)
        a=Fake();a.children=[{"id":8}]
        with self.assertRaises(m.Blocked): run(a,registry(),"grant",R,False,NOW)
        self.assertFalse(a.writes)

    def test_conflicting_team_discovery(self):
        a=Fake(False);a.overrides[f"{ROOT}/{m.TEAM}"]=(200,TEAM)
        with self.assertRaises(m.Blocked): run(a,registry(),"create","",False,NOW)
        self.assertFalse(a.writes)

    def test_live_or_truncated_or_changed_head(self):
        for path,data in [(RP+"/pages",{"cname":"example.org","status":"built"}),
                          (RP+f"/git/trees/{H}?recursive=1",{"truncated":True,"tree":[]}),
                          (RP+f"/git/trees/{H}?recursive=1",{"truncated":False,"tree":[{"path":"public/CNAME"}]}),
                          (RP+"/branches/main",{"commit":{"sha":"b"*40},"protected":True})]:
            a=Fake();a.overrides[path]=(200,data)
            with self.assertRaises(m.Blocked): run(a,registry(),"grant",R,False,NOW)
            self.assertFalse(a.writes)

    def test_api_denied_not_absent(self):
        a=Fake();a.overrides[TR]=m.Blocked("HTTP 403")
        with self.assertRaises(m.Blocked): run(a,registry(),"grant",R,False,NOW)
        self.assertFalse(a.writes)

    def test_unexpected_association(self):
        a=Fake();a.attached=[{"id":777}]
        with self.assertRaises(m.Blocked): run(a,registry(),"grant",R,False,NOW)
        self.assertFalse(a.writes)

    def test_failed_postcheck_not_success(self):
        a=Fake();a.break_verify=True
        with self.assertRaises(m.Blocked): run(a,registry(),"grant",R,False,NOW)
        self.assertEqual([w[0] for w in a.writes],["PUT","DELETE"])
        self.assertEqual(a.attached,[])

    def test_audit_no_writes(self):
        a=Fake();self.assertEqual(run(a,registry(),"audit","",False,NOW)["repository_count"],0)
        self.assertFalse(a.writes)


def test_create_dry_and_live_idempotent():
    Tests('test_create_dry_and_live_idempotent').test_create_dry_and_live_idempotent()

def test_grant_dry_and_live_exact_idempotent():
    Tests('test_grant_dry_and_live_exact_idempotent').test_grant_dry_and_live_exact_idempotent()

def test_disabled_unknown_and_stale():
    Tests('test_disabled_unknown_and_stale').test_disabled_unknown_and_stale()

def test_no_nonowner_or_parent_or_children():
    Tests('test_no_nonowner_or_parent_or_children').test_no_nonowner_or_parent_or_children()

def test_conflicting_team_discovery():
    Tests('test_conflicting_team_discovery').test_conflicting_team_discovery()

def test_live_or_truncated_or_changed_head():
    Tests('test_live_or_truncated_or_changed_head').test_live_or_truncated_or_changed_head()

def test_api_denied_not_absent():
    Tests('test_api_denied_not_absent').test_api_denied_not_absent()

def test_unexpected_association():
    Tests('test_unexpected_association').test_unexpected_association()

def test_failed_postcheck_not_success():
    Tests('test_failed_postcheck_not_success').test_failed_postcheck_not_success()

def test_audit_no_writes():
    Tests('test_audit_no_writes').test_audit_no_writes()

def test_workflow_gate_and_shared_lock():
    import yaml
    root = Path(__file__).resolve().parents[2]
    document = yaml.safe_load((root / ".github/workflows/761-predeployment-volunteer-team.yml").read_text())
    assert document["concurrency"] == {"group": "bulk-cutover-github-pages", "cancel-in-progress": False}
    inputs = document[True]["workflow_dispatch"]["inputs"]
    assert inputs["dry_run"]["default"] is True
    jobs = document["jobs"]
    assert jobs["preflight"]["environment"] == "github-prod-read"
    assert jobs["apply"]["environment"] == "github-prod"
    assert "inputs.dry_run != true" in jobs["apply"]["if"]
    assert "inputs.action != 'audit'" in jobs["apply"]["if"]
    assert "refs/heads/main" in jobs["preflight"]["if"] and "refs/heads/main" in jobs["apply"]["if"]
    assert jobs["apply"]["needs"] == "preflight"
    assert "--apply" not in jobs["preflight"]["steps"][-1]["run"]
    assert "--apply" in jobs["apply"]["steps"][-1]["run"]


def test_activation_register_blocks_missing_stale_or_unreviewed_paths():
    for mutate in (lambda r,t:r.update(audit_completed=False),
                   lambda r,t:r["paths"].pop(),
                   lambda r,t:r["paths"][0].update(status="unverified"),
                   lambda r,t:t.update({"scripts":"c"*40})):
        a=Fake();r,t=activation_fixture();mutate(r,t)
        try:
            m.run(a,registry(),"grant",R,False,NOW,r,t)
        except m.Blocked:
            assert not a.writes
        else:
            raise AssertionError("unsafe activation register allowed grant")


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_")]

if __name__ == "__main__":
    failed = 0
    for test in TESTS:
        try:
            test()
            print(f"  PASS {test.__name__}")
        except Exception as exc:
            failed += 1
            print(f"  FAIL {test.__name__}: {exc}")
    raise SystemExit(1 if failed else 0)
