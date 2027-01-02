"""Workflow 761: the pre-published sites team. A fake GitHub, so no request leaves the machine."""

import importlib.util
import pathlib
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
    "stay_out": {"FFC-EX-copy.org": "Spare copy."},
}
TEAMS = f"/orgs/{sites.ORG}/teams"
TEAM = f"{TEAMS}/pre-published-sites/repos"


def repo(name, **over):
    return {"name": name, "private": False, "archived": False, "has_pages": True, **over}


class Fake:
    """Holds the organization's state and applies the writes it is sent."""

    def __init__(self, team=None):
        self.repos = [
            repo("FFC-EX-waiting.org"),
            repo("FFC-EX-Staging.org"),
            repo("FFC-EX-live.org"),
            repo("FFC-EX-copy.org"),
            repo("FFC-EX-nopages.org", has_pages=False),
            repo("FFC-EX-old.org", archived=True),
            repo("FFC-IN-ffcadmin.org"),
        ]
        self.domains = {"FFC-EX-live.org": "live.org", "FFC-EX-Staging.org": "staging.Staging.org"}
        self.team = team
        self.broken = set()
        self.writes = []
        self.ignore_writes = False

    def list(self, path):
        if path == f"/orgs/{sites.ORG}/repos?type=public":
            return self.repos
        if path == TEAMS:
            return [{"slug": "triagers"}] + ([{"slug": "pre-published-sites"}] if self.team is not None else [])
        if path == TEAM:
            return [{"name": n, "permissions": {"pull": True, **{r: True}}} for n, r in self.team.items()]
        raise AssertionError(path)

    def pages(self, name):
        if name in self.broken:
            return 404, None
        return 200, {"cname": self.domains.get(name)}

    def call(self, method, path, data=None, expected=(200,)):
        self.writes.append((method, path.rsplit("/", 1)[-1], data))
        if self.ignore_writes:
            return expected[0], None
        if method == "POST":
            self.team = {}
        elif method == "PUT":
            self.team[path.rsplit("/", 1)[-1]] = data["permission"]
        elif method == "DELETE":
            del self.team[path.rsplit("/", 1)[-1]]
        return expected[0], None


WANTED = {"FFC-EX-waiting.org": "push", "FFC-EX-Staging.org": "push"}


def test_only_sites_still_on_a_pages_address_are_wanted():
    waiting, left_out, unreadable = sites.classify(Fake(), CONFIG)
    assert waiting == ["FFC-EX-Staging.org", "FFC-EX-waiting.org"], waiting
    assert left_out == [("FFC-EX-copy.org", "Spare copy.")], left_out
    assert unreadable == []


def test_report_changes_nothing_and_is_not_a_failure():
    api = Fake(team={"FFC-EX-live.org": "push"})
    text, problems = sites.run(api, CONFIG, "report")
    assert api.writes == [] and problems == [], (api.writes, problems)
    assert "FFC-EX-live.org" in text.split("## To take out")[1].split("##")[0], text


def test_first_live_run_makes_the_team_and_adds_every_site_with_write():
    api = Fake()
    text, problems = sites.run(api, CONFIG, "apply")
    assert api.team == WANTED and problems == [], (api.team, problems)
    method, _, body = api.writes[0]
    assert method == "POST" and body["privacy"] == "closed" and "permission" not in body, body
    assert "was made by this run" in text


def test_a_site_that_went_live_is_taken_out_before_anything_is_added():
    api = Fake(team={"FFC-EX-live.org": "push", "FFC-EX-waiting.org": "push"})
    sites.run(api, CONFIG, "apply")
    assert api.team == WANTED, api.team
    assert [w[:2] for w in api.writes] == [("DELETE", "FFC-EX-live.org"), ("PUT", "FFC-EX-Staging.org")]


def test_stay_out_and_wrong_role_are_corrected():
    api = Fake(team={"FFC-EX-copy.org": "push", "FFC-EX-waiting.org": "admin", "FFC-EX-Staging.org": "push"})
    sites.run(api, CONFIG, "apply")
    assert api.team == WANTED, api.team


def test_a_site_that_cannot_be_read_is_left_as_it_was_and_reported():
    api = Fake(team=dict(WANTED))
    api.broken = {"FFC-EX-waiting.org"}
    _, problems = sites.run(api, CONFIG, "apply")
    assert api.writes == [] and len(problems) == 1 and "waiting.org" in problems[0], problems


def test_an_empty_answer_never_empties_the_team():
    api = Fake(team=dict(WANTED))
    api.repos = []
    try:
        sites.run(api, CONFIG, "apply")
    except sites.Blocked:
        assert api.writes == []
        return
    raise AssertionError("an empty list was believed")


def test_a_write_that_did_not_take_fails_the_run():
    api = Fake(team={})
    api.ignore_writes = True
    try:
        sites.run(api, CONFIG, "apply")
    except sites.Blocked as exc:
        assert "still differs" in str(exc)
        return
    raise AssertionError("the run did not notice")


def test_daily_check_fails_only_once_a_team_exists_and_is_out_of_date():
    assert sites.run(Fake(), CONFIG, "check")[1] == []
    assert sites.run(Fake(team=dict(WANTED)), CONFIG, "check")[1] == []
    stale = sites.run(Fake(team={**WANTED, "FFC-EX-live.org": "push"}), CONFIG, "check")[1]
    assert len(stale) == 1 and "1 to take out, 0 to add" in stale[0], stale


def test_config_is_valid_and_every_reason_is_written():
    config = sites.load_config()
    assert config["team_slug"] == "pre-published-sites"
    assert config["team_slug"] == config["team_name"].lower().replace(" ", "-")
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
    assert flow[True]["workflow_dispatch"]["inputs"]["dry_run"]["default"] is True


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
