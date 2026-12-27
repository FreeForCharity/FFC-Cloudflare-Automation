"""701 and 102 say, before anybody approves, that a domain is in use. They warn and never block.

Clarke, 2026-12-26: "Define the fix we want to know if it is doing it but not necessarily to block
it." So both halves are held here: the warning reaches the job name a person approves, and nothing
the check does, or fails to do, can stop the run. What it checks has its own cases in
scripts/live-domain-warning.mjs --self-test.
"""

from __future__ import annotations

import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_extract import REPO_ROOT, child_env, load_workflow  # noqa: E402
from wf_report import harden_report_streams  # noqa: E402

W102 = "102-domain-add-ffc-cloudflare-and-whmcs.yml"
W701 = "701-website-provision.yml"
SCRIPT = REPO_ROOT / "scripts" / "live-domain-warning.mjs"
UNKNOWN = "COULD NOT CHECK if the domain is in use"
OPEN = {None, "cloudflare-prod-read"}


def _jobs(name: str) -> dict:
    return load_workflow(name)["jobs"]


def _needs(job: dict) -> list[str]:
    needs = job.get("needs", [])
    return [needs] if isinstance(needs, str) else needs


def _node() -> str:
    node = shutil.which("node")
    assert node, "node is needed to run scripts/live-domain-warning.mjs"
    return node


def _run_step(workflow: str, env: dict, no_network: bool = True) -> tuple[int, str, str, str]:
    """Run the job's own shell body, with fetch replaced so that no name is looked up."""
    body = _jobs(workflow)["live_check"]["steps"][-1]["run"]
    with tempfile.TemporaryDirectory() as td:
        tmp = pathlib.Path(td)
        out, page = tmp / "out", tmp / "page.md"
        out.touch()
        page.touch()
        stub = tmp / "stub.mjs"
        stub.write_text(
            "globalThis.fetch = async (u) => { throw new Error('no network here'); };\n"
            if no_network
            else env.pop("STUB"),
            encoding="utf-8",
        )
        step = tmp / "s.sh"
        step.write_text(body, encoding="utf-8")
        proc = subprocess.run(
            ["bash", "-e", str(step)],
            capture_output=True,
            encoding="utf-8",
            cwd=REPO_ROOT,
            timeout=60,
            env=child_env(
                os.path.dirname(_node()),
                GITHUB_OUTPUT=str(out),
                GITHUB_STEP_SUMMARY=str(page),
                NODE_OPTIONS=f"--import={stub.as_uri()}",
                **env,
            ),
        )
        return proc.returncode, proc.stdout, out.read_text(encoding="utf-8"), page.read_text(encoding="utf-8")


ENV_102 = {
    "IN_DOMAIN": "x.org",
    "IN_MOVES_NAMESERVERS": "true",
    "IN_RECORDS_PREVIEW_ONLY": "false",
    "IN_JUMP_START": "false",
}
ENV_701 = {"DOMAIN": "x.org", "CHANGES_DNS": "true", "DRY_RUN": "false"}

# A live site on another host with Google mail. The title tries to write its own table and note.
LIVE = """
const dns = {
  'x.org A': [[1, '203.0.113.9']], 'www.x.org A': [[1, '203.0.113.9']],
  'x.org MX': [[15, '1 aspmx.l.google.com.']], 'x.org NS': [[2, 'ada.ns.cloudflare.com.']],
};
globalThis.fetch = async (u) => {
  const url = new URL(u);
  if (url.hostname === 'cloudflare-dns.com') {
    const rows = dns[`${url.searchParams.get('name')} ${url.searchParams.get('type')}`] || [];
    return Response.json({ Status: 0, Answer: rows.map(([type, data]) => ({ type, data })) });
  }
  return new Response('<title>Helping | Hands\\n::error::pwned [a](http://e.vil)</title>');
};
"""


def test_the_scripts_own_cases_pass():
    proc = subprocess.run(
        [_node(), str(SCRIPT), "--self-test"], capture_output=True, encoding="utf-8", cwd=REPO_ROOT, timeout=60
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_the_check_needs_no_approval_and_cannot_stop_the_run():
    for name in (W102, W701):
        job = _jobs(name)["live_check"]
        assert "environment" not in job, name
        assert job["permissions"] == {"contents": "read"}, name
        assert job["continue-on-error"] is True, name
        assert all(s.get("continue-on-error") is True for s in job["steps"]), name
        assert "secrets." not in str(job), name
        for other_name, other in _jobs(name).items():
            condition = str(other.get("if", ""))
            assert "live_check" not in condition, f"{name}: {other_name} reads the warning in its if:"


def test_the_warning_is_there_before_the_approval_it_is_about():
    for name in (W102, W701):
        jobs = _jobs(name)
        for job_id, job in jobs.items():
            if job.get("environment") in OPEN or (name == W701 and job_id != "dns"):
                continue
            assert "live_check" in _needs(job), f"{name}: {job_id} can wait for approval before the check is done"
            shown = " ".join(job["name"].split())
            assert "needs.live_check.outputs.headline" in shown and UNKNOWN in shown, f"{name}: {job_id}: {shown}"
    # 102's first approval is its first job after the check: nothing that waits may come earlier.
    assert _needs(_jobs(W102)["whmcs_preflight"]) == ["live_check"]


def test_the_page_names_the_job_that_really_waits():
    text = SCRIPT.read_text(encoding="utf-8")
    for name, job_id, gate in (
        (W102, "whmcs_update_nameservers", "whmcs-prod"),
        (W102, "cloudflare_enforce_standard", "cloudflare-prod-write"),
        (W701, "dns", "cloudflare-prod-write"),
    ):
        job = _jobs(name)[job_id]
        said = job["name"].split(" (")[0]
        assert f'"{said}"' in text, f"{said!r} is not what the page calls it"
        assert job["environment"] == gate, job_id


def test_a_live_domain_is_warned_about_and_the_run_goes_on():
    code, log, out, page = _run_step(W102, {**ENV_102, "STUB": LIVE}, no_network=False)
    assert code == 0, log
    assert out == "headline=WARNING: website and email in use\n", out
    assert "**WARNING: the website and email of x.org are in use today, and this run stops both.**" in page, page
    assert "Mail goes to Google" in page and "128" in page, page
    code, log, out, page = _run_step(W701, {**ENV_701, "STUB": LIVE}, no_network=False)
    assert code == 0 and out == "headline=WARNING: website in use\n", out
    assert "skip_dns" in page, page


def test_a_strangers_page_title_cannot_write_on_ours():
    _, log, _, page = _run_step(W102, {**ENV_102, "STUB": LIVE}, no_network=False)
    assert "Helping Hands" in page, page
    assert "| Hands" not in page and "](http" not in page and "::error::" not in log + page, page
    notes = [line for line in log.splitlines() if line.startswith("::")]
    assert len(notes) == 1 and notes[0].startswith("::warning title="), notes
    assert "Helping" not in notes[0], notes


def test_when_it_cannot_tell_it_says_so_and_still_does_not_stop_the_run():
    for workflow, env in ((W102, ENV_102), (W701, ENV_701)):
        code, log, out, page = _run_step(workflow, dict(env))
        assert code == 0, log
        assert out == f"headline={UNKNOWN}\n", out
        assert "COULD NOT CHECK" in page and "Treat it as in use" in page, page
    # Something that is not a domain: 102 refuses it itself, and it is not repeated on the page.
    for bad in ("", "$(id)", "a b\nheadline=fine", "x.org/`id`"):
        code, log, out, page = _run_step(W102, {**ENV_102, "IN_DOMAIN": bad})
        assert code == 0 and out == f"headline={UNKNOWN}\n", (bad, out)
        assert "id" not in re.findall(r"`([^`]*)`", page), page


def test_every_headline_is_fixed_text():
    # It becomes a job name on a public page, so it may hold nothing read from the domain.
    source = SCRIPT.read_text(encoding="utf-8")
    block = source[source.index("const headline =") : source.index("return { level, headline")]
    assert set(re.findall(r"\$\{([^}]*)\}", block)) == {"stops.join(' and ')", "used.join(' and ')"}, block


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_")]

if __name__ == "__main__":
    harden_report_streams()
    failures = 0
    for t in TESTS:
        try:
            t()
            print(f"  PASS {t.__name__}")
        except Exception as e:  # noqa: BLE001 - one broken check must not hide the others
            failures += 1
            print(f"  FAIL {t.__name__}: {type(e).__name__}: {str(e)[:2000]}")
    sys.exit(1 if failures else 0)
