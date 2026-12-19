#!/usr/bin/env python3
"""Generate the workflow catalog from the workflow files themselves.

Parses every .github/workflows/*.yml plus docs/workflow-safety-and-approvals.md and emits:
  1. docs/workflow-catalog.json  — machine-readable catalog (consumed by the public
     automation page on ffcadmin.org and by AI agents picking a workflow);
  2. the AUTO-GENERATED CATALOG section of .github/workflows/README.md (between the
     <!-- catalog:begin --> / <!-- catalog:end --> markers).

Run from the repo root:  python3 scripts/generate-workflow-catalog.py
CI treats a dirty regeneration as a failure (run with --check).

WHAT THE `inputs` FIELD IS FOR, AND WHAT IT DOES NOT PROVE (#1805)
    Each row carries the workflow's declared `workflow_dispatch` /
    `workflow_call` input names. The point is NOT that the catalog needs the
    list -- it is that the safety doc's `guard` prose names inputs ("refuses
    live sites unless `force=true`"), and that sentence can go stale the moment
    a workflow moves a refusal onto a different input. #1796 did exactly that:
    it moved 702's sibling-domain scan off `force` and onto a new
    `force_sibling`, and two operator-facing files went on saying `force=true`
    through five green reviews. The run's own `::error::` ended up telling the
    operator the published doc was wrong.

    With the names in the catalog, any add, remove or rename fails `--check`
    until the catalog is regenerated -- and the regeneration diff lands in the
    same file, a few lines from the `guard` text, in the same PR that changed
    the behaviour. That is the whole mechanism: it puts the prose in front of
    the person who just changed what it describes.

    SO BE PRECISE ABOUT THE LIMIT: a green `--check` means "nobody added or
    removed an input since the catalog was written". It does NOT mean the
    safety doc describes the workflow, and it cannot. The guard sentence is
    prose about which input gates which refusal, and nothing here reads the
    conditions that produce a refusal. Do not read a passing `--check` as
    verification of the `guard` column.

    A NAME-EXISTENCE CHECK WAS TRIED AND DOES NOT WORK -- do not rebuild it.
    #1805 measured it: extracting every `name=value` token from all 126 `guard`
    cells and checking each name against the workflow's declared inputs
    returned 0 mismatches, including on #1796's own pre-fix tree. `force` was
    still a declared input; it had simply stopped gating the refusal the
    sentence attributed to it. The failure was in the reassuring direction.
"""
import glob
import json
import re
import sys

import yaml

WF_GLOB = ".github/workflows/*.yml"
SAFETY_DOC = "docs/workflow-safety-and-approvals.md"
OUT_JSON = "docs/workflow-catalog.json"
README = ".github/workflows/README.md"

CATEGORIES = {
    "1": ("Cloudflare / DNS / Domain", "CF"),
    "2": ("WHMCS", "WHMCS"),
    "3": ("Microsoft (M365 / Azure / Graph)", "MS"),
    "4": ("Zeffy", "ZEFFY"),
    "5": ("Google", "GOOGLE"),
    "6": ("WPMUDEV", "WPMUDEV"),
    "7": ("GitHub (Website + Repo)", "GH"),
    "8": ("Candid (GuideStar)", "CANDID"),
    "9": ("Reserved", "-"),
}


def trigger_names(doc) -> list[str]:
    """Top-level trigger names from a parsed workflow document.

    `on:` is the boolean True in YAML 1.1, so both keys have to be tried -- a
    reader that checks only the string sees a workflow with no triggers at all.
    The three legal shapes (`on: push`, `on: [a, b]`, `on: {a: {...}}`) all
    normalise here; anything else yields [] rather than raising, because a
    catalog row is not the right place to fail a whole regeneration.
    """
    block = trigger_block(doc)
    if isinstance(block, str):
        return [block]
    if isinstance(block, list):
        return [str(x) for x in block]
    if isinstance(block, dict):
        return [str(k) for k in block]
    return []


def trigger_block(doc):
    """The `on:` mapping from a parsed workflow document, or None.

    Split out of `trigger_names` so the inputs reader below cannot drift from
    it on the YAML-1.1 detail: `on:` is the boolean True, so a reader that
    checks only the string key sees no triggers and no inputs at all.
    """
    for key in ("on", True):
        if isinstance(doc, dict) and key in doc:
            return doc[key]
    return None


# The two triggers that can carry an `inputs:` mapping. `workflow_call` is in
# the list deliberately: a reusable workflow's inputs are how another workflow
# reaches it, and 729 is a `Writes (live default)` workflow on `github-prod`
# that is a `workflow_call` target (#1084). Omitting it would leave the inputs
# of exactly the workflows whose guard prose matters most untracked.
INPUT_BEARING_TRIGGERS = ("workflow_dispatch", "workflow_call")


def input_names(doc) -> list[str]:
    """Sorted union of declared `workflow_dispatch` / `workflow_call` input names.

    Read from the PARSED document, never by text match -- #1084 is the standing
    reason this generator needs PyYAML at all: a regex over the raw `on:` block
    stops at the first blank line and under-reports silently.

    Every shape that is not a mapping yields [] rather than raising: `on: push`,
    `on: [workflow_dispatch]` and a bare `workflow_dispatch:` (which parses to
    None) all declare the trigger with no inputs, and a document that failed to
    parse must not have inputs invented for it.
    """
    block = trigger_block(doc)
    if not isinstance(block, dict):
        return []
    names: set[str] = set()
    for trigger in INPUT_BEARING_TRIGGERS:
        cfg = block.get(trigger)
        if not isinstance(cfg, dict):
            continue
        inputs = cfg.get("inputs")
        if isinstance(inputs, dict):
            names.update(str(k) for k in inputs)
    return sorted(names)


def input_drift(cat, old_js) -> list[str]:
    """Per-workflow input differences between a fresh build and the committed catalog.

    Returns one human-readable line per workflow whose declared inputs no
    longer match the catalog's, naming the added and removed names (#1805).

    This is strictly a better MESSAGE than the generic "catalog out of date",
    not an extra detection: any input change also makes the JSON dirty, so the
    dirty-file check already fails. What it adds is the diagnosis -- "702
    added force_sibling" rather than "docs/workflow-catalog.json differs" --
    because the action a reader has to take is to re-read that workflow's guard
    sentence, and the generic message does not prompt that.
    """
    try:
        old = json.loads(old_js) if old_js else None
    except json.JSONDecodeError:
        # A catalog that will not parse is the dirty-file check's business;
        # reporting every workflow as drifted here would bury that.
        return []
    if not isinstance(old, dict):
        return []
    old_rows = {}
    for row in old.get("workflows", []):
        if isinstance(row, dict) and "file" in row:
            old_rows[row["file"]] = row
    if not old_rows:
        return []
    # One line, not 138. Before the first regeneration after #1805 no row has
    # an `inputs` key, and reporting each one as "added everything" would be
    # technically true and completely unreadable.
    if not any("inputs" in row for row in old_rows.values()):
        return [
            f"{OUT_JSON} predates input tracking (#1805): no row carries an `inputs` "
            f"key. Regenerate once; the per-workflow comparison takes over after that."
        ]
    findings = []
    for w in cat["workflows"]:
        prev = old_rows.get(w["file"])
        if prev is None:
            # A workflow with no committed row at all is a new (or renamed)
            # file. The dirty-file check reports it; calling every input of it
            # "added" would be noise on top of that.
            continue
        was = sorted(str(x) for x in (prev.get("inputs") or []))
        now = list(w["inputs"])
        if was == now:
            continue
        added = [n for n in now if n not in was]
        removed = [n for n in was if n not in now]
        parts = []
        if added:
            parts.append("added " + ", ".join(added))
        if removed:
            parts.append("removed " + ", ".join(removed))
        findings.append(f"{w['file']} (workflow {w['number']}): {'; '.join(parts)}")
    return findings


def parse_safety_table():
    """number -> {level, approvalEnv, guard} from the safety doc table."""
    rows = {}
    try:
        lines = open(SAFETY_DOC, encoding="utf-8").read().split("\n")
    except FileNotFoundError:
        return rows
    for ln in lines:
        m = re.match(
            r"^\|\s*(\d{3})(?:\s*[–-]\s*(\d{3}))?\s*\|([^|]+)\|([^|]+)\|([^|]+)\|([^|]*)\|?\s*$",
            ln,
        )
        if not m:
            continue
        lo, hi = int(m.group(1)), int(m.group(2) or m.group(1))
        level = m.group(4).strip()
        env = m.group(5).strip()
        guard = m.group(6).strip()
        for n in range(lo, hi + 1):
            rows[n] = {"level": level, "approvalEnv": env, "guard": guard}
    return rows


def parse_workflow(path):
    txt = open(path, encoding="utf-8-sig").read()
    m = re.search(r"^name:\s*['\"]?(\d{3})\.\s*(.*?)['\"]?\s*$", txt, re.M)
    if not m:
        return None
    # Fail closed. A workflow that will not parse is a broken workflow, and
    # emitting a catalog row for it from the regexes below would publish a
    # confident half-description of a file GitHub cannot run.
    doc = yaml.safe_load(txt)
    number = int(m.group(1))
    display = m.group(2)
    # tag like [CF+M365] at the end of the display name
    tm = re.search(r"\[([A-Za-z0-9+\-]+)\]\s*$", display)
    apis = tm.group(1).split("+") if tm else []
    title = re.sub(r"\s*\[[A-Za-z0-9+\-]+\]\s*$", "", display).strip()
    # triggers = top-level keys of the on: block, read from the PARSED document.
    #
    # This used to be a regex over the raw text and it under-reported, silently
    # and in the reassuring direction: `^on:\s*\n((?:[ \t]+.*\n?)+)` stops at
    # the first BLANK LINE, so everything below one was invisible. 701 published
    # `issues` while also carrying `repository_dispatch` + `workflow_dispatch`,
    # and 729 published `workflow_dispatch` while also being a `workflow_call`
    # target -- on a catalog whose whole job is to tell an agent how a workflow
    # is invoked, and which is served publicly at ffcadmin.org/automation/.
    # Found while adding a commented `merge_group:` to 728 (#1084).
    triggers = trigger_names(doc)
    # environments used — both the scalar form (environment: name) and the
    # mapping form (environment:\n  name: <name>, used e.g. by the Pages deploy)
    envs = set(re.findall(r"^\s+environment:\s*([A-Za-z0-9_\-]+)\s*$", txt, re.M))
    envs.update(re.findall(r"^\s+environment:\s*\n\s+name:\s*([A-Za-z0-9_\-]+)\s*$", txt, re.M))
    envs = sorted(envs)
    # description: first contiguous comment block after the name/run-name lines
    desc = ""
    dm = re.search(r"\n\n((?:#[^\n]*\n)+)", txt)
    if dm:
        desc = " ".join(l.lstrip("# ").strip() for l in dm.group(1).strip().split("\n"))
    return {
        "number": number,
        "title": title,
        "apis": apis,
        "file": path.replace("\\", "/").split("/")[-1],
        "triggers": sorted(set(triggers)),
        # Declared dispatch/call input NAMES. Not for the public page's benefit
        # -- this is the field that makes an input change collide with the
        # `guard` prose a few lines away in the same file (#1805).
        "inputs": input_names(doc),
        "environments": envs,
        "description": desc,
    }


def build():
    safety = parse_safety_table()
    items = []
    for f in sorted(glob.glob(WF_GLOB)):
        w = parse_workflow(f)
        if not w:
            continue
        s = safety.get(w["number"], {})
        w["safetyLevel"] = s.get("level", "")
        w["approvalEnv"] = s.get("approvalEnv", "")
        w["guard"] = s.get("guard", "")
        cat, code = CATEGORIES.get(str(w["number"])[0], ("Unknown", "?"))
        w["category"] = cat
        w["categoryCode"] = code
        items.append(w)
    items.sort(key=lambda x: x["number"])
    return {
        "_generated": "scripts/generate-workflow-catalog.py — do not hand-edit",
        "scheme": {
            "convention": "3-digit category-first: first digit = the API/system the workflow targets",
            "categories": {k: v[0] for k, v in CATEGORIES.items()},
            "tagRule": "the [TAG] lists ALL APIs the workflow CALLS (not services configured-for, not plumbing like KV auth or issue comments)",
        },
        "workflows": items,
    }


def render_markdown(cat):
    out = ["<!-- catalog:begin -->", ""]
    out.append("## Complete workflow catalog (auto-generated)")
    out.append("")
    out.append("> Regenerate with `python3 scripts/generate-workflow-catalog.py` — do not hand-edit")
    out.append("> this section. Machine-readable version: `docs/workflow-catalog.json`.")
    out.append("")
    cur = None
    for w in cat["workflows"]:
        c = w["category"]
        if c != cur:
            out.append(f"### {str(w['number'])[0]}xx — {c}")
            out.append("")
            out.append("| # | Workflow | File | Triggers | Safety | Approval env |")
            out.append("| --- | --- | --- | --- | --- | --- |")
            cur = c
        trig = ", ".join(w["triggers"]) or "—"
        level = w["safetyLevel"] or "(repo plumbing)"
        env = w["approvalEnv"] or "—"
        tag = f" [{'+'.join(w['apis'])}]" if w["apis"] else ""
        out.append(
            f"| {w['number']} | {w['title']}{tag} | `{w['file']}` | {trig} | {level} | {env} |"
        )
    out.append("")
    out.append("<!-- catalog:end -->")
    return "\n".join(out)


def validate_decision_guide(cat):
    """Every workflow number referenced by config/workflow-decision-guide.json must exist."""
    path = "config/workflow-decision-guide.json"
    try:
        guide = json.load(open(path, encoding="utf-8"))
    except FileNotFoundError:
        return []
    known = {w["number"] for w in cat["workflows"]}
    errors = []
    for intent in guide.get("intents", []):
        refs = list(intent.get("workflows", []))
        if intent.get("safeFirst"):
            refs.append(intent["safeFirst"])
        for n in refs:
            if n not in known:
                errors.append(f"{path}: intent '{intent['intent']}' references unknown workflow {n}")
    return errors


def main():
    check = "--check" in sys.argv
    cat = build()

    guide_errors = validate_decision_guide(cat)
    if guide_errors:
        print("Decision-guide validation FAILED:")
        for e in guide_errors:
            print("  -", e)
        return 1
    js = json.dumps(cat, indent=2) + "\n"
    md = render_markdown(cat)

    readme = open(README, encoding="utf-8").read()
    if "<!-- catalog:begin -->" in readme:
        new_readme = re.sub(
            r"<!-- catalog:begin -->.*?<!-- catalog:end -->", md, readme, flags=re.S
        )
    else:
        new_readme = readme.rstrip() + "\n\n" + md + "\n"

    try:
        old_js = open(OUT_JSON, encoding="utf-8").read()
    except FileNotFoundError:
        old_js = ""

    if check:
        # Reported BEFORE the dirty-file list, and named per workflow. An input
        # change always makes the JSON dirty too, so this never fires alone --
        # it is the specific diagnosis in front of the generic one, because
        # "702 added force_sibling" tells the author to re-read 702's guard
        # sentence and "docs/workflow-catalog.json differs" does not (#1805).
        drift = input_drift(cat, old_js)
        if drift:
            print(
                "Workflow inputs changed (#1805). Re-read each of these workflows' `guard` "
                "cell in docs/workflow-safety-and-approvals.md -- if a refusal now gates on a "
                "different input, that sentence is stale, and regenerating alone will not fix it:"
            )
            for d in drift:
                print("  -", d)
        dirty = []
        if old_js != js:
            dirty.append(OUT_JSON)
        if new_readme != readme:
            dirty.append(README)
        if dirty:
            print("Catalog out of date; regenerate with scripts/generate-workflow-catalog.py:")
            for d in dirty:
                print("  -", d)
            return 1
        if drift:
            # Unreachable while any input change dirties the JSON, kept so the
            # exit code can never disagree with a finding that was printed.
            return 1
        print(f"Catalog up to date ({len(cat['workflows'])} workflows).")
        return 0

    open(OUT_JSON, "w", encoding="utf-8", newline="\n").write(js)
    open(README, "w", encoding="utf-8", newline="\n").write(new_readme)
    print(f"Wrote {OUT_JSON} + README catalog section ({len(cat['workflows'])} workflows).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
