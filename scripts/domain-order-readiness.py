#!/usr/bin/env python3
"""Is a charity's site ready for FFC to buy its domain?

Clarke, 2027-01-01, after a domain was bought for a site that was not ready:
"we never buy a domain name for a site that does not have a charity-specific maintainer added with
at least write permissions", then "add that check to a domain order and note the failure back on the
run if they don't have it. Same with other missing items."

Workflow 132 runs this, and 113 and 231 call 132 BEFORE the job that waits for approval, so nobody is
asked to approve an order that is going to be refused. Which items stop an order and which only
warn is config/domain-order-readiness.json.

What it reads: the site's repository (a clone, read as data and never run), who has write access to
it, and two public lists of who is from a charity. It changes nothing.

How a charity's maintainer is told from FFC's own people: they need write access to this one
repository, AND one of these has to name them for this charity: the application (the site's
ffc-content.json), sites-list/site_maintainers.csv, or the volunteer roster on ffcadmin.org. Somebody
with access whom none of them names does not count; the run names them and says which list to add
them to.

How a stand-in picture is told from a real one: its bytes are a known template or placeholder
picture (assets/site-placeholders), or the last change to it was one of FFC's own fill-in commits
(`standInCommits`), which draw a logo and pictures from the charity's name. A real picture that came
in with such a commit is listed by its sha256 in `realImages`.

  python3 scripts/domain-order-readiness.py --domain example.org [--repo FFC-EX-example.org]
  python3 scripts/domain-order-readiness.py --domain example.org --site-dir <clone> --people people.json

Needs `gh` (GH_TOKEN with read access to collaborators) and `git`, unless --site-dir and --people are
given. Exit codes: 0 the order may go on, 1 it may not (or the check could not finish), 2 usage.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
from typing import Any, NamedTuple

ROOT = pathlib.Path(__file__).resolve().parents[1]
ORG = "FreeForCharity"
CONFIG = ROOT / "config" / "domain-order-readiness.json"
MAINTAINERS = ROOT / "sites-list" / "site_maintainers.csv"
PLACEHOLDERS = ROOT / "assets" / "site-placeholders"
ROSTER = f"repos/{ORG}/FFC-IN-ffcadmin.org/contents/src/data/github-volunteers.json"
RUN_729 = f"https://github.com/{ORG}/FFC-Cloudflare-Automation/actions/workflows/729-repo-add-collaborator.yml"

DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}")
REPO = re.compile(r"[A-Za-z0-9._-]+")
LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}")

CONFIG_FILE = "src/lib/site.config.ts"
LOGO = "Images/logo.webp"
PHOTOS = {
    "Images/figma-hero-img.webp": "top of the page",
    "Images/Volunteer-with-Us.webp": "Volunteer",
    "Images/support-free-for-charity.webp": "Donate",
}
LABELS = {
    "site": "The charity's website",
    "maintainer": "A maintainer from the charity",
    "logo": "Logo",
    "sections": "Sections filled in",
    "email": "Public email",
    "ein": "EIN",
    "team": "Board and leadership names",
    "donationUrl": "Donation link",
    "volunteerUrl": "Volunteer link",
    "phone": "Public phone",
    "address": "City and state",
    "guidestar": "Candid profile",
    "facebook": "Facebook page",
    "linkedin": "LinkedIn page",
    "photos": "Real photos",
}
# What `pending` in the site's settings calls its fields, where that isn't an item above.
PENDING_LABELS = {"social": "Social media links"}
# These two are Clarke's rule, not a setting.
ALWAYS_BLOCK = ("site", "maintainer")


class Row(NamedTuple):
    item: str
    state: str  # ok | missing | unchecked
    found: str
    fix: str = ""


class CheckFailed(Exception):
    """The check could not finish, which is never the same as "the site is ready"."""


# ------------------------------------------------------------------ site.config.ts

TOKEN = re.compile(
    r"""\s+|//[^\n]*|/\*.*?\*/|(?P<str>'(?:\\.|[^'\\\n])*'|"(?:\\.|[^"\\\n])*"|`(?:\\.|[^`\\])*`)"""
    r"""|(?P<word>[A-Za-z_$][\w$]*)|(?P<num>-?\d[\w.]*)|(?P<sym>.)""",
    re.S,
)


def parse_config(source: str) -> dict[str, Any] | None:
    """The `siteConfig` object of a template site, read without running it.

    Values that are not plain text, lists or objects (a function call, a variable) read as None.
    """
    at = re.search(r"\bsiteConfig\b[^=;{]*=\s*(?=\{)", source)
    if not at:
        return None
    tokens: list[tuple[str, str]] = []
    for m in TOKEN.finditer(source, at.end()):
        if m.lastgroup:
            tokens.append((m.lastgroup, m.group()))
    pos = 0

    def sym() -> str:
        return tokens[pos][1] if pos < len(tokens) and tokens[pos][0] == "sym" else ""

    def skip_rest() -> None:
        """To the comma or bracket that ends this value."""
        nonlocal pos
        depth = 0
        while pos < len(tokens):
            s = sym()
            if depth == 0 and s and s in ",]}":
                return
            depth += (s in "([{" and s != "") - (s in ")]}" and s != "")
            pos += 1

    def value() -> Any:
        nonlocal pos
        if pos >= len(tokens):
            raise ValueError("the file ends too early")
        kind, text = tokens[pos]
        out: Any = None
        if kind == "str":
            pos += 1
            out = re.sub(r"\\(.)", r"\1", text[1:-1], flags=re.S)
            while sym() == "+" and pos + 1 < len(tokens) and tokens[pos + 1][0] == "str":
                out += tokens[pos + 1][1][1:-1]
                pos += 2
        elif text == "{":
            pos += 1
            out = {}
            while sym() != "}":
                if pos >= len(tokens):
                    raise ValueError("the file ends too early")
                kind, key = tokens[pos]
                if kind == "str":
                    key = key[1:-1]
                pos += 1
                if sym() == ":":
                    pos += 1
                    out[key] = value()
                skip_rest()
                if sym() == ",":
                    pos += 1
                elif sym() != "}":
                    raise ValueError("unexpected bracket")
            pos += 1
        elif text == "[":
            pos += 1
            out = []
            while sym() != "]":
                if pos >= len(tokens):
                    raise ValueError("the file ends too early")
                out.append(value())
                if sym() == ",":
                    pos += 1
                elif sym() != "]":
                    raise ValueError("unexpected bracket")
            pos += 1
        skip_rest() if out is None else skip_cast()
        return out

    def skip_cast() -> None:
        # `[...] as const`, `{...} satisfies X`
        if pos < len(tokens) and tokens[pos][1] in ("as", "satisfies"):
            skip_rest()

    try:
        return value()
    except (ValueError, RecursionError):
        return None


def text(config: dict[str, Any], *path: str) -> str:
    node: Any = config
    for key in path:
        node = node.get(key) if isinstance(node, dict) else None
    return node.strip() if isinstance(node, str) else ""


# ------------------------------------------------------------------ the site's files


def read_file(site: pathlib.Path, path: str) -> bytes | None:
    """One ordinary file of the clone. A link could point outside it, so links are not followed."""
    target = site / path
    try:
        real = target.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    if target.is_symlink() or not real.is_relative_to(site.resolve()) or not real.is_file():
        return None
    return real.read_bytes()


def read_json(site: pathlib.Path, path: str) -> Any:
    raw = read_file(site, path)
    try:
        return json.loads(raw.decode("utf-8-sig")) if raw else None
    except ValueError:
        return None


def known_pictures() -> dict[str, set[str]]:
    """path under public/ -> sha256 of every picture there that is not the charity's."""
    listed = json.loads((PLACEHOLDERS / "manifest.json").read_text(encoding="utf-8"))["files"]
    out = {path: set(hashes) for path, hashes in listed.items()}
    for path in out:
        ours = PLACEHOLDERS / path
        if ours.is_file():
            out[path].add(hashlib.sha256(ours.read_bytes()).hexdigest())
    return out


def last_change(site: pathlib.Path, path: str) -> str:
    """The subject of the newest commit that changed this file, or '' when git can't say."""
    done = subprocess.run(
        ["git", "-C", str(site), "log", "-1", "--format=%s", "--", path],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    return done.stdout.strip() if done.returncode == 0 else ""


def is_stand_in(site: pathlib.Path, path: str, settings: dict[str, Any], known: dict[str, set[str]]) -> bool:
    raw = read_file(site, f"public/{path}")
    if raw is None:
        return True
    digest = hashlib.sha256(raw).hexdigest()
    if digest in settings["realImages"]:
        return False
    if digest in known.get(path, set()):
        return True
    subject = last_change(site, f"public/{path}")
    return any(re.search(p, subject, re.I) for p in settings["standInCommits"])


def stand_in_logo(site: pathlib.Path, settings: dict[str, Any], known: dict[str, set[str]]) -> str | None:
    """The file the header shows in place of a real logo, '' for a real logo, None when it can't tell."""
    for folder in ("src/components/header", "src/components/Header"):
        raw = read_file(site, f"{folder}/index.tsx")
        if raw is not None:
            break
    else:
        return None
    source = raw.decode("utf-8", "replace")
    # What FFC's clean-up writes where it took its own logo out, and that logo loaded from FFC's site.
    if "No charity logo yet" in source or re.search(r"//(www\.)?freeforcharity\.org/\S+\.(png|webp|svg|jpe?g)", source):
        return LOGO
    named = re.findall(r"['\"`]/?((?:[\w-]+/)*[\w.-]+\.(?:webp|png|svg|jpe?g|gif|avif))['\"`]", source, re.I)
    if not named:
        return None
    return next((p for p in sorted(set(named)) if is_stand_in(site, p, settings, known)), "")


def team_names(site: pathlib.Path) -> int | None:
    """How many people the Team section names. The newest template counts only the listed files."""
    source = read_file(site, "src/data/team.ts")
    if source is None:
        return None
    code = source.decode("utf-8", "replace")
    files = re.findall(r"from\s+['\"]\./team/([\w.-]+\.json)['\"]", code)
    members = [read_json(site, f"src/data/team/{name}") for name in files]
    if not files:
        return len(re.findall(r"[{,]\s*name:\s*['\"`]\s*\w", code))
    return sum(1 for m in members if isinstance(m, dict) and str(m.get("name") or "").strip())


def site_rows(site: pathlib.Path, repo: str, settings: dict[str, Any]) -> list[Row]:
    edit = f"https://github.com/{ORG}/{repo}/blob/main/{CONFIG_FILE}"
    source = read_file(site, CONFIG_FILE)
    config = parse_config(source.decode("utf-8", "replace")) if source else None
    if config is None and source and b"siteConfig" in source:
        raise CheckFailed(f"the site's {CONFIG_FILE} could not be read")
    if config is None:
        if not any((site / f).is_file() for f in ("package.json", "index.html", "public/index.html")):
            return [Row("site", "missing", "the site's repository is empty", "Build the site with workflow 701 first")]
        why = "the site isn't built from FFC's template, so a script can't read this. Look at the site"
        return [Row(i, "unchecked", why) for i in LABELS if i not in ALWAYS_BLOCK]

    name = text(config, "name")
    if not name or name.lower() == "free for charity":
        return [
            Row(
                "site",
                "missing",
                "the repository still holds the empty template, under Free For Charity's name",
                "Fill the site from the charity's application with workflow 708, then order again",
            )
        ]
    rows = [Row("site", "ok", "set up in the charity's name")]
    at = f"Set it in [{CONFIG_FILE}]({edit})"

    def item(key: str, ok: bool, missing: str, fix: str = at) -> None:
        rows.append(Row(key, "ok", "there") if ok else Row(key, "missing", missing, fix))

    known = known_pictures()
    logo = stand_in_logo(site, settings, known)
    if logo is None:
        rows.append(Row("logo", "unchecked", "a script can't tell which picture the header shows. Look at the site"))
    else:
        item(
            "logo",
            not logo,
            "the header shows a stand-in, not the charity's own logo",
            f"Show the charity's logo in the header, from `public/{logo}`. If that file already is their logo, "
            "add its sha256 to `realImages` in config/domain-order-readiness.json",
        )

    pending = [p for p in config.get("pending") or [] if isinstance(p, str)]
    shown = [{**LABELS, **PENDING_LABELS}.get(p, "another section") for p in pending]
    item(
        "sections",
        not pending,
        'the page says "Awaiting information from the charity" for: ' + ", ".join(dict.fromkeys(shown)),
        f"Fill each one in and take it out of `pending` in [{CONFIG_FILE}]({edit})",
    )

    def https(value: str) -> bool:
        return bool(re.match(r"https://\S+$", value, re.I))

    item("email", bool(re.match(r"[^\s@]+@[^\s@]+\.\w+$", text(config, "contactEmail"))), "no public email")
    item("ein", len(re.sub(r"\D", "", text(config, "ein"))) == 9, "no EIN")
    people = team_names(site)
    if people is None:
        rows.append(Row("team", "unchecked", "the Team section wasn't found. Look at the site"))
    else:
        item(
            "team",
            people > 0,
            "the site names nobody",
            f"Add each person in [src/data/team](https://github.com/{ORG}/{repo}/tree/main/src/data/team)",
        )
    item("donationUrl", https(text(config, "donationUrl")), "no donation link, so Donate only opens an email")
    item("volunteerUrl", https(text(config, "volunteerUrl")), "no volunteer link, so Volunteer only opens an email")
    item("phone", bool(text(config, "phone", "tel")), "no public phone number")
    addresses = config.get("addresses")
    item("address", isinstance(addresses, list) and len(addresses) > 0, "no city and state")
    item("guidestar", https(text(config, "guidestar", "profileUrl")), "no Candid profile link")
    links = [text(s, "href") for s in config.get("social") or [] if isinstance(s, dict)]
    for key, where in (("facebook", "Facebook"), ("linkedin", "LinkedIn")):
        page = re.compile(rf"https://([a-z0-9-]+\.)*{key}\.com/[^/\s]", re.I)
        item(key, any(page.match(link) for link in links), f"no link to the charity's {where} page")
    # A site with its own design doesn't use the template's pictures, and then none is counted.
    photos = [
        where for p, where in PHOTOS.items() if (site / "public" / p).is_file() and is_stand_in(site, p, settings, known)
    ]
    item(
        "photos",
        not photos,
        "stand-in pictures at: " + ", ".join(photos),
        "Replace them with the charity's own photos, under the same file names in `public/Images`",
    )
    return rows


# ------------------------------------------------------------------ who can work on it


def charity_people(repo: str, site: pathlib.Path | None, roster: Any) -> tuple[set[str], set[str]]:
    """(logins named for this charity, logins known to be FFC's), lower case."""
    theirs: set[str] = set()
    ours: set[str] = set()
    with MAINTAINERS.open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            if row["side"] == "ffc-volunteer":
                ours.add(row["login"].lower())
            elif row["repo"].lower() == repo.lower():
                theirs.add(row["login"].lower())
    for person in (roster or {}).get("volunteers") or []:
        if person.get("side") == "ffc":
            ours.add(str(person.get("login")).lower())
        elif person.get("side") == "charity" and repo.lower() in [str(r).lower() for r in person.get("repos") or []]:
            theirs.add(str(person.get("login")).lower())
    content = read_json(site, "ffc-content.json") if site else None
    if isinstance(content, dict):
        named = str(content.get("technicalPocGitHubUsername") or "").strip().lstrip("@")
        if LOGIN.fullmatch(named):
            theirs.add(named.lower())
    return theirs, ours


def maintainer_row(
    people: dict[str, Any], repo: str, site: pathlib.Path | None, settings: dict[str, Any]
) -> Row:
    """people: {collaborators: [...], invitations: [...] or None, roster: {...} or None}"""
    theirs, ours = charity_people(repo, site, people.get("roster"))
    ours |= {p.lower() for p in settings["ffcPeople"]}
    theirs -= ours
    writers = [
        c["login"]
        for c in people["collaborators"]
        if (c.get("permissions") or {}).get("push") and c.get("type") != "Bot" and c["login"].lower() not in ours
    ]
    good = [w for w in writers if w.lower() in theirs]
    if good:
        return Row("maintainer", "ok", ", ".join(f"`{g}`" for g in sorted(good)) + " can change the site")
    add = f"Give the charity's person `maintain` access with [workflow 729]({RUN_729})"
    invited = [
        str((i.get("invitee") or {}).get("login"))
        for i in people.get("invitations") or []
        if (i.get("invitee") or {}).get("login") and not i.get("expired")
    ]
    waiting = [i for i in invited if i.lower() in theirs]
    if waiting:
        return Row(
            "maintainer",
            "missing",
            ", ".join(f"`{w}`" for w in waiting) + " was invited and hasn't accepted yet",
            f"Ask them to accept it at https://github.com/{ORG}/{repo}/invitations",
        )
    if writers:
        return Row(
            "maintainer",
            "missing",
            ", ".join(f"`{w}`" for w in sorted(writers)) + " can change the site, but no list says they are from the charity",
            "If they are, add them to sites-list/site_maintainers.csv with side `charity`. If not: " + add,
        )
    readers = {c["login"].lower(): c["login"] for c in people["collaborators"]}
    low = [readers[t] for t in sorted(theirs) if t in readers]
    if low:
        return Row("maintainer", "missing", f"`{low[0]}` can only read the site, not change it", add)
    named = f" The application names `{sorted(theirs)[0]}`" if theirs else ""
    return Row("maintainer", "missing", f"nobody from the charity can change the site.{named}", add)


# ------------------------------------------------------------------ result


def judge(rows: list[Row], settings: dict[str, Any]) -> dict[str, Any]:
    levels = {**settings["items"], **dict.fromkeys(ALWAYS_BLOCK, "block")}
    blocks = [r for r in rows if r.state == "missing" and levels[r.item] == "block"]
    warns = [r for r in rows if r.state == "missing" and levels[r.item] != "block"]
    unchecked = [r for r in rows if r.state == "unchecked"]

    def count(n: int, what: str) -> str:
        return f"{n} {what}{'' if n == 1 else 's'}"

    if blocks:
        headline = f"NOT READY: {count(len(blocks), 'thing')} missing"
    else:
        notes = [f"LOOK AT THE SITE, {len(unchecked)} not checked"] if unchecked else ["site is ready"]
        notes += [count(len(warns), "warning")] if warns else []
        headline = ", ".join(notes)
    return {"blocks": blocks, "warns": warns, "unchecked": unchecked, "headline": headline}


def render(domain: str, repo: str, rows: list[Row], verdict: dict[str, Any], report_only: bool) -> str:
    blocks, warns, unchecked = verdict["blocks"], verdict["warns"], verdict["unchecked"]
    out = [f"## Is the site ready for {domain}?", ""]
    if blocks:
        out.append(
            f"**No. {'An order would be refused' if report_only else 'The order was stopped, and nothing was bought'}.** "
            f"Fix what is marked Missing, then order again."
        )
    else:
        sure = "Look at the site first: some of it could not be checked" if unchecked else "Yes"
        out.append(f"**{sure}. Nothing that stops an order was found missing.**")
    out += ["", f"Site: https://github.com/{ORG}/{repo}", ""]
    if blocks or warns:
        out += ["| | What | What was found | How to fix it |", "| --- | --- | --- | --- |"]
        out += [f"| ❌ Missing | **{LABELS[r.item]}** | {r.found} | {r.fix} |" for r in blocks]
        out += [f"| ⚠️ Warning | {LABELS[r.item]} | {r.found} | {r.fix} |" for r in warns]
        out.append("")
    if unchecked:
        reasons = dict.fromkeys(r.found for r in unchecked)
        for why in reasons:
            names = ", ".join(LABELS[r.item] for r in unchecked if r.found == why)
            out += [f"- **Not checked:** {names}. {why[0].upper()}{why[1:]}.", ""]
    good = [r for r in rows if r.state == "ok"]
    if good:
        out += ["- **In place:** " + ", ".join(LABELS[r.item] for r in good) + ".", ""]
    out.append("Warnings never stop an order. The settings are in `config/domain-order-readiness.json`.")
    return "\n".join(out)


def publish(page: str, headline: str, notes: list[str]) -> None:
    print(page)
    for name, body in (("GITHUB_STEP_SUMMARY", f"{page}\n"), ("GITHUB_OUTPUT", f"headline={headline}\n")):
        if os.environ.get(name):
            with open(os.environ[name], "a", encoding="utf-8") as fh:
                fh.write(body)
    for note in notes:
        print(note)


# ------------------------------------------------------------------ GitHub


def gh(path: str, *flags: str) -> Any:
    done = subprocess.run(["gh", "api", *flags, path], capture_output=True, encoding="utf-8", errors="replace")
    if done.returncode != 0:
        if "HTTP 404" in done.stderr:
            raise FileNotFoundError(path)
        raise CheckFailed(f"GitHub did not answer {path.split('?')[0]}")
    try:
        return json.loads(done.stdout)
    except ValueError as exc:
        raise CheckFailed(f"GitHub's answer to {path.split('?')[0]} could not be read") from exc


def fetch_people(repo: str) -> dict[str, Any]:
    pages = gh(f"repos/{ORG}/{repo}/collaborators?affiliation=direct&per_page=100", "--paginate", "--slurp")
    people: dict[str, Any] = {"collaborators": [c for page in pages for c in page]}
    # Both only add detail. Without them the answer can get stricter, never looser.
    for key, path, flags in (
        ("invitations", f"repos/{ORG}/{repo}/invitations?per_page=100", ()),
        ("roster", ROSTER, ("-H", "Accept: application/vnd.github.raw+json")),
    ):
        try:
            people[key] = gh(path, *flags)
        except (CheckFailed, FileNotFoundError):
            people[key] = None
    return people


def clone(repo: str, into: pathlib.Path) -> None:
    """Full history (the newest change to each picture is asked for), files fetched as needed."""
    env = {**os.environ, "GIT_LFS_SKIP_SMUDGE": "1", "GIT_TERMINAL_PROMPT": "0"}
    done = subprocess.run(
        ["git", "-c", "core.symlinks=false", "clone", "--quiet", "--filter=blob:none", "--single-branch"]
        + [f"https://github.com/{ORG}/{repo}.git", str(into)],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    if done.returncode != 0:
        raise CheckFailed("the site's repository could not be copied")


def check(domain: str, asked: str, site_dir: str, people_file: str, settings: dict[str, Any]) -> tuple[str, list[Row]]:
    repo = asked or f"FFC-EX-{domain}"
    people = json.loads(pathlib.Path(people_file).read_text(encoding="utf-8")) if people_file else None
    if not site_dir:
        try:
            found = gh(f"repos/{ORG}/{repo}")
        except FileNotFoundError:
            fix = "Build the site first with workflow 701 and `skip_dns` ticked, which needs no domain"
            return repo, [
                Row("site", "missing", "there is no site for this domain yet", fix),
                Row("maintainer", "missing", "there is no site for anyone to look after", "Comes after the site"),
            ]
        repo = found["full_name"].split("/")[-1]
        if found.get("archived"):
            return repo, [Row("site", "missing", "the site's repository is archived", "Unarchive it with workflow 736")]
    people = people or fetch_people(repo)
    with tempfile.TemporaryDirectory() as td:
        site = pathlib.Path(site_dir or td) / ("" if site_dir else "site")
        if not site_dir:
            clone(repo, site)
        rows = site_rows(site, repo, settings)
        return repo, [maintainer_row(people, repo, site, settings), *rows]


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Is a charity's site ready for FFC to buy its domain?")
    parser.add_argument("--domain", required=True)
    parser.add_argument("--repo", default="", help="the site's repository, when it isn't FFC-EX-<domain>")
    parser.add_argument("--report-only", default="false", choices=["true", "false"])
    parser.add_argument("--site-dir", default="")
    parser.add_argument("--people", default="")
    args = parser.parse_args(argv)
    report_only = args.report_only == "true"

    domain = re.sub(r"^https?://", "", args.domain.strip().lower())
    domain = re.sub(r"[/?#].*$", "", domain).strip(".")
    asked = args.repo.strip().split("/")[-1]
    try:
        if not DOMAIN.fullmatch(domain):
            raise CheckFailed("that is not a domain name")
        if asked and not (REPO.fullmatch(asked) and asked.lower().startswith("ffc-ex-")):
            raise CheckFailed("the site's repository must be one of FFC's FFC-EX- repositories")
        settings = json.loads(CONFIG.read_text(encoding="utf-8"))
        repo, rows = check(domain, asked, args.site_dir, args.people, settings)
        verdict = judge(rows, settings)
    except (CheckFailed, FileNotFoundError, KeyError, OSError, TypeError) as exc:
        why = str(exc) if isinstance(exc, CheckFailed) else "something in the check broke"
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        publish(
            f"## Is the site ready?\n\n**COULD NOT CHECK: {why}.** An order is stopped until the check has run. Run it again.",
            "COULD NOT CHECK the site",
            [f"::{'warning' if report_only else 'error'} title=Site not checked::{why}"],
        )
        return 0 if report_only else 1

    level = "warning" if report_only else "error"
    plain = re.compile(r"\[([^\]]*)\]\([^)]*\)")
    notes = [f"::{level} title=Missing: {LABELS[r.item]}::{r.found}. {plain.sub(r'\1', r.fix)}." for r in verdict["blocks"]]
    notes += [f"::warning title={LABELS[r.item]}::{r.found}" for r in verdict["warns"]]
    publish(render(domain, repo, rows, verdict, report_only), verdict["headline"], notes)
    return 1 if verdict["blocks"] and not report_only else 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    sys.exit(main(sys.argv[1:]))
