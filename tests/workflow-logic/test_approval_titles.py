"""Every run that waits for Clarke's approval says in its title whether it is live, and what it does.

Clarke, 2026-12-26: "You can update the description of those types of runs so it makes more sense".
The title is the only text a waiting run shows before anything has run, so it opens with one of
three words, and the rest is a plain sentence naming the site, repository, order or ticket.

The titles are expressions, so these tests render them the way GitHub does, for the values a person
can pick, instead of looking for words in the source. 736 and 702 read their own old titles back;
the tests at the end feed them the title their workflow really makes.
"""

from __future__ import annotations

import functools
import importlib.util
import pathlib
import re
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from test_dry_run_visible_in_run_name import (  # noqa: E402
    _dispatch_inputs,
    _non_dispatch_triggers,
    _workflows as _read_workflows,
)
from wf_extract import REPO_ROOT  # noqa: E402
from wf_report import harden_report_streams  # noqa: E402

OPENING = re.compile(r"^(LIVE(, SPENDS MONEY)?|PREVIEW, \w+ nothing|CHECK ONLY, \w+ nothing): \S")
# A title is public. These inputs hold a person's address or words nobody has checked yet.
PRIVATE_INPUTS = re.compile(r"email|message|subject|json|entries|intake|reason|^head$|_ids$", re.I)

# The environments with a required reviewer, listed in docs/workflow-safety-and-approvals.md. The
# `*-read` ones open by themselves, so a run that only uses those never waits for anybody.
REVIEWED_ENVIRONMENTS = {
    "cloudflare-prod-write",
    "github-prod",
    "google-prod-write",
    "m365-prod",
    "whmcs-prod",
    "wpmudev-prod",
}

TOKEN = re.compile(r"\s*(?:('(?:[^']|'')*')|(&&|\|\||==|!=|[!(),])|([A-Za-z_][\w.-]*)|(\d+(?:\.\d+)?))")


def _number(v):
    if isinstance(v, bool) or v is None:
        return float(bool(v))
    if isinstance(v, str):
        try:
            return float(v) if v.strip() else 0.0
        except ValueError:
            return float("nan")
    return float(v)


def _equal(a, b) -> bool:
    if isinstance(a, str) and isinstance(b, str):
        return a.lower() == b.lower()
    return a == b if type(a) is type(b) else _number(a) == _number(b)


def _text(v) -> str:
    return "" if v is None else str(v).lower() if isinstance(v, bool) else str(v)


class _Expression:
    """The part of GitHub's expression language that the titles use."""

    def __init__(self, source: str, context: dict):
        self.context, self.tokens, at = context, [], 0
        source = source.strip()
        while at < len(source):
            m = TOKEN.match(source, at)
            assert m, f"cannot read the expression at: {source[at:at + 40]!r}"
            self.tokens.append(m)
            at = m.end()
        self.at = 0

    def _peek(self) -> str:
        return (self.tokens[self.at].group(2) or "") if self.at < len(self.tokens) else ""

    def _take(self, symbol: str) -> None:
        assert self._peek() == symbol, f"expected {symbol!r}"
        self.at += 1

    def value(self):
        out = self._or()
        assert self.at == len(self.tokens), "text left over after the expression"
        return out

    def _or(self):
        out = self._and()
        while self._peek() == "||":
            self._take("||")
            right = self._and()
            out = out or right
        return out

    def _and(self):
        out = self._compare()
        while self._peek() == "&&":
            self._take("&&")
            right = self._compare()
            out = out and right
        return out

    def _compare(self):
        out = self._unary()
        while self._peek() in ("==", "!="):
            same = self._peek() == "=="
            self.at += 1
            out = _equal(out, self._unary()) is same
        return out

    def _unary(self):
        if self._peek() == "!":
            self._take("!")
            return not self._unary()
        if self._peek() == "(":
            self._take("(")
            out = self._or()
            self._take(")")
            return out
        text, symbol, name, number = self.tokens[self.at].groups()
        assert symbol is None, f"unexpected {symbol!r}"
        self.at += 1
        if text is not None:
            return text[1:-1].replace("''", "'")
        if number is not None:
            return float(number)
        if name == "format":
            self._take("(")
            args = [self._or()]
            while self._peek() == ",":
                self._take(",")
                args.append(self._or())
            self._take(")")
            return re.sub(r"\{(\d+)\}", lambda m: _text(args[int(m.group(1)) + 1]), args[0])
        if name in ("true", "false"):
            return name == "true"
        assert name.split(".")[0] in ("inputs", "github"), f"unknown name {name!r}"
        return self.context.get(name)


def render(title: str, inputs: dict | None = None, **github) -> str:
    context = {f"inputs.{k}": v for k, v in (inputs or {}).items()}
    context.update({f"github.{k.replace('__', '.')}": v for k, v in github.items()})
    return re.sub(
        r"\$\{\{(.*?)\}\}", lambda m: _text(_Expression(m.group(1), context).value()), title, flags=re.S
    )


@functools.lru_cache(maxsize=None)
def _workflows() -> list:
    """Every workflow, read once: parsing them all takes seconds."""
    return list(_read_workflows())


def _waits_for_approval(doc: dict) -> bool:
    named = (job.get("environment") or "" for job in doc["jobs"].values())
    return any(
        REVIEWED_ENVIRONMENTS & set(re.findall(r"[\w-]+", str(e.get("name") if isinstance(e, dict) else e)))
        for e in named
    )


def _gated() -> list[tuple[str, str, dict]]:
    return [
        (path.name, str(doc.get("run-name") or ""), _dispatch_inputs(doc))
        for path, doc in _workflows()
        if _waits_for_approval(doc)
    ]


def _filled(inputs: dict, **chosen) -> dict:
    """What a person might type: the defaults, with something in every blank text box."""
    out = {}
    for name, spec in inputs.items():
        spec = spec or {}
        default, kind = spec.get("default"), spec.get("type")
        if kind == "boolean":
            out[name] = bool(default)
        elif kind == "choice":
            out[name] = default or spec["options"][0]
        else:
            out[name] = str(default) if default not in (None, "") else f"<{name}>"
    out.update(chosen)
    return out


def _title(name: str, **chosen) -> str:
    doc = next(d for p, d in _workflows() if p.name.startswith(f"{name}-"))
    return render(doc["run-name"], _filled(_dispatch_inputs(doc), **chosen))


def _choices(inputs: dict):
    """The defaults, then each choice and each tick box turned, one at a time."""
    yield {}
    for name, spec in inputs.items():
        spec = spec or {}
        if spec.get("type") == "boolean":
            yield {name: True}
            yield {name: False}
        for option in spec.get("options") or []:
            yield {name: option}


def test_every_title_opens_with_live_or_not():
    titles = _gated()
    assert len(titles) >= 70, f"only {len(titles)} workflows that wait for approval were found"
    bad = []
    for name, title, inputs in titles:
        for chosen in _choices(inputs):
            shown = render(title, _filled(inputs, **chosen))
            if not OPENING.match(shown) or "  " in shown.strip() or "()" in shown:
                bad.append(f"{name} {chosen}: {shown!r}")
    assert not bad, (
        "a run waiting for approval must say first whether it changes anything: open its run-name "
        "with 'LIVE: ', 'PREVIEW, changes nothing: ' or 'CHECK ONLY, changes nothing: ' and then "
        "say in plain words what it does and to what:\n" + "\n".join(bad)
    )


def test_a_preview_never_says_live_and_a_live_run_never_says_preview():
    seen, bad = 0, []
    for name, title, inputs in _gated():
        switch = next((k for k in inputs if k.lower() in ("dry_run", "dryrun")), None)
        if switch is None:
            continue
        for on in (True, False):
            # 241 and 754 have a mode that changes nothing whatever dry_run says.
            chosen = {"241": {"mode": "apply"}, "754": {"action": "add"}}.get(name[:3], {})
            shown = render(title, _filled(inputs, **chosen, **{switch: on}))
            if not shown.startswith("PREVIEW" if on else "LIVE"):
                bad.append(f"{name} {switch}={on}: {shown!r}")
            seen += 1
    assert seen >= 90 and not bad, f"{seen} titles checked\n" + "\n".join(bad)


def test_modes_that_write_say_live_and_modes_that_read_do_not():
    live = {
        ("113", "mode"): {"execute-register"},
        ("116", "mode"): {"execute"},
        ("226", "mode"): {"approve", "reconcile"},
        ("227", "mode"): {"deploy"},
        ("231", "mode"): {"execute"},
        ("242", "mode"): {"deploy", "keys"},
        ("244", "mode"): {"deploy"},
        ("247", "mode"): {"deploy", "config"},
        ("303", "action"): {"dkim-enable"},
        ("706", "mode"): {"deliver"},
    }
    docs = {p.name[:3]: d for p, d in _workflows()}
    for (number, field), writes in live.items():
        options = _dispatch_inputs(docs[number])[field]["options"]
        assert writes < set(options), f"{number}: {options}"
        for option in options:
            shown = _title(number, **{field: option})
            assert shown.startswith("LIVE") is (option in writes), f"{number} {option}: {shown}"


def test_the_risky_choices_are_in_the_title():
    assert _title("113", mode="execute-register", domain="x.org") == (
        "LIVE, SPENDS MONEY: register the domain x.org (price limit 20)"
    )
    for no_cap in ("0", "0.00"):
        assert "NO PRICE LIMIT" in _title("113", mode="execute-register", max_registration_cost=no_cap)
    assert "price limit 20" in _title("113", mode="execute-register", max_registration_cost="")
    assert "SHOW THE CODE" in _title("116", mode="execute", show_code=True)
    assert "SHOW THE CODE" not in _title("116", mode="execute")
    assert "MOVE ITS EMAIL" in _title("106", confirm_mail_change="x.org")
    assert "EMAIL" not in _title("106", confirm_mail_change="")
    assert "the WHOLE site" in _title("124", purge_everything=True)
    assert "email the client" in _title("211", send_email=True)
    assert "email" not in _title("211")
    # `dkim-check` creates the signing setup when it is asked to, so it is not only a check.
    assert _title("303", action="dkim-check", create_if_missing=True).startswith("LIVE: ")


def test_no_title_shows_an_email_address_or_unchecked_text():
    bad = []
    for name, title, inputs in _gated():
        private = [k for k in inputs if PRIVATE_INPUTS.search(k)]
        shown = render(title, {**_filled(inputs), **{k: f"SECRET-{k}" for k in private}})
        bad += [f"{name}: {k}" for k in private if f"SECRET-{k}" in shown]
    assert not bad, f"these inputs are shown in a public title: {bad}"


def test_runs_started_without_the_form_have_whole_titles():
    """Issue, schedule and cross-repository events send no inputs, and a blank must not show."""
    github = {
        "event__issue__number": 12,
        "event__issue__title": "x.org",
        "event__client_payload__domain": "x.org",
    }
    seen = 0
    for path, doc in _workflows():
        if not _waits_for_approval(doc) or not _non_dispatch_triggers(doc):
            continue
        # 761's daily run only reads: its one gated job refuses every event but a dispatch, so
        # nobody is ever asked to approve a run that the schedule started.
        if path.name.startswith("761-"):
            gate = doc["jobs"]["apply"]["if"]
            assert "github.event_name == 'workflow_dispatch'" in gate, gate
            continue
        shown = render(doc["run-name"], {}, **github)
        assert OPENING.match(shown) and "=)" not in shown, f"{path.name}: {shown!r}"
        assert re.search(r"12|x\.org", shown), f"{path.name}: {shown!r}"
        seen += 1
    assert seen >= 4, f"only {seen} found"


def test_702_and_736_can_read_back_the_titles_they_make():
    spec = importlib.util.spec_from_file_location("clone_702", REPO_ROOT / "scripts" / "clone-702-preflight.py")
    clone = importlib.util.module_from_spec(spec)
    sys.modules["clone_702"] = clone
    spec.loader.exec_module(clone)
    for dry in (True, False):
        assert clone.run_domain(_title("702", domain="X.org", ffc_ex_repo="", dry_run=dry)) == "x.org"
    assert clone.run_domain("Clone+deploy x.org -> FFC-EX-x.org (dry_run=false)") == "x.org"
    assert clone.run_domain("something else") == ""

    script = (REPO_ROOT / ".github" / "workflows" / "736-repo-archive.yml").read_text(encoding="utf-8")
    pattern = re.search(r"printf '%s' \"\$title\" \| sed -n -E '([^']+)'", script).group(1)

    def read_back(title: str) -> str:
        return subprocess.run(
            ["sed", "-n", "-E", pattern], input=title, capture_output=True, encoding="utf-8", timeout=30
        ).stdout.strip()

    assert read_back(_title("736", repo="FFC-EX-x.org", dry_run=True)) == "FFC-EX-x.org"
    assert read_back(_title("736", repo="FFC-EX-x.org", dry_run=False)) == "", "a live run is no preview"


def test_the_renderer_follows_githubs_rules():
    assert render("${{ inputs.a && 'yes' || 'no' }}", {"a": False}) == "no"
    assert render("${{ inputs.a && 'yes' || 'no' }}", {"a": "false"}) == "yes", "text is never false"
    assert render("${{ inputs.a }}|${{ inputs.b }}", {"a": True}) == "true|"
    assert render("${{ format('{0} it''s {1}', inputs.a, 'b') }}", {"a": "x"}) == "x it's b"
    assert render("${{ inputs.a == 0 && 'zero' || 'set' }}", {"a": "0.00"}) == "zero"
    assert render("${{ !inputs.a && inputs.b != 'X' && 'on' || 'off' }}", {"b": "x"}) == "off"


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
            print(f"  FAIL {t.__name__}: {type(e).__name__}: {str(e)[:3000]}")
    sys.exit(1 if failures else 0)
