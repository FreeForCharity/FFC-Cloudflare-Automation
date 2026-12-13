"""Tests for the "Manage this site" standard (scripts/manage-this-site-lib.mjs).

Every FFC-EX site's footer links to its own repository's README section
`## Manage this site`, which points site owners and site managers at the AI
setup and training on ffcadmin.org. Workflow 702 adds both to a site copy
(ffc-footer-lib.mjs and integrate-clone-into-nextjs.mjs).
"""

from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_report import harden_report_streams

REPO = pathlib.Path(__file__).resolve().parents[2]
LIB = REPO / "scripts" / "manage-this-site-lib.mjs"
FOOTER_LIB = REPO / "scripts" / "ffc-footer-lib.mjs"
WORKFLOW_702 = REPO / ".github" / "workflows" / "702-ffc-ex-clone-deploy.yml"
NODE = shutil.which("node") or "node"
URL = "https://github.com/FreeForCharity/FFC-EX-example.org#manage-this-site"


def call(lib, expr, *args):
    code = (
        "import(process.argv[1]).then(m => { const a = JSON.parse(process.argv[2]);"
        f" let r; try {{ r = {{ok: {expr}}}; }} catch (e) {{ r = {{err: String(e.message)}}; }}"
        " process.stdout.write(JSON.stringify(r)); })"
    )
    r = subprocess.run(
        [NODE, "-e", code, lib.as_uri(), json.dumps(list(args))],
        capture_output=True, text=True, encoding="utf-8", env=dict(os.environ),
    )
    assert r.returncode == 0, f"node failed rc={r.returncode}: {r.stderr[:300]}"
    return json.loads(r.stdout)


def test_the_link_goes_to_the_readme_section_of_the_sites_own_repo():
    assert call(LIB, "m.manageThisSiteUrl(a[0])", "FFC-EX-example.org") == {"ok": URL}
    assert call(LIB, "m.defaultRepoName(a[0])", "example.org") == {"ok": "FFC-EX-example.org"}


def test_a_name_that_could_break_out_of_html_is_refused_not_escaped():
    for bad in ['x"><script>', "a b", "", "../x", "x#y"]:
        out = call(LIB, "m.manageThisSiteUrl(a[0])", bad)
        assert "err" in out and "repository name" in out["err"], (bad, out)


def test_the_readme_section_names_the_repo_and_every_ffcadmin_page():
    sec = call(LIB, "m.manageThisSiteSection(a[0])", "FFC-EX-example.org")["ok"]
    assert sec.startswith("## Manage this site\n"), sec[:60]
    assert "`FreeForCharity/FFC-EX-example.org`" in sec
    for path in ("site-owner/", "site-owner/accept-invitation/", "site-owner/training/",
                 "site-owner/common-edits/", "training/web-developer/",
                 "developer-environment-setup/", "guides/"):
        assert f"(https://ffcadmin.org/{path})" in sec, path
    assert "FFC-IN-Claude-Plugins" in sec and "free-for-charity-helper.zip" in sec
    assert "project of" not in sec.lower()


def test_the_section_goes_before_the_first_real_heading_and_only_once():
    readme = "# Site\n\nIntro.\n\n```md\n## inside a fence\n```\n\n## How this site is built\n\nText\n"
    out = call(LIB, "m.ensureManageThisSiteSection(a[0], a[1])", readme, "FFC-EX-example.org")["ok"]
    i = out.index("## Manage this site")
    assert out.index("## inside a fence") < i < out.index("## How this site is built"), out
    again = call(LIB, "m.ensureManageThisSiteSection(a[0], a[1])", out, "FFC-EX-example.org")["ok"]
    assert again == out


def test_a_hand_edited_section_is_never_overwritten():
    readme = "# Site\n\n## Manage this site\n\nAsk Jo.\n"
    out = call(LIB, "m.ensureManageThisSiteSection(a[0], a[1])", readme, "FFC-EX-example.org")["ok"]
    assert out == readme


def test_the_footer_strip_carries_the_link_only_when_given_a_repo():
    with_repo = call(FOOTER_LIB, "m.ffcFooterHtml(a[0], a[1])", ["privacy-policy"], "FFC-EX-example.org")["ok"]
    assert f'href="{URL}"' in with_repo and ">Manage this site</a>" in with_repo, with_repo[:600]
    assert with_repo.index("Manage this site") < with_repo.index("Supported by"), with_repo[:600]
    without = call(FOOTER_LIB, "m.ffcFooterHtml(a[0])", ["privacy-policy"])["ok"]
    assert "Manage this site" not in without
    page = "<html><body><p>x</p></body></html>"
    out = call(FOOTER_LIB, "m.injectFfcFooter(a[0], a[1], a[2])", page, [], "FFC-EX-example.org")["ok"]
    assert '<nav aria-label="Policies"' in out and URL in out, out[:600]


def test_workflow_702_passes_the_target_repo_name_to_the_integrate_step():
    text = WORKFLOW_702.read_text(encoding="utf-8")
    assert "IN_REPO_NAME: ${{ steps.target.outputs.repo }}" in text
    assert '--repo-name "${IN_REPO_NAME:-FFC-EX-$IN_DOMAIN}"' in text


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
            print(f"  FAIL {t.__name__}: {str(e)[:400]}")
    sys.exit(1 if failures else 0)
