#!/usr/bin/env python3
"""Page a GitHub REST list endpoint and REFUSE to return a truncated list (#1688).

`gh api --paginate` is the flag `AGENTS.md` and `CLAUDE.md` mandate for every
read whose result feeds a NEGATIVE conclusion -- "X is missing", "nothing is
pending", "zero failures". Its failure mode is the one that mandate exists to
prevent: on a mid-loop error it writes the pages it already has to **stdout**
and exits non-zero, so the caller holds a well-formed, in-range, plausible
fragment with nothing in the data to say it is one. Compose that with the repo's
L50 shape (`gh api ... --paginate --jq '...' | grep ...` discards the exit code)
and a fragment reads as the whole set.

This helper inverts that. It never returns a partial list: every page is either
part of a set whose END WAS WITNESSED, or an exception. The witness is a **short
final page** -- a page holding fewer items than `per_page`, which is the only
evidence the server offers that there is nothing after it. No short page, no
return value.

Three narrower reasons it exists rather than wrapping `--paginate`:

* **It does not read `Link` headers at all**, so whichever form GitHub serves
  them in cannot affect it. #1688 was filed because the egress proxy in the
  cloud-worker sandbox refuses the numeric-id form
  (`api.github.com/repositories/{id}/...`) that `rel="next"` used to carry, which
  truncated `--paginate` at page 1 there. Re-measured 2026-12-04 from that same
  session class: all ten repo-scoped endpoints probed now serve `rel="next"` in
  the `repos/{owner}/{repo}` path form and `--paginate` returns rc=0 over three
  pages, so that half of #1688 does not currently reproduce. The numeric-id form
  is still refused (HTTP 403) when requested directly, so the hazard is latent
  rather than gone -- and the truncation-reads-as-complete half never depended on
  it.
* **It forces `per_page`.** `--paginate` does not raise the page size on its own
  and the REST default is 30, which is its own documented near-miss in this repo.
* **It emits ONE valid JSON array.** `--paginate` runs a `--jq` expression once
  per page and concatenates the outputs, so an array-building or whole-set
  aggregate filter silently reports per-page answers (`[...][...]`, or "the last
  comment of every page").

Usage:

    python3 scripts/gh_paginate.py 'repos/OWNER/REPO/issues?state=open&labels=agentic-os'
    python3 scripts/gh_paginate.py '...' --count
    python3 scripts/gh_paginate.py '...' --field number

Exit codes: 0 = a complete set (its end was witnessed), 1 = refused. There is no
exit code for "here is part of it".
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import urllib.parse
from typing import Any, Callable, NamedTuple

# 100 is GitHub's maximum for every endpoint this is used against. It is forced
# rather than defaulted: a caller asking for 30 gets 100, because the only thing
# a smaller page buys is more requests against a shared budget.
PER_PAGE = 100

# A bounded loop, per the repo's frugal-polling rule. 20 pages x 100 = 2,000
# items; past that the query needs narrowing (server-side filters), not more
# requests. Hitting the cap RAISES -- see `paginate`.
MAX_PAGES = 20

# The proxy in the cloud-worker sandbox refuses this path form outright with
# HTTP 403, naming itself rather than the truncation it causes.
NUMERIC_ID_PREFIX = "repositories/"


class GhPaginationError(RuntimeError):
    """A set whose end could not be witnessed. Never carries partial items.

    Deliberately not a subclass of anything a caller is likely to catch
    incidentally: the whole point is that a truncated read must not be
    indistinguishable from a complete one, and an exception swallowed by a broad
    `except Exception: return []` is exactly that.
    """


class PageResult(NamedTuple):
    """A COMPLETE set, plus what proves it is complete."""

    items: list[Any]
    pages: int
    #: The endpoint's own `total_count`, when it reports one; `None` otherwise.
    total_count: int | None


def run_gh(args: list[str]) -> tuple[int, str, str]:
    """Run `gh` and return `(rc, stdout, stderr)`.

    `encoding="utf-8"` is explicit because FFC data routinely carries em dashes,
    arrows and emoji in issue titles, and this repo's default decoding has
    produced `UnicodeDecodeError` on exactly that content. Also required by
    `scripts/check-subprocess-encoding.py`.
    """
    proc = subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return proc.returncode, proc.stdout, proc.stderr


def endpoint_for_page(endpoint: str, page: int, per_page: int) -> str:
    """`endpoint` with `per_page` forced and `page` set to `page`.

    Any `per_page` or `page` the caller wrote is replaced rather than appended:
    GitHub reads the LAST occurrence of a repeated query parameter, so appending
    would work by luck and break the moment the order changed.
    """
    parts = urllib.parse.urlsplit(endpoint)
    pairs = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
        if k not in {"per_page", "page"}
    ]
    pairs.extend([("per_page", str(per_page)), ("page", str(page))])
    return urllib.parse.urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urllib.parse.urlencode(pairs), "")
    )


def _unwrap(payload: Any, key: str | None, page: int) -> tuple[list[Any], int | None]:
    """Return `(items, total_count)` for one page's parsed body.

    Several list endpoints (`actions/runs`, `actions/workflows`,
    `commits/{sha}/check-runs`) return an OBJECT wrapping the list, which is why
    `--paginate` on them emits `{...}{...}` rather than invalid-but-obvious
    output. The wrapper is unwrapped here, and its `total_count` is kept as a
    second, independent completeness witness.
    """
    if isinstance(payload, list):
        return payload, None
    if not isinstance(payload, dict):
        raise GhPaginationError(
            f"page {page} is neither a list nor an object (got "
            f"{type(payload).__name__}); this endpoint is not a list endpoint"
        )
    if key is not None:
        if key not in payload:
            raise GhPaginationError(
                f"page {page} has no '{key}' field (keys: {sorted(payload)})"
            )
        if not isinstance(payload[key], list):
            raise GhPaginationError(f"page {page}'s '{key}' field is not a list")
        return payload[key], payload.get("total_count")
    lists = sorted(k for k, v in payload.items() if isinstance(v, list))
    if len(lists) != 1:
        raise GhPaginationError(
            f"page {page} wraps {len(lists)} list fields ({lists or 'none'}); "
            "pass --key to name the one to page"
        )
    return payload[lists[0]], payload.get("total_count")


def paginate(
    endpoint: str,
    *,
    per_page: int = PER_PAGE,
    max_pages: int = MAX_PAGES,
    key: str | None = None,
    runner: Callable[[list[str]], tuple[int, str, str]] = run_gh,
) -> PageResult:
    """Every page of `endpoint`, or `GhPaginationError`. Never a prefix.

    Terminates ONLY on a page shorter than `per_page`. Reaching `max_pages` with
    every page full is a refusal, not a result: a full last page is the one shape
    that cannot distinguish "the set ends here" from "there is more".
    """
    if endpoint.lstrip("/").startswith(NUMERIC_ID_PREFIX):
        raise GhPaginationError(
            f"'{endpoint}' uses the numeric-id repository form, which the "
            "cloud-worker egress proxy refuses with HTTP 403. Use "
            "repos/{owner}/{repo}/... instead (#1688)"
        )

    items: list[Any] = []
    total_count: int | None = None
    for page in range(1, max_pages + 1):
        target = endpoint_for_page(endpoint, page, per_page)
        rc, out, err = runner(["gh", "api", target])
        if rc != 0:
            raise GhPaginationError(
                f"gh api failed on page {page} of '{endpoint}' (rc={rc}); "
                f"{len(items)} item(s) already read are DISCARDED rather than "
                f"returned as a set. stderr: {err.strip()[:400] or '<empty>'}"
            )
        try:
            payload = json.loads(out)
        except json.JSONDecodeError as exc:
            raise GhPaginationError(
                f"page {page} of '{endpoint}' is not valid JSON ({exc}); "
                "an unparseable page must not read as an empty one"
            ) from exc
        page_items, page_total = _unwrap(payload, key, page)
        if page_total is not None:
            total_count = page_total
        items.extend(page_items)
        if len(page_items) < per_page:
            # The end, witnessed. This is the ONLY way out with a value.
            if total_count is not None and total_count != len(items):
                raise GhPaginationError(
                    f"'{endpoint}' reports total_count={total_count} but a short "
                    f"final page ended the walk at {len(items)} item(s); the two "
                    "cannot both be right, so neither is reported"
                )
            return PageResult(items=items, pages=page, total_count=total_count)
    raise GhPaginationError(
        f"'{endpoint}' filled all {max_pages} page(s) of {per_page} without a "
        f"short final page, so its end was never witnessed; {len(items)} item(s) "
        "are DISCARDED. Narrow the query server-side or raise --max-pages "
        "deliberately"
    )


def _field(item: Any, path: str) -> Any:
    """`item` walked down a dotted `path`; missing keys read as empty."""
    cursor = item
    for part in path.split("."):
        if not isinstance(cursor, dict) or part not in cursor:
            return ""
        cursor = cursor[part]
    return cursor


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Page a GitHub REST list endpoint, refusing to return a truncated "
            "list (#1688). Emits ONE valid JSON array."
        )
    )
    parser.add_argument("endpoint", help="e.g. repos/OWNER/REPO/issues?state=open")
    parser.add_argument("--per-page", type=int, default=PER_PAGE)
    parser.add_argument("--max-pages", type=int, default=MAX_PAGES)
    parser.add_argument("--key", default=None, help="list field inside a wrapper object")
    parser.add_argument("--count", action="store_true", help="print the item count only")
    parser.add_argument("--field", default=None, help="print one dotted field per line")
    args = parser.parse_args(argv)

    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):  # pragma: no cover - non-reconfigurable stream
        pass

    try:
        result = paginate(
            args.endpoint,
            per_page=args.per_page,
            max_pages=args.max_pages,
            key=args.key,
        )
    except GhPaginationError as exc:
        print(f"gh_paginate: {exc}", file=sys.stderr)
        return 1

    if args.count:
        print(len(result.items))
    elif args.field:
        for item in result.items:
            print(_field(item, args.field))
    else:
        print(json.dumps(result.items))
    return 0


if __name__ == "__main__":
    sys.exit(main())
