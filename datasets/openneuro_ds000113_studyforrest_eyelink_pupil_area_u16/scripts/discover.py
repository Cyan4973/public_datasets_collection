#!/usr/bin/env python3
"""Regenerate runs.tsv from saved S3 ListObjectsV2 pages (documentation tool).

How runs.tsv was resolved (2026-12-20): anonymous ListObjectsV2 on
https://s3.amazonaws.com/openneuro.org?list-type=2&prefix=ds000113/sub-&max-keys=1000,
paginated with continuation-token (4,406 keys, 5 pages). 240 keys contain
'recording-eyegaze': 120 under sub-XX/ses-movie/func/ (in-scanner, kept) and
120 under sub-XX/beh/ (in-lab, excluded). Every kept ETag is a plain 32-hex MD5
(single-part upload), so download.sh verifies each file's MD5 against it.

Usage: python3 -I discover.py <dir with listing_*.xml> > runs.tsv
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from eyegaze_common import RUNS_COLUMNS, movie_runs_from_objects, parse_listing  # noqa: E402


def main() -> int:
    objects = []
    for page in sorted(Path(sys.argv[1]).glob("listing_*.xml")):
        objs, _ = parse_listing(page.read_text(encoding="utf-8"))
        objects.extend(objs)
    rows = movie_runs_from_objects(objects)
    print("\t".join(RUNS_COLUMNS))
    for row in rows:
        print("\t".join(row[c] for c in RUNS_COLUMNS))
    print(f"objects={len(objects)} movie_runs={len(rows)} bytes={sum(int(r['size']) for r in rows)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
