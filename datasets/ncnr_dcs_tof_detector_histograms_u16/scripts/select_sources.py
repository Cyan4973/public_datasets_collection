#!/usr/bin/env python3
"""Pin the DCS candidate pool from the crawled listing (author-time).

Input: files.tsv written by scripts/crawl_listings.py (every *.dcs.gz run
file under https://www.ncnr.nist.gov/pub/ncnrdata/dcs/ with listed size and
sha256). Output: sources.tsv (path relative to BASE, listed size, listed
sha256, cycle, try_rank).

Pool rule (fixed, documented in README/manifest):
  * path matches <YYYYMM>/<run>.dcs.gz or <YYYYMM>/<exp>/data/<run>.dcs.gz;
  * a server-side sha256 is listed (the 2000-2005 cycles have none and are
    skipped; so are a few unhashed files of later cycles);
  * listed contentSize between MIN_BYTES and MAX_BYTES (smaller gz files are
    short, dark or near-empty runs: every run decompresses to the same
    ~7.66 MB, so gz size tracks how many counts a run holds);
  * contentUrl equals BASE + path;
  * per cycle, sort eligible files by path (byte order); with n eligible,
    take the files at positions floor((i + 0.5) * n / K) for i = 0..K-1
    (all of them if n <= K); duplicate sha256 values are dropped;
  * files whose served bytes do not match the listed sha256 (found by the
    first download run, see BAD_LISTING_HASH) are dropped from the picks like
    duplicates, without re-picking a replacement;
  * try_rank orders the picks within a cycle by bit-reversed position
    (0,4,2,6,1,5,3,7) so build.sh's first tries are spread across the cycle.
build.sh then keeps at most KEEP_PER_CYCLE runs per cycle (see dcs_recipe.py).
"""
from __future__ import annotations

import collections
import csv
import re
import sys
from pathlib import Path

BASE = "https://www.ncnr.nist.gov/pub/ncnrdata/dcs/"
MIN_BYTES = 350_000
MAX_BYTES = 2_000_000
K = 8
BITREV8 = [0, 4, 2, 6, 1, 5, 3, 7]
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
# Listed sha256 != sha256 of the served bytes (size matches, gzip valid):
# 201210/20121119_011.dcs.gz listed ae94b012...c900, served 96ebd900...2ffd
# (download run 2026-12-16, 5 passes). Pinned out rather than re-hashed.
BAD_LISTING_HASH = {"201210/20121119_011.dcs.gz"}
PATH_RE = re.compile(r"^([0-9]{6})/(?:[A-Za-z0-9_]+/data/)?[0-9]{8}_[0-9]{2,3}\.dcs\.gz$")


def main() -> None:
    src = Path(sys.argv[1])
    out = Path(sys.argv[2])
    with src.open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    by_cycle: dict[str, list[dict]] = collections.defaultdict(list)
    for r in rows:
        m = PATH_RE.match(r["path"])
        if not m:
            continue
        if not SHA_RE.match(r["sha256"]):
            continue
        if not (MIN_BYTES <= int(r["size_bytes"]) <= MAX_BYTES):
            continue
        if r["url"] != BASE + r["path"]:
            raise SystemExit(f"unexpected contentUrl {r['url']!r}")
        by_cycle[m.group(1)].append(r)
    picked = []
    seen = set()
    for cycle in sorted(by_cycle):
        el = sorted(by_cycle[cycle], key=lambda r: r["path"].encode("utf-8"))
        n = len(el)
        pos = list(range(n)) if n <= K else [int((i + 0.5) * n / K) for i in range(K)]
        chosen = [el[p] for p in pos]
        ranks = BITREV8 if len(chosen) == K else list(range(len(chosen)))
        order = sorted(range(len(chosen)), key=lambda j: ranks.index(j) if len(chosen) == K else j)
        rank = 0
        for j in order:
            r = chosen[j]
            if r["sha256"] in seen or r["path"] in BAD_LISTING_HASH:
                continue
            seen.add(r["sha256"])
            picked.append((r, cycle, rank))
            rank += 1
    picked.sort(key=lambda t: (t[1], t[2]))
    with out.open("w", encoding="utf-8") as handle:
        handle.write("path\tsize_bytes\tsha256\tcycle\ttry_rank\n")
        for r, cycle, rank in picked:
            handle.write("\t".join([r["path"], r["size_bytes"], r["sha256"], cycle, str(rank)]) + "\n")
    print(
        f"listed={len(rows)} eligible={sum(len(v) for v in by_cycle.values())} "
        f"cycles={len(by_cycle)} selected={len(picked)} "
        f"bytes={sum(int(r['size_bytes']) for r, _, _ in picked)}"
    )


if __name__ == "__main__":
    main()
