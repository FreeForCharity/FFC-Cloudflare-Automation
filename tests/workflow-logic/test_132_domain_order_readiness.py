"""A domain order stops, before anybody is asked to approve it, when the charity's site isn't ready.

Clarke, 2027-01-01: "we never buy a domain name for a site that does not have a charity-specific
maintainer added with at least write permissions", and "note the failure back on the run if they
don't have it. Same with other missing items." So three things are held here: what the check calls
missing, that a check which could not finish never lets an order through, and that 113 and 231 can't
reach their approval without it.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from test_approval_titles import _Expression  # noqa: E402
from wf_extract import REPO_ROOT, load_workflow  # noqa: E402
from wf_report import harden_report_streams  # noqa: E402

spec = importlib.util.spec_from_file_location("readiness", REPO_ROOT / "scripts" / "domain-order-readiness.py")
assert spec and spec.loader
R = importlib.util.module_from_spec(spec)
sys.modules["readiness"] = R
spec.loader.exec_module(R)

REPO = "FFC-EX-x.org"
SETTINGS = json.loads(R.CONFIG.read_text(encoding="utf-8"))

READY = """
import { x } from 'y'
export type SiteConfig = { name: string; pending?: readonly string[] }
export const siteConfig: SiteConfig = {
  name: 'Helping Hands', // the charity's
  /* donationUrl: '' is the template's */
  donationUrl: 'https://www.zeffy.com/donation-form/x',
  volunteerUrl:
    'https://www.idealist.org/en/nonprofit/x',
  contactEmail: 'hello@x.org',
  ein: '12-3456789',
  phone: { display: '(555) 010-0000', tel: '+15550100000' },
  addresses: [{ label: 'Main', lines: ['Raleigh, NC'], mapUrl: '' }],
  guidestar: { sealUrl: '', profileUrl: 'https://app.candid.org/profile/1', directProfileUrl: '' },
  social: [
    { label: 'Facebook', href: 'https://www.facebook.com/x' },
    { label: 'LinkedIn', href: 'https://www.linkedin.com/company/x' },
  ],
  supportedBy: { name: 'Free For Charity', url: process.env.URL ?? 'https://freeforcharity.org' },
  pending: [],
} as const
export function later() { return { name: '' } }
"""
HEADER = "<Image src={assetPath('/Images/logo.webp')} alt={siteConfig.name} />"


def _git(site: pathlib.Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(site), "-c", "user.name=t", "-c", "user.email=t@example.org"]
        + ["-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args],
        check=True,
        capture_output=True,
        env=dict(os.environ),
    )


def _site(td: str, config: str | None = READY, subject: str = "feat: add our logo and photos", **files) -> pathlib.Path:
    """A charity's repository with one commit. files: path with / written as __ -> text or bytes."""
    site = pathlib.Path(td) / "site"
    contents: dict[str, str | bytes] = {
        "package.json": "{}",
        "src/components/header/index.tsx": HEADER,
        "src/data/team.ts": "import m from './team/ann.json'\nexport const team = [m]",
        "src/data/team/ann.json": '{"name": "Ann Lee", "role": "Chair"}',
        "public/Images/logo.webp": b"a real logo",
        "public/Images/figma-hero-img.webp": b"a real photo",
    }
    if config is not None:
        contents["src/lib/site.config.ts"] = config
    contents.update({k.replace("__", "/"): v for k, v in files.items()})
    for path, body in contents.items():
        target = site / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(body if isinstance(body, bytes) else body.encode("utf-8"))
    _git(site.parent, "init", "-q", str(site))
    _git(site, "add", "-A")
    _git(site, "commit", "-q", "-m", subject)
    return site


def _states(config: str | None = READY, subject: str = "feat: add our logo and photos", **files) -> dict[str, str]:
    with tempfile.TemporaryDirectory() as td:
        rows = R.site_rows(_site(td, config, subject, **files), REPO, SETTINGS)
        return {r.item: r.state for r in rows}


def _person(login: str, push: bool = True, kind: str = "User") -> dict:
    return {"login": login, "type": kind, "permissions": {"pull": True, "push": push}}


def _maintainer(*collaborators: dict, named: str = "", roster: list | None = None, invited: str = "") -> R.Row:
    with tempfile.TemporaryDirectory() as td:
        site = pathlib.Path(td)
        (site / "ffc-content.json").write_text(json.dumps({"technicalPocGitHubUsername": named}), encoding="utf-8")
        people = {
            "collaborators": list(collaborators),
            "invitations": [{"invitee": {"login": invited}, "expired": False}] if invited else None,
            "roster": {"volunteers": roster} if roster else None,
        }
        return R.maintainer_row(people, REPO, site, SETTINGS)


def _run(*args: str, **fakes) -> tuple[int, str, str]:
    """(exit code, the run's page, what it prints) of the whole script, with GitHub replaced."""
    kept = {name: getattr(R, name) for name in fakes}
    with tempfile.TemporaryDirectory() as td:
        page, said = pathlib.Path(td) / "page", io.StringIO()
        old = os.environ.get("GITHUB_STEP_SUMMARY")
        os.environ["GITHUB_STEP_SUMMARY"] = str(page)
        try:
            for name, fake in fakes.items():
                setattr(R, name, fake)
            with redirect_stdout(said), redirect_stderr(io.StringIO()):
                code = R.main(list(args))
        finally:
            for name, real in kept.items():
                setattr(R, name, real)
            os.environ.pop("GITHUB_STEP_SUMMARY")
            if old is not None:
                os.environ["GITHUB_STEP_SUMMARY"] = old
        return code, page.read_text(encoding="utf-8"), said.getvalue()


# ------------------------------------------------------------------ the site


def test_a_filled_site_has_everything():
    assert set(_states().values()) == {"ok"}
    assert set(_states()) == set(R.LABELS) - {"maintainer"}


def test_each_empty_value_is_found_missing():
    for key, old, new in (
        ("email", "'hello@x.org'", "''"),
        ("ein", "'12-3456789'", "''"),
        ("donationUrl", "'https://www.zeffy.com/donation-form/x'", "''"),
        ("volunteerUrl", "'https://www.idealist.org/en/nonprofit/x'", "''"),
        ("phone", "'+15550100000'", "''"),
        ("address", "[{ label: 'Main', lines: ['Raleigh, NC'], mapUrl: '' }]", "[]"),
        ("guidestar", "'https://app.candid.org/profile/1'", "''"),
        ("facebook", "'https://www.facebook.com/x'", "'https://www.facebook.com/'"),
        ("linkedin", "'https://www.linkedin.com/company/x'", "''"),
        ("sections", "pending: []", "pending: ['donationUrl', 'team']"),
    ):
        assert old in READY, key
        states = _states(READY.replace(old, new))
        assert [k for k, v in states.items() if v == "missing"] == [key], f"{key}: {states}"


def test_a_team_with_no_names_is_missing_and_one_written_in_the_file_counts():
    assert _states(src__data__team__ann__json="x")["team"] == "ok"
    blank = {"src/data/team/ann.json": '{"name": " ", "role": ""}'}
    assert _states(**blank)["team"] == "missing"
    inline = {"src/data/team.ts": "type T = {\n  name: string\n}\nexport const team: T[] = [\n  { name: 'Ann Lee' },\n]"}
    assert _states(**inline)["team"] == "ok"
    assert _states(**{"src/data/team.ts": "type T = {\n  name: string\n}\nexport const team: T[] = []"})["team"] == "missing"


def test_the_untouched_template_is_not_a_site():
    for name in ("Free For Charity", ""):
        states = _states(READY.replace("'Helping Hands'", f"'{name}'"))
        assert states == {"site": "missing"}, name


def test_a_stand_in_logo_is_told_from_a_real_one():
    hero = "public/Images/figma-hero-img.webp"
    ours = (R.PLACEHOLDERS / "Images" / "logo.webp").read_bytes()
    assert _states(**{"public/Images/logo.webp": ours})["logo"] == "missing", "the placeholder picture itself"
    # A logo FFC drew from the charity's name has its own bytes, so the commit that made it tells.
    for subject in (
        "Initial commit",
        "chore: apply footer + leadership content",
        "fix: replace Free For Charity's images with the charity's own (#33)",
        "fix: fill the site from the CARES application (#11)",
    ):
        assert _states(subject=subject)["logo"] == "missing", subject
        assert _states(subject=subject)["photos"] == "missing", subject
    assert _states(subject="Replace placeholder logo with ANB logo")["logo"] == "ok"
    # Another file in the header is that file's own question.
    other = {"src/components/header/index.tsx": "src={assetPath('/hcl-logo.png')}", "public/hcl-logo.png": b"logo"}
    assert _states(**other)["logo"] == "ok"
    assert _states(**{**other, "src/components/header/index.tsx": "src={img.logo}"})["logo"] == "unchecked"
    assert _states(**{"src/components/header/index.tsx": "{/* No charity logo yet: show the name */}"})["logo"] == "missing"
    assert _states(**{hero: ours})["logo"] == "ok", "a photo is not the logo"


def test_a_real_logo_that_came_with_a_fill_in_commit_can_be_listed():
    settings = {**SETTINGS, "realImages": {hashlib.sha256(b"a real logo").hexdigest(): "x.org"}}
    with tempfile.TemporaryDirectory() as td:
        rows = R.site_rows(_site(td, subject="Initial commit"), REPO, settings)
    assert {r.item: r.state for r in rows}["logo"] == "ok"


def test_a_site_with_its_own_design_is_not_checked_and_says_so():
    states = _states(config=None)
    assert set(states.values()) == {"unchecked"}
    with tempfile.TemporaryDirectory() as td:
        people = pathlib.Path(td) / "people.json"
        people.write_text(json.dumps({"collaborators": [_person("solomon-vpmin")]}), encoding="utf-8")
        site = _site(td, None)
        # In site_maintainers.csv for this repository, so only the look at the site is left to do.
        args = ("--domain=vpmin.org", f"--site-dir={site}", f"--people={people}")
        code, page, out = _run(*args)
    assert code == 0 and "Look at the site first" in page and "::warning title=Look at the site::" in out


def test_a_settings_file_that_cannot_be_read_stops_the_order():
    try:
        _states("export const siteConfig = { name: 'Helping Hands'")
    except R.CheckFailed:
        return
    raise AssertionError("half a file was read as a site")


def test_a_link_in_the_site_is_not_followed():
    with tempfile.TemporaryDirectory() as td:
        site = _site(td)
        outside = pathlib.Path(td) / "secret"
        outside.write_text("x", encoding="utf-8")
        try:
            (site / "public" / "link").symlink_to(outside)
        except OSError:
            return  # a Windows host without the right to make links
        assert R.read_file(site, "public/link") is None
        assert R.read_file(site, "../secret") is None


# ------------------------------------------------------------------ the maintainer


def test_the_person_named_in_the_application_counts_once_they_can_write():
    assert _maintainer(_person("billg"), named="BillG").state == "ok"
    low = _maintainer(_person("billg", push=False), named="billg")
    assert low.state == "missing" and "only read" in low.found
    gone = _maintainer(_person("clarkemoyer"), named="billg")
    assert gone.state == "missing" and "`billg`" in gone.found
    waiting = _maintainer(_person("clarkemoyer"), named="billg", invited="billg")
    assert waiting.state == "missing" and "hasn't accepted" in waiting.found


def test_ffc_people_never_count_as_the_charitys():
    roster = [
        {"login": "helper", "side": "ffc", "repos": [REPO]},
        {"login": "ann", "side": "charity", "repos": [REPO]},
        {"login": "zed", "side": "charity", "repos": ["FFC-EX-other.org"]},
    ]
    for login in ("clarkemoyer", "helper", "phoganuci"):  # phoganuci: ffc-volunteer in the CSV
        assert _maintainer(_person(login), named=login, roster=roster).state == "missing", login
    assert _maintainer(_person("ann"), roster=roster).state == "ok"
    assert _maintainer(_person("ann", kind="Bot"), roster=roster).state == "missing"
    stranger = _maintainer(_person("zed"), roster=roster)
    assert stranger.state == "missing" and "no list says" in stranger.found and "site_maintainers.csv" in stranger.fix


def test_no_setting_can_turn_the_maintainer_into_a_warning():
    loose = {**SETTINGS, "items": dict.fromkeys(SETTINGS["items"], "warn")}
    verdict = R.judge([_maintainer(), R.Row("site", "missing", "x"), R.Row("logo", "missing", "x")], loose)
    assert [r.item for r in verdict["blocks"]] == ["maintainer", "site"]


def test_the_settings_are_what_clarke_chose():
    """2027-01-01, one question per item, then "Social media links to Facebook and LinkedIn should be required"."""
    blocks = {k for k, v in SETTINGS["items"].items() if v == "block"}
    assert blocks == {
        "site", "maintainer", "logo", "sections", "email", "ein", "team", "donationUrl", "facebook", "linkedin"
    }


def test_every_item_has_a_setting():
    assert set(SETTINGS["items"]) == set(R.LABELS)
    assert set(SETTINGS["items"].values()) <= {"block", "warn"}


# ------------------------------------------------------------------ the run


def _gh(path: str, *flags: str):
    if path == f"repos/FreeForCharity/{REPO}":
        return {"full_name": f"FreeForCharity/{REPO}", "archived": False}
    if "/collaborators" in path:
        return [[_person("ann")]]
    if path == R.ROSTER:
        return {"volunteers": [{"login": "ann", "side": "charity", "repos": [REPO]}]}
    raise FileNotFoundError(path)


def _clone(config: str = READY):
    def fake(repo: str, into: pathlib.Path) -> None:
        _site(str(into.parent), config)

    return fake


def test_a_ready_site_lets_the_order_go_on():
    code, page, out = _run("--domain=https://X.org/", gh=_gh, clone=_clone())
    assert code == 0 and "**Yes." in page and "::" not in out, page
    warned = READY.replace("'https://app.candid.org/profile/1'", "''")
    code, page, out = _run("--domain=x.org", gh=_gh, clone=_clone(warned))
    assert code == 0 and "| ⚠️ Warning | Candid profile |" in page and "::warning title=Candid profile::" in out


def test_a_missing_item_stops_the_order_and_the_page_says_how_to_fix_it():
    no_ein = _clone(READY.replace("'12-3456789'", "''"))
    code, page, out = _run("--domain=x.org", gh=_gh, clone=no_ein)
    assert code == 1 and "::error title=Missing: EIN::no EIN" in out
    assert "nothing was bought" in page and "| ❌ Missing | **EIN** | no EIN | Set it in" in page
    code, page, _ = _run("--domain=x.org", "--report-only=true", gh=_gh, clone=no_ein)
    assert code == 0 and "would be refused" in page


def test_a_domain_with_no_site_is_refused():
    def none(path, *flags):
        raise FileNotFoundError(path)

    code, page, _ = _run("--domain=x.org", gh=none)
    assert code == 1 and "no site for this domain yet" in page and "workflow 701" in page


def test_a_check_that_cannot_finish_never_lets_an_order_through():
    def down(path, *flags):
        raise R.CheckFailed("GitHub did not answer")

    def no_list(path, *flags):
        return down(path) if "/collaborators" in path else _gh(path)

    def bad_clone(repo, into):
        raise R.CheckFailed("no copy")

    for fakes in ({"gh": down}, {"gh": no_list, "clone": _clone()}, {"gh": _gh, "clone": bad_clone}):
        code, page, out = _run("--domain=x.org", **fakes)
        assert code == 1 and "COULD NOT CHECK" in page and "::error" in out, fakes
    for args in (["--domain=not a domain"], ["--domain=x.org", "--repo=FFC-IN-ffcadmin.org"], ["--domain=x.org", "--repo=a;b"]):
        assert _run(*args, gh=_gh, clone=_clone())[0] == 1, args


# ------------------------------------------------------------------ the workflows

W132 = "./.github/workflows/132-domain-order-readiness.yml"
RESULTS = ("success", "failure", "skipped", "cancelled")


def _goes(condition: str, **values) -> bool:
    """A job's `if`, with cancelled() read as false."""
    flat = condition.replace("!cancelled()", "true").replace("\n", " ")
    flat = flat.replace("true &&", "", 1).strip()
    # The expression reader knows `inputs.` and `github.`; the jobs' results go in under the second.
    context = {k.replace("needs.", "github.needs."): v for k, v in values["context"].items()}
    return bool(_Expression(flat.replace("needs.", "github.needs."), context).value())


def _context(mode: str, result: str) -> dict:
    return {
        "needs.resolve.result": "success",
        "needs.resolve.outputs.skip": "false",
        "needs.resolve.outputs.mode": mode,
        "needs.readiness.result": result,
    }


def test_113_cannot_reach_its_approval_with_a_site_that_is_not_ready():
    jobs = load_workflow("113-cloudflare-domain-register.yml")["jobs"]
    assert jobs["readiness"]["uses"] == W132 and "continue-on-error" not in jobs["readiness"]
    assert "readiness" in jobs["run"]["needs"] and jobs["run"]["environment"] == "cloudflare-prod-write"
    gate = jobs["run"]["if"]
    assert gate.startswith("!cancelled() && ")
    for mode in ("dry-run-register", "execute-register", "anything-new"):
        for result in RESULTS:
            assert _goes(gate, context=_context(mode, result)) is (result == "success"), (mode, result)
    for mode in ("search", "check"):
        assert all(_goes(gate, context=_context(mode, r)) for r in RESULTS), mode
    only = jobs["readiness"]["with"]["report_only"]
    assert only == "${{ needs.resolve.outputs.mode == 'check' }}"


def test_231_checks_a_new_domain_and_leaves_a_transfer_alone():
    jobs = load_workflow("231-whmcs-domain-order-add.yml")["jobs"]
    assert jobs["readiness"]["uses"] == W132 and "report_only" not in jobs["readiness"]["with"]
    job = jobs["add_order"]
    assert job["needs"] == ["readiness"] and job["environment"] == "whmcs-prod"
    for result in RESULTS:
        for kind in ("register", "transfer"):
            ok = _goes(job["if"], context={"inputs.order_type": kind, "needs.readiness.result": result})
            assert ok is (kind == "transfer" or result == "success"), (kind, result)


def test_nothing_else_in_the_repo_registers_a_domain():
    """A new way to buy has to come through the same check, so it has to be added here first."""
    users = [
        p.name
        for p in sorted((REPO_ROOT / ".github" / "workflows").glob("*.yml"))
        if any(s in p.read_text(encoding="utf-8") for s in ("cloudflare-domain-register.ps1", "whmcs-order-add.ps1"))
    ]
    assert users == ["113-cloudflare-domain-register.yml", "231-whmcs-domain-order-add.yml"]


def test_132_needs_no_approval_and_changes_nothing():
    doc = load_workflow("132-domain-order-readiness.yml")
    job = doc["jobs"]["check"]
    assert job["environment"] == "github-prod-read"
    assert doc["permissions"] == {"contents": "read", "id-token": "write"}
    assert "continue-on-error" not in str(job)


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]


def main() -> int:
    harden_report_streams()
    failed = 0
    for test in TESTS:
        try:
            test()
            print(f"  PASS {test.__name__}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"  FAIL {test.__name__}: {type(exc).__name__}: {exc}")
    print(f"{len(TESTS) - failed}/{len(TESTS)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
