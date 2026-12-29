"""Unit tests for the non-truncating pagination helper (#1688).

The helper's entire contract is a NEGATIVE one: it must not return a prefix of a
set as though it were the set. So the load-bearing tests here are not the happy
paths -- a helper that simply forwarded `gh api --paginate` would pass those --
but the ones that feed it the shapes `--paginate` answers wrongly:

* `test_a_mid_loop_failure_raises_rather_than_returning_page_one` is the pre-fix
  control, derived from the shipped behaviour rather than hand-written: `gh api
  --paginate` writes the pages it has to **stdout** and exits non-zero, so the
  caller holds 100 plausible items with nothing in the data saying so. The fake
  runner reproduces exactly that (page 1 fine, page 2 rc=1). If this ever
  returns a value, the helper has become the thing it replaces.
* `test_the_page_cap_raises_instead_of_returning_a_partial_list` is the same
  defect reached without an error: every page full, so nothing failed and the
  set is still unfinished.
* `test_a_total_count_that_disagrees_with_a_short_final_page_raises` pins the
  second, independent witness. A short page says "no more"; `total_count` says
  there is. The repo's rule is to compare them, and the only honest answer when
  they contradict is neither.

`test_a_single_short_page_makes_exactly_one_request` is the discrimination
control: without it, "the end is always witnessed" is satisfied by a helper that
walks every page unconditionally, which would be correct and wasteful against a
shared 5,000/hr budget.
"""

from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_report import harden_report_streams

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
HELPER = REPO_ROOT / "scripts" / "gh_paginate.py"

_spec = importlib.util.spec_from_file_location("gh_paginate", HELPER)
gh_paginate = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(gh_paginate)


class FakeGh:
    """A `runner` that replays canned pages and records what was asked for.

    `pages` maps a 1-based page number to either a body string or a
    `(rc, stdout, stderr)` triple, so a per-page failure is expressible.
    """

    def __init__(self, pages: dict[int, object], default=(0, "[]", "")):
        self.pages = pages
        self.default = default
        self.calls: list[str] = []

    def __call__(self, args: list[str]) -> tuple[int, str, str]:
        endpoint = args[-1]
        self.calls.append(endpoint)
        page = int(endpoint.rsplit("page=", 1)[1].split("&", 1)[0])
        canned = self.pages.get(page, self.default)
        if isinstance(canned, tuple):
            return canned
        return 0, canned, ""


def _items(count: int, first: int = 0) -> str:
    return json.dumps([{"number": first + i} for i in range(count)])


# --- the shapes `--paginate` gets wrong ------------------------------------


def test_a_mid_loop_failure_raises_rather_than_returning_page_one():
    """The pre-fix control: page 1 is good, page 2 fails.

    This is `gh api --paginate`'s exact behaviour in the cloud-worker sandbox as
    #1688 measured it -- 100 items on stdout, rc=1, and an error naming the
    proxy rather than the truncation. The helper must produce no value at all.
    """
    fake = FakeGh({1: _items(100), 2: (1, "", "HTTP 403 from the proxy")})
    try:
        result = gh_paginate.paginate("repos/o/r/issues", runner=fake)
    except gh_paginate.GhPaginationError as exc:
        assert "page 2" in str(exc), f"the refusal must name the page: {exc}"
        assert "DISCARDED" in str(exc), (
            "the refusal must say the already-read items are dropped, not held"
        )
        assert "403" in str(exc), "the underlying stderr must survive into the message"
        return
    raise AssertionError(
        f"a mid-loop failure returned a value instead of raising: {result!r}"
    )


def test_the_page_cap_raises_instead_of_returning_a_partial_list():
    """Every page full, nothing failed, set unfinished -- the silent case.

    A helper that returned here would be wrong in the reassuring direction: no
    error, a round number of items, and a caller free to conclude "that is all
    of them".
    """
    fake = FakeGh({}, default=(0, _items(100), ""))
    try:
        result = gh_paginate.paginate("repos/o/r/issues", max_pages=3, runner=fake)
    except gh_paginate.GhPaginationError as exc:
        assert "short final page" in str(exc)
        assert len(fake.calls) == 3, "the cap must bound the loop, not be advisory"
        return
    raise AssertionError(f"the page cap returned a partial list: {result!r}")


def test_unparseable_json_raises_rather_than_reading_as_an_empty_page():
    """An empty page is the termination signal, so a page that cannot be parsed
    must never fall back to one: that would turn a broken response into a
    witnessed end."""
    fake = FakeGh({1: _items(100), 2: "<html>502 Bad Gateway</html>"})
    try:
        gh_paginate.paginate("repos/o/r/issues", runner=fake)
    except gh_paginate.GhPaginationError as exc:
        assert "not valid JSON" in str(exc)
        return
    raise AssertionError("an unparseable page was read as the end of the set")


def test_a_total_count_that_disagrees_with_a_short_final_page_raises():
    """Two witnesses, contradicting. Reporting either one is a guess."""
    fake = FakeGh({1: json.dumps({"total_count": 500, "workflows": [{"id": 1}]})})
    try:
        gh_paginate.paginate("repos/o/r/actions/workflows", runner=fake)
    except gh_paginate.GhPaginationError as exc:
        assert "total_count=500" in str(exc)
        assert "1 item" in str(exc)
        return
    raise AssertionError("a total_count contradiction was reported as a complete set")


# --- termination, from both sides -----------------------------------------


def test_a_short_final_page_returns_the_whole_set():
    fake = FakeGh({1: _items(100), 2: _items(5, first=100)})
    result = gh_paginate.paginate("repos/o/r/issues", runner=fake)
    assert result.pages == 2
    assert [i["number"] for i in result.items] == list(range(105))


def test_an_exact_multiple_terminates_on_the_trailing_empty_page():
    """100 items exactly: page 1 is full, so the end is NOT yet witnessed and a
    second request is required. Page 2's `[]` is the witness."""
    fake = FakeGh({1: _items(100), 2: "[]"})
    result = gh_paginate.paginate("repos/o/r/issues", runner=fake)
    assert len(result.items) == 100
    assert result.pages == 2
    assert len(fake.calls) == 2


def test_a_single_short_page_makes_exactly_one_request():
    """The discrimination control. A full page is the only thing that justifies a
    second request; anything shorter already proves there is no more."""
    fake = FakeGh({1: _items(7)})
    result = gh_paginate.paginate("repos/o/r/issues", runner=fake)
    assert len(result.items) == 7
    assert len(fake.calls) == 1, f"one short page cost {len(fake.calls)} requests"


# --- query construction ----------------------------------------------------


def test_per_page_is_forced_even_when_the_caller_wrote_a_smaller_one():
    """`--paginate` does not raise the page size and REST defaults to 30, which
    is a near-miss this repo has already recorded. A caller's 30 must not
    survive."""
    fake = FakeGh({1: _items(3)})
    gh_paginate.paginate("repos/o/r/issues?per_page=30&state=open", runner=fake)
    assert "per_page=100" in fake.calls[0]
    assert "per_page=30" not in fake.calls[0]
    assert "state=open" in fake.calls[0], "the caller's own filters must survive"


def test_a_page_parameter_in_the_endpoint_is_replaced_not_appended():
    """GitHub reads the LAST occurrence of a repeated parameter, so appending
    would work by accident and break when the order changed."""
    built = gh_paginate.endpoint_for_page("repos/o/r/issues?page=7", 2, 100)
    assert built.count("page=") == 2, built  # `page=` and `per_page=`
    assert "page=2" in built
    assert "page=7" not in built


def test_a_numeric_id_endpoint_is_refused_before_any_request():
    """The proxy answers this form with HTTP 403. Refusing locally keeps the
    remedy in the message instead of in a proxy error that names the wrong
    subsystem."""
    fake = FakeGh({1: _items(1)})
    try:
        gh_paginate.paginate("repositories/1096827732/issues", runner=fake)
    except gh_paginate.GhPaginationError as exc:
        assert "repos/{owner}/{repo}" in str(exc), "the remedy must be named"
        assert fake.calls == [], "the refusal must cost no request"
        return
    raise AssertionError("a numeric-id endpoint was paged instead of refused")


# --- wrapper objects -------------------------------------------------------


def test_an_envelope_endpoint_is_unwrapped_and_its_total_count_kept():
    """`actions/workflows`, `actions/runs` and `check-runs` wrap their list in an
    object -- the shape that makes `--paginate` emit `{...}{...}`."""
    fake = FakeGh({1: json.dumps({"total_count": 2, "workflows": [{"id": 1}, {"id": 2}]})})
    result = gh_paginate.paginate("repos/o/r/actions/workflows", runner=fake)
    assert [i["id"] for i in result.items] == [1, 2]
    assert result.total_count == 2


def test_a_wrapper_with_two_list_fields_demands_an_explicit_key():
    """Guessing which list to page is how a helper silently returns the wrong
    collection; the ambiguity is reported instead."""
    fake = FakeGh({1: json.dumps({"workflows": [{"id": 1}], "other": [{"id": 2}]})})
    try:
        gh_paginate.paginate("repos/o/r/actions/workflows", runner=fake)
    except gh_paginate.GhPaginationError as exc:
        assert "--key" in str(exc)
        return
    raise AssertionError("an ambiguous wrapper was unwrapped by guess")


def test_an_explicit_key_selects_the_named_list():
    fake = FakeGh({1: json.dumps({"workflows": [{"id": 1}], "other": [{"id": 2}]})})
    result = gh_paginate.paginate(
        "repos/o/r/actions/workflows", key="other", runner=fake
    )
    assert [i["id"] for i in result.items] == [2]


# --- the CLI ---------------------------------------------------------------


def _cli(*args: str, stub_dir: pathlib.Path | None = None) -> subprocess.CompletedProcess:
    """Run the helper end to end, optionally with `stub_dir` ahead of `PATH`.

    `env` is the WHOLE inherited environment plus overrides, spelled as a dict
    LITERAL so `scripts/check-subprocess-encoding.py` can read the
    `PYTHONIOENCODING` pin -- building the same dict in a variable first defeats
    that scanner, which then (correctly) reports the pin as unprovable. A
    scrubbed `env=` is how this repo's modules broke on Windows: a process that
    cannot start exits non-zero, which is indistinguishable from the system
    under test refusing its input (ledger L35).

    Pinning the CHILD's encoding matters as much as the parent's. Without it a
    Windows child emits cp1252, the decode raises on `subprocess`'s reader
    thread, `proc.stdout` comes back `None`, and the traceback blames the
    caller (#962).
    """
    path = os.environ.get("PATH", "")
    if stub_dir is not None:
        path = f"{stub_dir}{os.pathsep}{path}"
    return subprocess.run(
        [sys.executable, str(HELPER), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "PYTHONIOENCODING": "utf-8", "PATH": path},
        check=False,
    )


# A Python stub rather than a shell one on purpose: the shell version needs two
# levels of quoting to emit JSON, which is exactly the surface this repo's L88 /
# L135 rule is about (a doubled backslash in a command string collapses before
# any shell sees it). The first draft of this file lost a dict key that way and
# the stub reported `NameError` as a `gh` failure.
_GH_STUB_SOURCE = '''#!/usr/bin/env python3
"""Fake `gh`: page 1 is full (100 items), page 2 is short (5), rest empty."""

import json
import re
import sys

# Anchored on `?page=` / `&page=`, NOT a bare `in`: "per_page=100" contains the
# substring "page=1", so an unanchored test serves page 1 for every request and
# the walk never sees a short page. The first draft of this stub did exactly
# that, and the symptom was the page cap firing on a 105-item fixture.
match = re.search(r"[?&]page=(\\d+)", " ".join(sys.argv[1:]))
page = int(match.group(1)) if match else 1
if page == 1:
    items = [{"number": i} for i in range(100)]
elif page == 2:
    items = [{"number": i} for i in range(100, 105)]
else:
    items = []
print(json.dumps(items))
'''


def _gh_stub(tmp: pathlib.Path) -> pathlib.Path:
    """A `gh` on PATH that serves page 1 full and page 2 short.

    Written per-test rather than added to `harness/gh`: that stub is shared by
    60-odd modules, and a new `case` arm in it is a change to all of them.
    """
    stub = tmp / "gh"
    stub.write_text(_GH_STUB_SOURCE, encoding="utf-8", newline="\n")
    stub.chmod(0o755)
    return stub


def test_the_cli_emits_one_valid_json_array_not_concatenated_pages():
    """The shape `--paginate` cannot produce. It runs a `--jq` expression once
    per page and concatenates the outputs, so an array-building filter emits
    `[...][...]` -- invalid JSON that `gh` exits 0 on, failing later at a byte
    offset nowhere near the command that caused it."""
    with tempfile.TemporaryDirectory() as td:
        tmp = pathlib.Path(td)
        _gh_stub(tmp)
        proc = _cli("repos/o/r/issues", stub_dir=tmp)
    assert proc.returncode == 0, proc.stderr
    parsed = json.loads(proc.stdout)  # raises if the pages were concatenated
    assert isinstance(parsed, list)
    assert [i["number"] for i in parsed] == list(range(105))


def test_the_cli_field_flag_streams_one_value_per_line_over_all_pages():
    """The streaming shape an operator actually wants, spanning the page
    boundary -- the place a truncated read would stop at 100."""
    with tempfile.TemporaryDirectory() as td:
        tmp = pathlib.Path(td)
        _gh_stub(tmp)
        proc = _cli("repos/o/r/issues", "--field", "number", stub_dir=tmp)
    assert proc.returncode == 0, proc.stderr
    lines = proc.stdout.split()
    assert len(lines) == 105, f"expected 105 lines, got {len(lines)}"
    assert lines[0] == "0" and lines[-1] == "104"


def test_the_cli_exits_1_and_writes_nothing_to_stdout_on_a_refusal():
    """A refusal that printed a partial array would be the original defect with
    extra steps: the caller's `| jq` sees well-formed JSON and an exit code it
    was told not to read through a pipe (L50)."""
    proc = _cli("repositories/1096827732/issues", "--count")
    assert proc.returncode == 1, proc.stderr
    assert proc.stdout.strip() == "", (
        f"a refusal wrote {proc.stdout!r} to stdout; nothing may be emitted"
    )
    assert "#1688" in proc.stderr


def test_the_helper_is_named_where_agents_read_the_rule():
    """AGENTS.md (which CLAUDE.md imports) and the skill for GitHub reads both hold the rule for
    reads that feed a negative conclusion. A helper nobody is pointed at does not displace a
    mandated flag, so the coupling is asserted rather than hoped for."""
    for name in ("AGENTS.md", ".claude/skills/github-api-reads/SKILL.md"):
        text = (REPO_ROOT / name).read_text(encoding="utf-8")
        assert "scripts/gh_paginate.py" in text, (
            f"{name} does not name the helper, so its --paginate rule still "
            "sends readers to the flag alone (#1688 AC2)"
        )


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
