#!/usr/bin/env python3
"""Fetch named files from live websites into the repo (used by workflow 709).

Request file format, one entry per line (blank lines and # comments ignored):

    <https-url> [<relative destination path>]

Without a destination the file lands at <host>/<url path> (index.html for a
path ending in /). Files are written under --out. Only https URLs are fetched,
destinations may not escape --out, and each file is capped at --max-bytes.
Writes fetch-log.tsv (status, bytes, sha256, dest, url) beside the files.
Exits 0 even when some URLs fail; the log says which. Exits 2 on a bad request
file, so a typo never reads as "nothing to fetch".
"""
import argparse
import hashlib
import pathlib
import sys
import urllib.parse
import urllib.request

UA = 'ffc-fetch-live-assets (+https://github.com/FreeForCharity)'


def parse(text):
    entries = []
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        parts = line.split()
        if len(parts) > 2:
            raise ValueError('line %d: expected "<url> [dest]"' % n)
        url = parts[0]
        u = urllib.parse.urlsplit(url)
        if u.scheme != 'https' or not u.hostname:
            raise ValueError('line %d: only https URLs are allowed: %s' % (n, url))
        if len(parts) == 2:
            dest = parts[1]
        else:
            path = urllib.parse.unquote(u.path) or '/'
            if path.endswith('/'):
                path += 'index.html'
            dest = u.hostname + path
        p = pathlib.PurePosixPath(dest)
        if p.is_absolute() or '..' in p.parts or not p.parts:
            raise ValueError('line %d: destination must be a relative path inside the output: %s' % (n, dest))
        entries.append((url, str(p)))
    return entries


def fetch(url, max_bytes, timeout=60):
    req = urllib.request.Request(url, headers={'User-Agent': UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read(max_bytes + 1)
            if len(data) > max_bytes:
                return 'too-large', None
            return str(r.status), data
    except urllib.error.HTTPError as e:
        return str(e.code), None
    except Exception as e:  # network errors are reported, not raised
        return 'error:' + type(e).__name__, None


def main(argv=None, fetcher=fetch):
    ap = argparse.ArgumentParser()
    ap.add_argument('request')
    ap.add_argument('--out', required=True)
    ap.add_argument('--max-bytes', type=int, default=50 * 1024 * 1024)
    ap.add_argument('--max-entries', type=int, default=300)
    a = ap.parse_args(argv)
    try:
        entries = parse(pathlib.Path(a.request).read_text(encoding='utf-8'))
    except (OSError, ValueError) as e:
        print('::error::%s' % e)
        return 2
    if not entries or len(entries) > a.max_entries:
        print('::error::request has %d entries (allowed 1-%d)' % (len(entries), a.max_entries))
        return 2
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rows, ok = [], 0
    for url, dest in entries:
        status, data = fetcher(url, a.max_bytes)
        digest, size = '', 0
        if data is not None and status.startswith('2'):
            target = out / dest
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            digest, size, ok = hashlib.sha256(data).hexdigest(), len(data), ok + 1
        rows.append('\t'.join([status, str(size), digest, dest, url]))
        print(rows[-1])
    (out / 'fetch-log.tsv').write_text('status\tbytes\tsha256\tdest\turl\n' + '\n'.join(rows) + '\n', encoding='utf-8')
    print('fetched %d of %d' % (ok, len(entries)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
