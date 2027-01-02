"""Workflow 761: the pre-published sites group. A fake GitHub, so no request leaves the machine."""

import copy
import importlib.util
import pathlib
import re
import sys

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_report import harden_report_streams

ROOT = pathlib.Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("sites", ROOT / "scripts/pre-published-sites.py")
sites = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sites)
WORKFLOW = ROOT / ".github/workflows/761-pre-published-sites-group.yml"

CONFIG = {
    "team_slug": "pre-published-sites",
    "team_name": "Pre-Published Sites",
    "team_description": "d",
    "approvers_team_slug": "site-approvers",
    "rule_name": "approver",
    "stay_out": {"FFC-EX-copy.org": "Spare copy."},
}
WAITING, STAGING, LIVE = "FFC-EX-waiting.org", "FFC-EX-Staging.org", "FFC-EX-live.org"
WANTED = {WAITING, STAGING}
VOLUNTEERS, APPROVERS = "pre-published-sites", "site-approvers"
TEAM_IDS = {"triagers": 1, VOLUNTEERS: 2, APPROVERS: 3}


def repo(name, **over):
    return {"name": name, "private": False, "archived": False, "has_pages": True, **over}


class Fake:
    """Holds the organization's state and applies the writes it is sent."""

    def __init__(self, volunteers=None, approvers=(), ruled=()):
        self.repos = [
            repo(WAITING),
            repo(STAGING),
            repo(LIVE),
            repo("FFC-EX-copy.org"),
            repo("FFC-EX-nopages.org", has_pages=False),
            repo("FFC-EX-old.org", archived=True),
            repo("FFC-IN-ffcadmin.org"),
        ]
        self.domains = {LIVE: "live.org", STAGING: "staging.Staging.org"}
        self.teams = {"triagers": set()}
        if volunteers is not None:
            self.teams[VOLUNTEERS] = set(volunteers)
        if approvers is not None:
            self.teams[APPROVERS] = set(approvers)
        self.members = ["one", "two"]
        self.rules = {name: {**sites.approver_rule(CONFIG, 3), "id": 9} for name in ruled}
        self.repo_keys, self.org_keys, self.envs = {}, {}, {}
        self.broken, self.no_keys = set(), set()
        self.writes = []
        self.ignore_writes = False
        self.roles = {}

    def list(self, path):
        if path == f"/orgs/{sites.ORG}/repos?type=public":
            return self.repos
        if path == f"/orgs/{sites.ORG}/teams":
            return [{"slug": slug, "id": TEAM_IDS[slug]} for slug in self.teams]
        if match := re.fullmatch(rf"/orgs/{sites.ORG}/teams/([^/]+)/(repos|members)", path):
            slug, kind = match.groups()
            return [{"name": n} for n in self.teams[slug]] if kind == "repos" else [{"login": m} for m in self.members]
        if match := re.fullmatch(rf"/repos/{sites.ORG}/([^/]+)/rulesets\?includes_parents=false", path):
            rule = self.rules.get(match[1])
            return [{"id": 1, "name": "Merge Queue"}] + ([{"id": 9, "name": rule["name"]}] if rule else [])
        raise AssertionError(path)

    def pages(self, name):
        return (404, None) if name in self.broken else (200, {"cname": self.domains.get(name)})

    def call(self, method, path, data=None, expected=(200,)):
        parts = path.split("?")[0].split("/")
        if method == "GET":
            return 200, self.read(parts[3], parts[4:])
        self.writes.append((method, path.split(f"/{sites.ORG}/", 1)[1]))
        if self.ignore_writes:
            return expected[0], None
        if parts[1] == "orgs" and method == "POST":
            self.teams[VOLUNTEERS] = set()
        elif parts[1] == "orgs":
            held = self.teams[parts[4]]
            held.add(parts[-1]) if method == "PUT" else held.remove(parts[-1])
            if method == "PUT":
                self.roles[parts[4], parts[-1]] = data["permission"]
        elif method == "DELETE":
            del self.rules[parts[3]]
        else:
            self.rules[parts[3]] = {**copy.deepcopy(data), "id": 9}
        return expected[0], None

    def read(self, name, rest):
        if rest[0] == "rulesets":
            return self.rules[name]
        if name in self.no_keys:
            raise sites.Blocked("GitHub answered HTTP 403")
        if rest[0] == "actions":
            held = self.repo_keys if rest[1] == "secrets" else self.org_keys
            return {"secrets": [{"name": k} for k in held.get(name, [])]}
        envs = self.envs.get(name, {})
        if len(rest) == 1:
            return {"environments": [{"name": e, "protection_rules": r} for e, (r, _) in envs.items()]}
        return {"secrets": [{"name": k} for k in envs[rest[1]][1]]}


def refused(api, text, **how):
    try:
        sites.run(api, CONFIG, "apply", **how)
    except sites.Blocked as exc:
        assert text in str(exc), exc
        return
    raise AssertionError("the run was not refused")


def settled():
    return Fake(volunteers=WANTED, approvers=WANTED, ruled=WANTED)


def test_only_sites_still_on_a_pages_address_are_wanted():
    waiting, left_out, unreadable = sites.classify(Fake(), CONFIG)
    assert waiting == [STAGING, WAITING] and unreadable == [], waiting
    assert left_out == [("FFC-EX-copy.org", "Spare copy.")], left_out


def test_report_changes_nothing_and_is_not_a_failure():
    api = Fake(volunteers={LIVE})
    text, problems = sites.run(api, CONFIG, "report")
    assert api.writes == [] and problems == [], (api.writes, problems)
    assert LIVE in text.split("## To take out")[1].split("##")[0], text


def test_first_live_run_adds_every_site_with_write_and_a_rule():
    api = Fake()
    _, problems = sites.run(api, CONFIG, "apply")
    assert api.teams[VOLUNTEERS] == api.teams[APPROVERS] == set(api.rules) == WANTED, api.teams
    assert problems == [] and set(api.roles.values()) == {"push"}


def test_volunteers_get_in_only_after_the_rule_and_the_approvers():
    api = Fake()
    sites.run(api, CONFIG, "apply", only="waiting.org")
    team = f"teams/{{}}/repos/{sites.ORG}/{WAITING}"
    assert [w for w in api.writes if WAITING in w[1]] == [
        ("POST", f"{WAITING}/rulesets"),
        ("PUT", team.format(APPROVERS)),
        ("PUT", team.format(VOLUNTEERS)),
    ], api.writes


def test_the_rule_asks_the_approvers_and_exempts_only_maintain_and_admin():
    rule = sites.approver_rule(CONFIG, 3)
    assert {a["actor_id"] for a in rule["bypass_actors"]} == {2, 5}, "4 is Write: a volunteer"
    asked = rule["rules"][0]["parameters"]
    assert asked["required_reviewers"][0]["reviewer"] == {"id": 3, "type": "Team"}
    assert asked["required_approving_review_count"] == 1 and asked["dismiss_stale_reviews_on_push"]


def test_a_rule_somebody_loosened_is_put_back():
    for loosen in (
        lambda rule: rule.update(enforcement="disabled"),
        lambda rule: rule["bypass_actors"].append({"actor_id": 4, "actor_type": "RepositoryRole", "bypass_mode": "always"}),
        lambda rule: rule["rules"][0]["parameters"].update(required_reviewers=[]),
        lambda rule: rule.update(rules=[]),
    ):
        api = settled()
        api.rules[WAITING] = copy.deepcopy(api.rules[WAITING])
        loosen(api.rules[WAITING])
        assert "no working approver rule" in str(sites.run(api, CONFIG, "check")[1])
        sites.run(api, CONFIG, "apply")
        assert sites.rule_holds(api.rules[WAITING], CONFIG, 3)


def test_without_an_approvers_team_of_two_nothing_is_added():
    api = Fake(approvers=None)
    refused(api, "754")
    assert api.writes == []
    api = Fake()
    api.members = ["one"]
    refused(api, "needs two people")
    assert api.writes == []


def test_a_site_with_a_reachable_key_is_kept_out_and_named():
    for where, place in (
        ("repo_keys", ["TOKEN"]),
        ("org_keys", ["TOKEN"]),
        ("envs", {"staging": ([{"type": "branch_policy"}], ["TOKEN"])}),
    ):
        api = Fake(volunteers={WAITING}, approvers={WAITING}, ruled={WAITING})
        getattr(api, where)[WAITING] = place
        text, problems = sites.run(api, CONFIG, "apply")
        assert api.teams[VOLUNTEERS] == {STAGING} and problems == [], (where, api.teams)
        assert f"- {WAITING}: `TOKEN`" in text, text


def test_an_environment_that_waits_for_a_reviewer_is_not_reachable():
    api = Fake()
    api.envs[WAITING] = {"live": ([{"type": "required_reviewers"}], ["TOKEN"])}
    sites.run(api, CONFIG, "apply")
    assert api.teams[VOLUNTEERS] == WANTED


def test_an_organization_key_comes_with_the_step_that_limits_it():
    api = Fake()
    api.org_keys = {WAITING: ["SHARED"], STAGING: ["SHARED"]}
    text, _ = sites.run(api, CONFIG, "report")
    assert "- `SHARED`" in text and "Selected repositories" in text, text
    sites.run(api, CONFIG, "apply")
    assert api.writes == [], "every site has the key, so there is nothing to add"


def test_keys_that_cannot_be_listed_keep_a_site_out_of_the_live_run():
    api = Fake()
    api.no_keys = {WAITING}
    text, problems = sites.run(api, CONFIG, "report")
    assert problems == [] and "Keys not checked on 1 sites" in text, problems
    _, problems = sites.run(api, CONFIG, "apply")
    assert api.teams[VOLUNTEERS] == {STAGING} and WAITING in str(problems), problems


def test_a_site_that_went_live_loses_everything_before_anything_is_added():
    api = Fake(volunteers={LIVE}, approvers={LIVE}, ruled={LIVE})
    sites.run(api, CONFIG, "apply")
    assert [w[0] for w in api.writes[:3]] == ["DELETE"] * 3 and VOLUNTEERS in api.writes[0][1], api.writes
    assert api.teams[VOLUNTEERS] == api.teams[APPROVERS] == set(api.rules) == WANTED


def test_what_120_leaves_behind_is_tidied_and_is_no_alarm():
    api = Fake(volunteers=WANTED, approvers={*WANTED, LIVE}, ruled={*WANTED, LIVE})
    assert sites.run(api, CONFIG, "check")[1] == []
    sites.run(api, CONFIG, "apply")
    assert api.teams[APPROVERS] == set(api.rules) == WANTED


def test_one_site_trial_touches_only_that_site_and_its_undo_restores_the_start():
    api = Fake(volunteers={LIVE})
    sites.run(api, CONFIG, "apply", only="Waiting.org")
    assert api.teams[VOLUNTEERS] == {LIVE, WAITING} and set(api.rules) == {WAITING}
    sites.run(api, CONFIG, "apply", only="waiting.org", take_out=True)
    assert api.teams[VOLUNTEERS] == {LIVE} and api.teams[APPROVERS] == set() and api.rules == {}
    refused(api, "not a site that is waiting", only="copy.org")


def test_taking_everything_out_leaves_no_access_and_no_rule():
    api = settled()
    sites.run(api, CONFIG, "apply", take_out=True)
    assert api.teams[VOLUNTEERS] == api.teams[APPROVERS] == set() and api.rules == {}


def test_a_site_that_cannot_be_read_is_left_as_it_was_and_reported():
    api = settled()
    api.broken = {WAITING}
    _, problems = sites.run(api, CONFIG, "apply")
    assert api.teams[VOLUNTEERS] == WANTED and len(problems) == 1 and "waiting.org" in problems[0]
    assert WAITING not in str(api.writes), api.writes


def test_an_empty_answer_never_empties_the_team():
    api = settled()
    api.repos = []
    refused(api, "cannot be right")
    assert api.writes == []


def test_a_write_that_did_not_take_fails_the_run():
    api = Fake(volunteers=())
    api.ignore_writes = True
    refused(api, "approver rule")
    api = Fake(volunteers=(), ruled=WANTED)
    api.ignore_writes = True
    refused(api, "does not show the result")


def test_daily_check_fails_only_once_a_site_is_in_and_something_is_wrong():
    for quiet in (Fake(approvers=None), Fake(volunteers=()), settled()):
        assert sites.run(quiet, CONFIG, "check")[1] == []
    stale = sites.run(Fake({*WANTED, LIVE}, WANTED, WANTED), CONFIG, "check")[1]
    assert len(stale) == 1 and "1 to take out, 0 to add" in stale[0], stale
    assert "nobody can approve" in str(sites.run(Fake(WANTED, None), CONFIG, "check")[1])


def test_config_is_valid_and_every_reason_is_written():
    config = sites.load_config()
    assert config["team_slug"] == config["team_name"].lower().replace(" ", "-") == VOLUNTEERS
    assert config["approvers_team_slug"] == APPROVERS and config["rule_name"]
    assert "@" not in sites.CONFIG.read_text(encoding="utf-8"), "no addresses or logins in a public file"


def test_only_the_approved_job_can_write_and_it_shares_no_lock_with_120():
    flow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    look, act = flow["jobs"]["preflight"], flow["jobs"]["apply"]
    assert look["environment"] == "github-prod-read" and act["environment"] == "github-prod"
    assert "--apply" not in str(look) and "wr-all" not in str(look)
    gate = " ".join(act["if"].split())
    assert "github.event_name == 'workflow_dispatch'" in gate and "inputs.dry_run == false" in gate, gate
    assert flow["concurrency"]["group"] != "bulk-cutover-github-pages"
    # PyYAML reads the key `on` as True.
    inputs = flow[True]["workflow_dispatch"]["inputs"]
    assert inputs["dry_run"]["default"] is True and inputs["action"]["default"] == "put in"
    for job in (look, act):
        step = job["steps"][-1]
        assert step["env"]["IN_ONLY"] == "${{ inputs.only }}" and "set -euo pipefail" in step["run"]
        assert '--only "$IN_ONLY"' in step["run"] and "--take-out" in step["run"]


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_")]

if __name__ == "__main__":
    harden_report_streams()
    failures = 0
    for t in TESTS:
        try:
            t()
            print(f"  PASS {t.__name__}")
        except AssertionError as exc:
            failures += 1
            print(f"  FAIL {t.__name__}: {exc}")
    sys.exit(1 if failures else 0)
