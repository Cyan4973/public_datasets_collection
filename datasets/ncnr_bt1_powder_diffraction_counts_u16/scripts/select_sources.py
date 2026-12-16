#!/usr/bin/env python3
"""Pin a deterministic subset of BT-1 .bt1 files from the crawled listing.

Input: files.tsv written by scripts/crawl_listings.py (every .bt1 file under
https://www.ncnr.nist.gov/pub/ncnrdata/bt1/, with listed size and sha256).
Output: sources.tsv (one pinned file per row: path relative to BASE, listed
size, listed sha256; the URL is BASE + path).

Selection rule (fixed, documented in README/manifest):
  * top-level directory is a numeric cycle (YYYYMM); the stray non-cycle
    directory 'qing/' is skipped;
  * listed contentSize between MIN_BYTES and MAX_BYTES (smaller files are
    alignment/test scans that cannot reach a useful length);
  * a server-side sha256 is listed (files without one are skipped);
  * contentUrl equals BASE + path;
  * sort by path (byte order) and take every STRIDE-th file starting at
    index OFFSET; skip a file whose sha256 was already taken.
"""
from __future__ import annotations

import collections
import csv
import re
import sys
from pathlib import Path

BASE = "https://www.ncnr.nist.gov/pub/ncnrdata/bt1/"
MIN_BYTES = 10_000
MAX_BYTES = 200_000
STRIDE = 2
OFFSET = 1
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
PATH_RE = re.compile(r"^[0-9]{6}/[A-Za-z0-9_./ -]+\.bt1$", re.IGNORECASE)


def main() -> None:
    src = Path(sys.argv[1])
    out = Path(sys.argv[2])
    with src.open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    eligible = []
    for r in rows:
        path = r["path"]
        if not path.split("/")[0].isdigit():
            continue
        size = int(r["size_bytes"])
        if not (MIN_BYTES <= size <= MAX_BYTES):
            continue
        if not SHA_RE.match(r["sha256"]):
            continue
        if not PATH_RE.match(path) or "\t" in path:
            raise SystemExit(f"unexpected path {path!r}")
        if r["url"] != BASE + path:
            raise SystemExit(f"unexpected contentUrl {r['url']!r}")
        eligible.append(r)
    eligible.sort(key=lambda r: r["path"].encode("utf-8"))
    picked = []
    seen = set()
    for r in eligible[OFFSET::STRIDE]:
        if r["sha256"] in seen:
            continue
        seen.add(r["sha256"])
        picked.append(r)
    per_cycle = collections.Counter(r["path"].split("/")[0] for r in picked)
    with out.open("w", encoding="utf-8") as handle:
        handle.write("path\tsize_bytes\tsha256\n")
        for r in picked:
            handle.write("\t".join([r["path"], r["size_bytes"], r["sha256"]]) + "\n")
    print(
        f"listed={len(rows)} eligible={len(eligible)} selected={len(picked)} "
        f"cycles={len(per_cycle)} bytes={sum(int(r['size_bytes']) for r in picked)}"
    )


if __name__ == "__main__":
    main()
