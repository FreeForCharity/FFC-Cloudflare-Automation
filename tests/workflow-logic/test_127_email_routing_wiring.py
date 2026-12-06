"""Wiring tests for 127. Cloudflare - Email Routing Setup.

Both jobs build the argument list for `scripts/cloudflare-email-routing.ps1`
from step-level `env:` and call it as a NATIVE command (`pwsh -File ... @args`).
That shape has three ways to go quietly wrong, and each is pinned here by
running the REAL step body (extracted from the YAML) against a stub that
records exactly what it was bound:

  * the preview job must always pass `-DryRun` and the apply job never may --
    a preview without it would WRITE from the ungated read job;
  * an empty optional `aliases` must not be passed at all (an empty element
    vanishes from a native splat and `-Aliases` would bind the next token);
  * an empty required mapping (domain / destination) must fail closed before
    the script is called (#1150, ledger L214).

Structural checks pin the safety shape: preview on the ungated read
environment with read-scoped tokens, apply on the gated write environment
behind `dry_run == false`, `dry_run` defaulting to true, and the destination
address masked before any step maps it into `env:` (the repository and its
run logs are public).
"""

from __future__ import annotations

import pathlib
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_extract import child_env, find_step, load_workflow  # noqa: E402
from wf_report import harden_report_streams  # noqa: E402

WORKFLOW = "127-cloudflare-email-routing.yml"
CALLEE = "cloudflare-email-routing.ps1"
PREVIEW = ("preview", "Preview Email Routing plan")
APPLY = ("apply", "Apply Email Routing setup")
MAPPINGS = {
    "INPUT_DOMAIN": "${{ inputs.domain }}",
    "INPUT_DEST": "${{ inputs.destination_email }}",
    "INPUT_ALIASES": "${{ inputs.aliases }}",
    "INPUT_CATCH_ALL": "${{ inputs.catch_all }}",
    "INPUT_REPLACE": "${{ inputs.replace_existing }}",
}

# Records the bound parameters, one per line, and emits a JSON verdict on
# stdout like the real script so the step's summary code has something to read.
STUB = """[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Domain,
    [Parameter(Mandatory = $true)][string]$DestinationEmail,
    [string]$Aliases,
    [switch]$NoCatchAll,
    [switch]$ReplaceExisting,
    [switch]$DryRun
)
$lines = @(
    "Domain=[$Domain]",
    "Dest=[$DestinationEmail]",
    "Aliases=[$Aliases]",
    "AliasesBound=[$($PSBoundParameters.ContainsKey('Aliases'))]",
    "NoCatchAll=[$NoCatchAll]",
    "ReplaceExisting=[$ReplaceExisting]",
    "DryRun=[$DryRun]"
)
Set-Content -Path 'called.txt' -Value $lines -Encoding utf8
'{"success": true}'
exit 0
"""


def _wf() -> dict:
    return load_workflow(WORKFLOW)


def _run(job_step: tuple[str, str], **env: str) -> tuple[int, str, dict | None]:
    step = find_step(_wf(), *job_step)
    body = step["run"]
    assert "${{" not in body, f"{job_step} interpolates an expression into its body: {body!r}"
    with tempfile.TemporaryDirectory() as td:
        tmp = pathlib.Path(td)
        (tmp / "scripts").mkdir()
        (tmp / "scripts" / CALLEE).write_text(STUB, encoding="utf-8")
        (tmp / "step.ps1").write_text(body, encoding="utf-8")
        summary = tmp / "summary.md"
        overrides = {"GITHUB_STEP_SUMMARY": str(summary), **env}
        child = child_env(**overrides)
        for var in MAPPINGS:
            if var not in env:
                child.pop(var, None)
        proc = subprocess.run(
            ["pwsh", "-NoProfile", "-File", str(tmp / "step.ps1")],
            cwd=tmp,
            env=child,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=120,
        )
        called = tmp / "called.txt"
        bound = None
        if called.exists():
            bound = {}
            for line in called.read_text(encoding="utf-8-sig").splitlines():
                key, _, value = line.partition("=")
                bound[key] = value.strip("[]")
        return proc.returncode, proc.stdout + proc.stderr, bound


BASE = {
    "INPUT_DOMAIN": "example.org",
    "INPUT_DEST": "club@gmail.com",
    "INPUT_ALIASES": "",
    "INPUT_CATCH_ALL": "true",
    "INPUT_REPLACE": "false",
}


# --------------------------------------------------------------------------
# Structure
# --------------------------------------------------------------------------


def test_both_steps_take_every_input_through_env():
    for js in (PREVIEW, APPLY):
        step = find_step(_wf(), *js)
        assert (step.get("env") or {}) == MAPPINGS, (js, step.get("env"))


def test_preview_is_read_only_and_apply_is_gated():
    jobs = _wf()["jobs"]
    assert jobs["preview"]["environment"] == "cloudflare-prod-read"
    assert jobs["apply"]["environment"] == "cloudflare-prod-write"
    assert jobs["apply"]["needs"] == "preview"
    assert jobs["apply"]["if"].replace(" ", "") == "inputs.dry_run==false"

    def kv_scope(job: str) -> str:
        for s in jobs[job]["steps"]:
            if s.get("uses") == "./.github/actions/cloudflare-tokens-from-kv":
                return s["with"]["scope"]
        raise AssertionError(f"{job} does not load Cloudflare tokens")

    assert kv_scope("preview") == "read"
    assert kv_scope("apply") == "write"


def test_dry_run_defaults_to_true():
    doc = _wf()
    inputs = doc.get(True, doc.get("on"))["workflow_dispatch"]["inputs"]
    assert inputs["dry_run"]["type"] == "boolean"
    assert inputs["dry_run"]["default"] is True
    assert inputs["replace_existing"]["default"] is False


def test_destination_is_masked_before_any_step_maps_it():
    for job in ("preview", "apply"):
        steps = _wf()["jobs"][job]["steps"]
        names = [s.get("name") for s in steps]
        assert names[0] == "Mask destination address", (job, names)
        mask = steps[0]
        assert "add-mask" in mask["run"]
        assert "GITHUB_EVENT_PATH" in mask["run"]
        # The mask step must not itself carry the value in env: or its body.
        assert "env" not in mask, (job, mask.get("env"))
        assert "${{" not in mask["run"], mask["run"]


# --------------------------------------------------------------------------
# Behaviour (needs pwsh)
# --------------------------------------------------------------------------


def test_preview_always_passes_dry_run():
    rc, out, bound = _run(PREVIEW, **BASE)
    assert rc == 0, out
    assert bound and bound["DryRun"] == "True", (bound, out)
    assert bound["Domain"] == "example.org"
    assert bound["Dest"] == "club@gmail.com"


def test_apply_never_passes_dry_run():
    rc, out, bound = _run(APPLY, **BASE)
    assert rc == 0, out
    assert bound and bound["DryRun"] == "False", (bound, out)


def test_empty_aliases_are_not_passed():
    for js in (PREVIEW, APPLY):
        rc, out, bound = _run(js, **BASE)
        assert rc == 0, out
        assert bound["AliasesBound"] == "False", (js, bound)


def test_aliases_and_flags_reach_the_script():
    env = {**BASE, "INPUT_ALIASES": "info,contact", "INPUT_CATCH_ALL": "false", "INPUT_REPLACE": "true"}
    for js in (PREVIEW, APPLY):
        rc, out, bound = _run(js, **env)
        assert rc == 0, out
        assert bound["Aliases"] == "info,contact", (js, bound)
        assert bound["NoCatchAll"] == "True", (js, bound)
        assert bound["ReplaceExisting"] == "True", (js, bound)


def test_catch_all_on_does_not_pass_no_catch_all():
    rc, out, bound = _run(APPLY, **BASE)
    assert rc == 0, out
    assert bound["NoCatchAll"] == "False"
    assert bound["ReplaceExisting"] == "False"


def test_empty_required_mappings_fail_closed_without_calling_the_script():
    for var in ("INPUT_DOMAIN", "INPUT_DEST"):
        for js in (PREVIEW, APPLY):
            env = {**BASE, var: ""}
            rc, out, bound = _run(js, **env)
            assert rc != 0, (js, var, out)
            assert bound is None, (js, var, bound)
            assert f"{var} is empty" in out, (js, var, out)


def test_a_failing_script_fails_the_step():
    global STUB
    original = STUB
    STUB = original.replace("exit 0", "exit 1")
    try:
        rc, out, _ = _run(PREVIEW, **BASE)
        assert rc != 0, out
        assert "preview failed" in out, out
    finally:
        STUB = original


NEEDS_PWSH = {
    "test_preview_always_passes_dry_run",
    "test_apply_never_passes_dry_run",
    "test_empty_aliases_are_not_passed",
    "test_aliases_and_flags_reach_the_script",
    "test_catch_all_on_does_not_pass_no_catch_all",
    "test_empty_required_mappings_fail_closed_without_calling_the_script",
    "test_a_failing_script_fails_the_step",
}

TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_")]

if __name__ == "__main__":
    harden_report_streams()
    no_pwsh = shutil.which("pwsh") is None
    failures = 0
    for t in TESTS:
        if no_pwsh and t.__name__ in NEEDS_PWSH:
            print(f"  SKIP {t.__name__} (pwsh not installed in this environment; runs in CI)")
            continue
        try:
            t()
            print(f"  PASS {t.__name__}")
        except AssertionError as e:
            failures += 1
            print(f"  FAIL {t.__name__}: {str(e)[:400]}")
    sys.exit(1 if failures else 0)
