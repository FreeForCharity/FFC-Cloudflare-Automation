#!/usr/bin/env python3
"""Read-only export of every Hostinger website the API token can see (workflow 602).

Calls exactly one endpoint, GET /api/hosting/v1/websites, page by page, and writes
one CSV row per website: domain, the hosting account (u-number) it lives in, the
order it belongs to, and a few platform fields. Built for the Hostinger shutdown
(issue #1848): the backups are filed by hosting account, so retiring a site needs
the domain -> account map that only hPanel or this API holds.

Why the read-only promise lives HERE and not in the credential: a Hostinger API
token has no scopes. It carries every permission of the hPanel user who created
it, including deploys that overwrite a site and deletes. So this script:
  * only ever sends GET, to one pinned host and one pinned path;
  * refuses redirects, so the Bearer token can never be replayed to another host;
  * never prints the token, the domains or the account names -- counts only. The
    CSV is the one place the list is written.

The API documents that the list includes websites from other clients' hosting
accounts that have shared access with the token's user, so a token made with the
FFC login is expected to see the Online Impacts sites shared with it. The run
summary reports how many distinct accounts it saw, which is the number to compare
against the backup folder count.

Usage:
  HOSTINGER_API_TOKEN=... python3 scripts/hostinger-websites-export.py --output FILE.csv
  python3 scripts/hostinger-websites-export.py --self-test
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

API_HOST = "https://developers.hostinger.com"
API_PATH = "/api/hosting/v1/websites"
PER_PAGE = 50
MAX_PAGES = 40  # 2,000 websites; FFC has about 50. A higher count means pagination is not ending.
MAX_RATE_LIMIT_RETRIES = 3
MAX_RETRY_AFTER_SECONDS = 60
TIMEOUT_SECONDS = 30

# Fixed column set. client_id and root_directory are deliberately NOT exported:
# neither is needed to match a domain to its backup, and the artifact lives on a
# public repository's run.
COLUMNS = [
    "domain",
    "username",
    "order_id",
    "website_type",
    "vhost_type",
    "is_enabled",
    "parent_domain",
    "created_at",
]


class ExportError(Exception):
    """A failure with a message that is safe to print (never holds the token)."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        raise ExportError(
            f"Hostinger answered HTTP {code} with a redirect. Refusing to follow it: the "
            "request carries the API token, and this script only talks to "
            f"{API_HOST}{API_PATH}."
        )


def extract_items(payload) -> list:
    """The list of website objects from one page of the response."""
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict) and isinstance(payload.get("data"), list):
        return payload["data"]
    raise ExportError(
        "Unexpected response shape from the websites endpoint: expected a list or an object "
        "with a 'data' list."
    )


def has_next_page(payload, page: int, item_count: int, per_page: int) -> bool:
    """Whether another page should be requested after `page`.

    Prefers the response's own pagination metadata. Without it, a full page means
    there may be more and a short page means this was the last.
    """
    meta = payload.get("meta") if isinstance(payload, dict) else None
    if isinstance(meta, dict):
        if isinstance(meta.get("pagination"), dict):
            meta = meta["pagination"]
        current = meta.get("current_page", page)
        last = meta.get("last_page") or meta.get("total_pages")
        if isinstance(last, int) and isinstance(current, int):
            return current < last
        total = meta.get("total")
        size = meta.get("per_page", per_page)
        if isinstance(total, int) and isinstance(size, int) and size > 0 and isinstance(current, int):
            return current * size < total
    if item_count == 0:
        return False
    return item_count >= per_page


def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True)
    return str(value)


def shape_row(item) -> dict:
    if not isinstance(item, dict):
        raise ExportError("A website entry in the response is not an object.")
    return {col: _cell(item.get(col)) for col in COLUMNS}


def dedupe_and_sort(rows: list) -> list:
    seen = {}
    for r in rows:
        seen[(r["username"], r["domain"])] = r
    return [seen[k] for k in sorted(seen)]


def summarize(rows: list) -> dict:
    accounts = {r["username"] for r in rows if r["username"]}
    return {
        "websites": len(rows),
        "accounts": len(accounts),
        "enabled": sum(1 for r in rows if r["is_enabled"] == "true"),
        "disabled": sum(1 for r in rows if r["is_enabled"] == "false"),
        "without_account": sum(1 for r in rows if not r["username"]),
    }


def _get_page(opener, token: str, page: int):
    query = urllib.parse.urlencode({"page": page, "per_page": PER_PAGE})
    url = f"{API_HOST}{API_PATH}?{query}"
    for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):
        req = urllib.request.Request(url, method="GET")
        req.add_unredirected_header("Authorization", f"Bearer {token}")
        req.add_header("Accept", "application/json")
        req.add_header("User-Agent", "ffc-automation-hostinger-export")
        try:
            with opener.open(req, timeout=TIMEOUT_SECONDS) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < MAX_RATE_LIMIT_RETRIES:
                try:
                    wait = int(e.headers.get("Retry-After", "10"))
                except ValueError:
                    wait = 10
                time.sleep(max(1, min(wait, MAX_RETRY_AFTER_SECONDS)))
                continue
            if e.code == 401:
                raise ExportError(
                    "Hostinger answered 401: the token was rejected. It is expired, revoked or "
                    "mistyped. Key Vault returned a value, so the remedy is a new token in hPanel "
                    "stored as a new version of read-all-ffc-hostinger-api-token, not a role change."
                ) from None
            if e.code == 403:
                raise ExportError(
                    "Hostinger answered 403: the token authenticated but its user may not list "
                    "websites. Check which hPanel login created the token."
                ) from None
            raise ExportError(f"Hostinger answered HTTP {e.code} on page {page}.") from None
        except urllib.error.URLError as e:
            raise ExportError(f"Could not reach {API_HOST}: {e.reason}") from None
        except json.JSONDecodeError:
            raise ExportError(f"Page {page} of the websites list was not valid JSON.") from None
    raise ExportError(f"Still rate limited after {MAX_RATE_LIMIT_RETRIES} retries on page {page}.")


def fetch_all(token: str, get_page=None) -> list:
    if get_page is None:
        opener = urllib.request.build_opener(_NoRedirect)
        get_page = lambda p: _get_page(opener, token, p)  # noqa: E731
    rows = []
    page = 1
    while True:
        payload = get_page(page)
        items = extract_items(payload)
        rows.extend(shape_row(i) for i in items)
        if not has_next_page(payload, page, len(items), PER_PAGE):
            break
        page += 1
        if page > MAX_PAGES:
            raise ExportError(
                f"Stopped after {MAX_PAGES} pages without reaching the end of the list. "
                "Pagination is not behaving as expected; nothing was written."
            )
    return dedupe_and_sort(rows)


def write_csv(rows: list, path: str) -> None:
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)


def self_test() -> int:
    def pages_from(seq):
        return lambda p: seq[p - 1]

    a = {"domain": "a.org", "username": "u1", "order_id": 7, "is_enabled": True, "client_id": 99,
         "root_directory": "/home/u1/domains/a.org/public_html"}
    b = {"domain": "b.org", "username": "u2", "order_id": 8, "is_enabled": False}
    c = {"domain": "c.org", "username": None, "website_type": "builder"}

    # metadata-driven paging
    rows = fetch_all("x", pages_from([
        {"data": [a], "meta": {"current_page": 1, "per_page": 1, "total": 3}},
        {"data": [b], "meta": {"current_page": 2, "per_page": 1, "total": 3}},
        {"data": [c], "meta": {"current_page": 3, "per_page": 1, "total": 3}},
    ]))
    assert [r["domain"] for r in rows] == ["c.org", "a.org", "b.org"], rows
    assert "client_id" not in rows[0] and "root_directory" not in rows[1], rows
    s = summarize(rows)
    assert s == {"websites": 3, "accounts": 2, "enabled": 1, "disabled": 1, "without_account": 1}, s

    # no metadata: a short page ends the list
    rows = fetch_all("x", pages_from([{"data": [a, b]}]))
    assert len(rows) == 2, rows

    # a bare list, and duplicates across pages collapse
    assert len(fetch_all("x", pages_from([[a, a]]))) == 1

    # last_page wins over item counting
    assert has_next_page({"meta": {"current_page": 1, "last_page": 2}}, 1, 0, 50) is True
    assert has_next_page({"meta": {"pagination": {"current_page": 2, "total_pages": 2}}}, 2, 50, 50) is False

    # a runaway paginator stops instead of looping forever
    full = {"data": [{"domain": f"d{i}.org", "username": "u"} for i in range(PER_PAGE)]}
    try:
        fetch_all("x", lambda p: full)
    except ExportError as e:
        assert "Stopped after" in str(e)
    else:
        raise AssertionError("runaway pagination did not stop")

    # an unexpected shape fails closed
    try:
        extract_items({"websites": []})
    except ExportError:
        pass
    else:
        raise AssertionError("unexpected shape was accepted")

    print("self-test passed")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--output", help="CSV file to write")
    ap.add_argument("--summary-json", help="optional file for the counts")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)

    if args.self_test:
        return self_test()
    if not args.output:
        ap.error("--output is required")

    token = os.environ.get("HOSTINGER_API_TOKEN", "")
    if not token.strip():
        print("::error::HOSTINGER_API_TOKEN is empty. Load it with .github/actions/hostinger-token-from-kv.")
        return 1

    try:
        rows = fetch_all(token)
    except ExportError as e:
        print(f"::error::{e}")
        return 1

    write_csv(rows, args.output)
    counts = summarize(rows)
    if args.summary_json:
        with open(args.summary_json, "w", encoding="utf-8") as fh:
            json.dump(counts, fh)
    print(
        f"Exported {counts['websites']} website(s) across {counts['accounts']} hosting account(s) "
        f"({counts['enabled']} enabled, {counts['disabled']} disabled, "
        f"{counts['without_account']} with no account name) to {args.output}."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
