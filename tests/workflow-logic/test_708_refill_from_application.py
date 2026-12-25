"""Tests for scripts/Update-CharitySiteFromApplication.ps1 and workflow 708.

Clarke, 2026-12-12: "We need to actually create paths to fix and update the
sites not just tell them to review something we already reviewed and know is
wrong." 708 reads a charity's application and runs the refill script over its
already-built FFC-EX repo; 701 runs the same script on a new site. The script
must fill what is still Free For Charity's, a build default or pending, and
must never overwrite what the charity put there.

Run: python3 tests/workflow-logic/test_708_refill_from_application.py
"""

from __future__ import annotations

import json
import pathlib
import shutil
import subprocess
import sys
import tempfile

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_extract import child_env
from wf_report import harden_report_streams

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "Update-CharitySiteFromApplication.ps1"
WF_708 = ROOT / ".github" / "workflows" / "708-website-refill-from-application.yml"
WF_701 = ROOT / ".github" / "workflows" / "701-website-provision.yml"

# A site as 701's Apply step leaves it for a sparse application: the charity's
# name, build defaults, and the gaps listed in `pending`.
SITE_CONFIG = """export type SiteConfig = {
  name: string
  pending?: string[]
}

export const siteConfig: SiteConfig = {
  name: 'Riverbend Food Pantry',
  tagline: 'Nonprofit Organization',
  mission: 'We feed families in Riverbend County every week.',
  donationUrl: '',
  volunteerUrl: '',
  description:
    'We feed families in Riverbend County every week. Learn about Riverbend Food Pantry, our team, and how to support our work.',
  shortDescription: 'We feed families in Riverbend County every week.',
  url: 'https://freeforcharity.github.io',
  twitterHandle: '',
  contactEmail: '',
  keywords: ['nonprofit', 'charity', 'donate', 'volunteer', 'Riverbend Food Pantry'],
  themeColor: '#ffffff',
  social: [],
  ein: '',
  phone: { display: '', tel: '' },
  addresses: [],
  guidestar: {
    profileUrl: '',
    directProfileUrl: '',
  },

  // Footer-standard fields still awaiting the charity; each renders a visible
  // 'awaiting information' placeholder until it is filled in.
  pending: ['email', 'donationUrl', 'volunteerUrl', 'guidestar', 'team'],
}
"""

TEAM_TS = """// Team member data

export type TeamMember = {
  name: string
  role: string
  linkedinUrl?: string
}

export const team: TeamMember[] = []

export const configuredTeam: TeamMember[] = team.filter((member) => member.name.trim())
"""

VISIBILITY_TS = """import { isPending, isSupportingOrgSite, siteConfig } from '@/lib/site.config'
import { configuredTeam } from '@/data/team'

export function programsSectionVisible(): boolean {
  return siteConfig.sections.showPrograms && isSupportingOrgSite()
}
"""

HOME_TSX = """import React from 'react'
import Hero from '@/components/home-page/Hero'
import Mission from '@/components/home-page/Mission'

const index = () => {
  return (
    <div>
      <Hero />
      <Mission />
    </div>
  )
}

export default index
"""

HEADER_TSX = """import { programsSectionVisible, teamSectionVisible } from '@/lib/section-visibility'

export const show = () => programsSectionVisible()
"""

NAV_TEST = """import React from 'react'
import { render } from '@testing-library/react'
import Header from '@/components/header'

describe('nav', () => {
  it('has no Programs link on a charity site', () => {})
})
"""

INPUTS = {
    "charity_name": "Riverbend Food Pantry",
    "footer_email": "info@riverbendpantry.org",
    "donation_url": "https://www.zeffy.com/en-US/donation-form/feed-the-valley",
    "leadership_lines": "Jane Q. Doe | Board President\nAnn Lee | Board Secretary",
    "site_json": json.dumps(
        {
            "tagline": "Food for every family in Riverbend",
            "description": "Riverbend Food Pantry hands out groceries every Saturday to families in need.",
            "keywords": ["food pantry", "Riverbend"],
            "programs": [
                {"title": "Saturday Pantry", "description": "Groceries every Saturday morning."},
                {"title": "School Backpacks", "description": "Weekend meals for students."},
            ],
        }
    ),
}


def make_site(td: pathlib.Path, *, with_programs_file: bool = False) -> pathlib.Path:
    repo = td / "site"
    for d in ("src/lib", "src/data", "src/app/home-page", "src/components/header", "__tests__/components", "public"):
        (repo / d).mkdir(parents=True, exist_ok=True)
    files = {
        "src/lib/site.config.ts": SITE_CONFIG,
        "src/data/team.ts": TEAM_TS,
        "src/lib/section-visibility.ts": VISIBILITY_TS,
        "src/app/home-page/index.tsx": HOME_TSX,
        "src/components/header/index.tsx": HEADER_TSX,
        "__tests__/components/nav-visibility.test.tsx": NAV_TEST,
        "public/security.txt": "Contact: mailto:clarkemoyer@freeforcharity.org\n",
    }
    if with_programs_file:
        files["src/data/programs.ts"] = (ROOT / "assets" / "site-programs" / "programs.ts").read_text(encoding="utf-8")
    for rel, text in files.items():
        (repo / rel).write_text(text, encoding="utf-8", newline="\n")
    return repo


def run(repo: pathlib.Path, inputs: dict) -> tuple[subprocess.CompletedProcess, dict]:
    with tempfile.TemporaryDirectory() as wd:
        inputs_file = pathlib.Path(wd) / "inputs.json"
        inputs_file.write_text(json.dumps(inputs), encoding="utf-8")
        summary_file = pathlib.Path(wd) / "summary.json"
        proc = subprocess.run(
            ["pwsh", "-NoProfile", "-NonInteractive", "-File", str(SCRIPT), "-RepoPath", str(repo),
             "-InputsPath", str(inputs_file), "-SummaryPath", str(summary_file)],
            capture_output=True, text=True, encoding="utf-8", env=child_env(), check=False, timeout=600,
        )
        summary = json.loads(summary_file.read_text(encoding="utf-8-sig")) if summary_file.exists() else {}
    assert proc.returncode == 0, f"rc={proc.returncode}\n{proc.stdout[-1500:]}\n{proc.stderr[-1500:]}"
    return proc, summary


def read(repo: pathlib.Path, rel: str) -> str:
    return (repo / rel).read_text(encoding="utf-8")


def snapshot(repo: pathlib.Path) -> dict:
    return {str(p.relative_to(repo)): p.read_bytes() for p in repo.rglob("*") if p.is_file()}


def test_fills_build_defaults_and_pending_fields():
    with tempfile.TemporaryDirectory() as td:
        repo = make_site(pathlib.Path(td))
        _, summary = run(repo, INPUTS)
        cfg = read(repo, "src/lib/site.config.ts")
        assert "tagline: 'Food for every family in Riverbend'" in cfg, cfg
        assert "hands out groceries every Saturday" in cfg
        assert "contactEmail: 'info@riverbendpantry.org'" in cfg
        assert "donationUrl: 'https://www.zeffy.com/en-US/donation-form/feed-the-valley'" in cfg
        assert "'food pantry'" in cfg and "'free hosting'" not in cfg
        # What is left is what the application did not give.
        assert "pending: ['volunteerUrl', 'guidestar']" in cfg, cfg
        assert "Contact: mailto:info@riverbendpantry.org" in read(repo, "public/security.txt")
        team = read(repo, "src/data/team.ts")
        assert "./team/jane-q-doe.json" in team and "./team/ann-lee.json" in team, team
        assert json.loads(read(repo, "src/data/team/ann-lee.json"))["role"] == "Board Secretary"
        assert any("team (2 people)" in c for c in summary["changed"]), summary
        assert any(s["item"].startswith("Candid") for s in summary["skipped"]), summary


def test_installs_the_programs_section_on_an_older_site():
    with tempfile.TemporaryDirectory() as td:
        repo = make_site(pathlib.Path(td))
        run(repo, INPUTS)
        programs = read(repo, "src/data/programs.ts")
        assert "title: 'Saturday Pantry'" in programs and "title: 'School Backpacks'" in programs, programs
        assert (repo / "src/components/home-page/Charity-Programs/index.tsx").exists()
        home = read(repo, "src/app/home-page/index.tsx")
        assert "import CharityPrograms from '@/components/home-page/Charity-Programs'" in home
        assert "<Mission />\n      <CharityPrograms />" in home, home
        vis = read(repo, "src/lib/section-visibility.ts")
        assert "import { configuredPrograms } from '@/data/programs'" in vis
        assert "export function anyProgramsSectionVisible" in vis
        header = read(repo, "src/components/header/index.tsx")
        assert "anyProgramsSectionVisible" in header and "{ programsSectionVisible," not in header, header
        assert "jest.mock('@/data/programs'" in read(repo, "__tests__/components/nav-visibility.test.tsx")


def test_fills_an_empty_programs_list_on_a_current_site():
    with tempfile.TemporaryDirectory() as td:
        repo = make_site(pathlib.Path(td), with_programs_file=True)
        run(repo, INPUTS)
        assert "title: 'Saturday Pantry'" in read(repo, "src/data/programs.ts")
        assert not (repo / "src/components/home-page/Charity-Programs").exists()


def test_never_overwrites_what_the_charity_put_there_and_reruns_change_nothing():
    with tempfile.TemporaryDirectory() as td:
        repo = make_site(pathlib.Path(td))
        run(repo, INPUTS)
        before = snapshot(repo)
        other = dict(INPUTS)
        other["footer_email"] = "someone-else@example.org"
        other["leadership_lines"] = "Not The Team | President"
        other["site_json"] = json.dumps(
            {"tagline": "A different tagline", "programs": [{"title": "Other", "description": "x"}]}
        )
        _, summary = run(repo, other)
        assert snapshot(repo) == before, "a second refill changed a value the first one filled"
        reasons = {s["item"]: s["reason"] for s in summary["skipped"]}
        assert "already has its own tagline" in reasons.get("tagline", ""), summary
        assert "already lists its own team" in reasons.get("team", ""), summary
        assert "already lists its own programs" in reasons.get("programs", ""), summary


def test_replaces_free_for_charitys_values_left_by_an_older_build():
    with tempfile.TemporaryDirectory() as td:
        repo = make_site(pathlib.Path(td))
        cfg = repo / "src/lib/site.config.ts"
        old = SITE_CONFIG.replace("contactEmail: ''", "contactEmail: 'clarkemoyer@freeforcharity.org'").replace(
            "pending: ['email', ", "pending: ["
        )
        cfg.write_text(old, encoding="utf-8", newline="\n")
        run(repo, INPUTS)
        assert "contactEmail: 'info@riverbendpantry.org'" in read(repo, "src/lib/site.config.ts")


def test_brand_colour_only_when_white_text_stays_readable():
    with tempfile.TemporaryDirectory() as td:
        repo = make_site(pathlib.Path(td))
        css = repo / "src/app/globals.css"
        css.write_text(":root {\n  --ffc-primary: #2a6682;\n}\n.btn { background: #2B627B; }\n", encoding="utf-8")
        light = dict(INPUTS, site_json=json.dumps({"brandColor": "#5FA8D3"}))
        _, summary = run(repo, light)
        assert "#2B627B" in css.read_text(encoding="utf-8")
        assert any(s["item"] == "brand colour" and "too light" in s["reason"] for s in summary["skipped"]), summary
        dark = dict(INPUTS, site_json=json.dumps({"brandColor": "#1B4965"}))
        run(repo, dark)
        text = css.read_text(encoding="utf-8")
        assert "#2B627B" not in text and "#2a6682" not in text and text.count("#1b4965") == 2, (
            "CSS gets lower-case hex, as prettier writes it: " + text
        )
        assert "themeColor: '#1B4965'" in read(repo, "src/lib/site.config.ts")


def test_brand_colour_also_replaces_the_hero_teal_and_orange():
    """Live review 2026-12-14 (ritualaztecainc): the hero keeps FFC's teal
    #2E6F8E and orange #E4731E after the brand colour is set."""
    with tempfile.TemporaryDirectory() as td:
        repo = make_site(pathlib.Path(td))
        hero = repo / "src/components/home-page/Hero/index.tsx"
        hero.parent.mkdir(parents=True)
        hero.write_text('<div className="bg-[#2E6F8E]" /><div className="bg-[#E4731E]" /><p className="text-[#2B627B]" />\n', encoding="utf-8")
        run(repo, dict(INPUTS, site_json=json.dumps({"brandColor": "#1D6358"})))
        text = hero.read_text(encoding="utf-8")
        assert "#2E6F8E" not in text and "#E4731E" not in text and text.count("#1D6358") == 2, text
        assert "#134039" in text, f"the orange band is not a shade of the brand: {text}"


def test_708_writes_only_behind_the_gate_and_701_runs_the_refill():
    wf = yaml.safe_load(WF_708.read_text(encoding="utf-8"))
    jobs = wf["jobs"]
    assert jobs["read"]["environment"] == "whmcs-prod-read"
    assert "environment" not in jobs["build"], "the build job must hold no credential"
    assert "secrets." not in yaml.safe_dump(jobs["build"])
    assert jobs["publish"]["environment"] == "github-prod"
    assert "dry_run == false" in jobs["publish"]["if"]
    publish = "\n".join(str(step.get("run", "")) for step in jobs["publish"]["steps"])
    assert "refs/heads/$branch" in publish and "'^\\.github/'" in publish, publish[-800:]
    text_701 = WF_701.read_text(encoding="utf-8")
    assert "Update-CharitySiteFromApplication.ps1" in text_701
    assert "SITE_JSON: ${{ needs.resolve.outputs.site_json }}" in text_701


def test_build_new_is_opt_in_and_pushes_only_an_untouched_starter():
    """Clarke, 2026-12-24: one approval builds every starter repo an application
    names. The default branch may be pushed only while the repo still has the
    template's single commit, checked in both the build and the gated job."""
    wf = yaml.safe_load(WF_708.read_text(encoding="utf-8"))
    inputs = (wf.get("on") or wf.get(True))["workflow_dispatch"]["inputs"]
    assert inputs["build_new"]["default"] is False
    build = "\n".join(str(s.get("run", "")) for s in wf["jobs"]["build"]["steps"])
    gate = build[build.index("if ($buildNew"):build.index("$entry.new = $new")]
    assert "-not $request.accepted" in gate and "-not $request.inputs.charity_name" in gate, "an unaccepted or unnamed application must not build a site"
    assert "$matched" in gate and "rev-list --count HEAD) -eq 1" in gate and "Free For Charity" in gate, gate
    publish = "\n".join(str(s.get("run", "")) for s in wf["jobs"]["publish"]["steps"])
    guard = publish.index("rev-list --count $head) -ne 1")
    push = publish.index('"refill:refs/heads/$default"')
    assert publish.index("if ($e.new)") < guard < push < publish.index("continue", push), "the starter check must precede the push"
    assert publish.count("refs/heads/$default") == 1


def test_a_new_site_does_not_keep_the_templates_address():
    """A site built from the template advertised ffcworkingsite1.org, the
    template's own domain, as its canonical address."""
    with tempfile.TemporaryDirectory() as td:
        repo = make_site(pathlib.Path(td))
        cfg = repo / "src/lib/site.config.ts"
        cfg.write_text(SITE_CONFIG.replace("https://freeforcharity.github.io", "https://ffcworkingsite1.org"), encoding="utf-8", newline="\n")
        (repo / "public/security.txt").write_text(
            "Canonical: https://ffcworkingsite1.org/FFC-IN-Footer_Only_Template/security.txt\n", encoding="utf-8")
        (repo / "scripts").mkdir()
        (repo / "src/data/team").mkdir()
        (repo / "scripts/check-drift.mjs").write_text(
            "const GITHUB_PAGES_PROJECT_PATH = '/FFC-IN-Footer_Only_Template'\n", encoding="utf-8")
        proc = subprocess.run(
            ["pwsh", "-NoProfile", "-NonInteractive", "-File", str(ROOT / "scripts/Apply-WebsiteReactTemplate.ps1"),
             "-RepoPath", str(repo), "-Domain", "riverbendpantry.org", "-CharityName", "Riverbend Food Pantry"],
            capture_output=True, text=True, encoding="utf-8", env=child_env(), check=False, timeout=600)
        assert proc.returncode == 0, proc.stdout[-1500:] + proc.stderr[-1500:]
        assert "url: 'https://freeforcharity.github.io'" in read(repo, "src/lib/site.config.ts")
        assert "https://freeforcharity.github.io/FFC-EX-riverbendpantry.org/security.txt" in read(repo, "public/security.txt")
        assert "'/FFC-EX-riverbendpantry.org'" in read(repo, "scripts/check-drift.mjs")


def test_a_site_with_no_application_changes_nothing_but_ffc_images():
    """Clarke, 2026-12-13 ("One batch run, images too"): a listed site that no
    application names is refilled with EMPTY inputs. That must leave every
    word and setting alone; only Free For Charity's images may change."""
    with tempfile.TemporaryDirectory() as td:
        repo = make_site(pathlib.Path(td))
        before = snapshot(repo)
        _proc, summary = run(repo, {})
        assert snapshot(repo) == before, "empty inputs changed the site"
        assert not [c for c in summary.get("changed", []) if "placeholder" not in c], summary


def test_708_takes_a_list_in_one_read_with_one_pr_per_site():
    wf = yaml.safe_load(WF_708.read_text(encoding="utf-8"))
    on = wf.get("on") or wf.get(True)
    assert "target_repos" in on["workflow_dispatch"]["inputs"]
    jobs = wf["jobs"]
    read_run = "\n".join(str(s.get("run", "")) for s in jobs["read"]["steps"])
    assert "-Domains $domains" in read_run and "-RequestDir" in read_run, "the list must be read in ONE sweep"
    build_run = "\n".join(str(s.get("run", "")) for s in jobs["build"]["steps"])
    assert "Get-ChildItem -LiteralPath request" in build_run and "out/plan.json" in build_run
    publish_run = "\n".join(str(s.get("run", "")) for s in jobs["publish"]["steps"])
    assert "change/plan.json" in publish_run and "the charity's own" in publish_run and "Superseded by" in publish_run


def test_application_junk_text_is_not_published():
    """Live review 2026-12-14 (stocktonbrainboosters PR 12): WHMCS swaps the
    links it strips for "[removed]", and applicants type "to be determined" or
    paste lorem ipsum. None of that may reach the site."""
    with tempfile.TemporaryDirectory() as td:
        repo = make_site(pathlib.Path(td))
        junk = dict(
            INPUTS,
            site_json=json.dumps(
                {
                    "tagline": "Brains [removed] grow here",
                    "description": "We fund clubs. Learn more at: [removed]",
                    "shortDescription": "We help kids. To get involved, email [removed].",
                    "programs": [
                        {"title": "Reading Club", "description": "Weekly reading for kids."},
                        {"title": "To be determined", "description": "Lorem ipsum dolor sit amet."},
                        {"title": "Program 3", "description": "TBD"},
                        {"title": "Program 2 is to be determined", "description": ""},
                    ],
                }
            ),
        )
        run(repo, junk)
        cfg = read(repo, "src/lib/site.config.ts")
        assert "[removed]" not in cfg and "tagline: 'Brains grow here'" in cfg, cfg
        assert "We fund clubs." in cfg and "Learn more at" not in cfg, "a sentence that lost its link stayed"
        assert "We help kids." in cfg and "email ." not in cfg and "email '" not in cfg, cfg
        progs = read(repo, "src/data/programs.ts") if (repo / "src/data/programs.ts").exists() else ""
        assert "Reading Club" in progs and "Lorem" not in progs and "To be determined" not in progs, progs
        assert "Program 3" not in progs, progs
        assert "Program 2" not in progs, "a placeholder sentence became a program card (stocktonbrainboosters)"


def test_a_full_ffc_template_site_is_left_for_a_rebuild():
    """Live review 2026-12-14 (cvrs-us, harmonycenterfoundation, minoritywealthgap,
    youngfatherscare): a site still named Free For Charity is FFC's whole
    template. Filling fields put the charity's EIN under "Free For Charity EIN",
    so nothing may change; it needs a 701 rebuild."""
    with tempfile.TemporaryDirectory() as td:
        repo = make_site(pathlib.Path(td))
        cfg = repo / "src/lib/site.config.ts"
        cfg.write_text(SITE_CONFIG.replace("name: 'Riverbend Food Pantry'", "name: 'Free For Charity'"), encoding="utf-8", newline="\n")
        before = snapshot(repo)
        _proc, summary = run(repo, INPUTS)
        assert snapshot(repo) == before, "a full FFC template site was changed"
        assert not summary["changed"] and any(s["item"] == "site" and "701" in s["reason"] for s in summary["skipped"]), summary


def test_no_social_links_leaves_social_alone():
    """Live review 2026-12-14: 40 PRs turned social: [] into [{ label: '', href: '' }]
    and dropped 'social' from pending when the application gave no links."""
    with tempfile.TemporaryDirectory() as td:
        repo = make_site(pathlib.Path(td))
        cfg = repo / "src/lib/site.config.ts"
        cfg.write_text(SITE_CONFIG.replace("'guidestar', 'team']", "'guidestar', 'team', 'social']"), encoding="utf-8", newline="\n")
        run(repo, dict(INPUTS, social_links=""))
        text = read(repo, "src/lib/site.config.ts")
        assert "social: []" in text and "label: ''" not in text, text
        assert "'social'" in text, "social was dropped from pending"



def test_a_site_without_a_config_name_is_named_by_its_header():
    """Live review 2026-12-14 (legioninthewoods, mitchellnchistory,
    freedomrisingusa): a copied or Footer-only site has no site.config name,
    so it kept grey placeholders although its live header has a clear logo.
    The name capture-header-mark.mjs writes beside the mark is used instead."""
    import importlib.util

    if importlib.util.find_spec("PIL") is None:
        print("    (Pillow not installed; drawing skipped)")
        return
    from PIL import Image

    with tempfile.TemporaryDirectory() as td:
        td = pathlib.Path(td)
        repo = td / "site"
        (repo / "public" / "Images").mkdir(parents=True)
        placeholders = ROOT / "assets" / "site-placeholders"
        for rel in ("Images/support-free-for-charity.webp", "apple-icon.png"):
            shutil.copyfile(placeholders / rel, repo / "public" / rel)
        mark = td / "mark.png"
        Image.new("RGBA", (60, 60), (150, 30, 40, 255)).save(mark)
        (td / "mark.png.json").write_text(json.dumps({"name": "Legion in the Woods", "description": "American Legion post"}), encoding="utf-8")
        summary_file = td / "summary.json"
        inputs_file = td / "inputs.json"
        inputs_file.write_text("{}", encoding="utf-8")
        proc = subprocess.run(
            ["pwsh", "-NoProfile", "-NonInteractive", "-File", str(SCRIPT), "-RepoPath", str(repo),
             "-InputsPath", str(inputs_file), "-SummaryPath", str(summary_file), "-MarkPath", str(mark)],
            capture_output=True, text=True, encoding="utf-8", env=child_env(), check=False, timeout=600,
        )
        assert proc.returncode == 0, proc.stdout[-1500:] + proc.stderr[-1500:]
        summary = json.loads(summary_file.read_text(encoding="utf-8-sig"))
        changed = " ".join(summary.get("changed", []))
        assert "the charity's own logo, icons and images" in changed and "Legion in the Woods" in changed, summary
        px = Image.open(repo / "public" / "apple-icon.png").convert("RGB").getpixel((90, 90))
        assert px == (150, 30, 40), f"the icon is not the header mark: {px}"

TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_")]

# Every case but the workflow-shape one runs the PowerShell script.
NEEDS_PWSH = {t.__name__ for t in TESTS} - {
    "test_708_writes_only_behind_the_gate_and_701_runs_the_refill",
    "test_708_takes_a_list_in_one_read_with_one_pr_per_site",
}

if __name__ == "__main__":
    harden_report_streams()
    have_pwsh = shutil.which("pwsh") is not None
    failures = 0
    for t in TESTS:
        if t.__name__ in NEEDS_PWSH and not have_pwsh:
            print(f"  SKIP {t.__name__} (pwsh not installed; runs in CI)")
            continue
        try:
            t()
            print(f"  PASS {t.__name__}")
        except AssertionError as e:
            failures += 1
            print(f"  FAIL {t.__name__}: {str(e)[:900]}")
    sys.exit(1 if failures else 0)
