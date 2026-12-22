#!/usr/bin/env python3
"""Deterministic, content-blind tile selection from saved S3 ListObjectsV2 pages.

Population: every laz/geoid18/9413/vi_block_{A,B}/*.copc.laz key of NOAA
Digital Coast project 9413 (2019 NOAA NGS Topobathy Lidar: U.S. Virgin
Islands). Eligible tiles are 4,000,000..20,000,000 bytes (a size-only band:
drops tiny edge slivers and the large dense-land tiles so the download stays
bounded; no point content is inspected). Eligible keys of both blocks are
sorted together by full key (block, flight date, easting, northing) and
COUNT keys are taken at evenly spaced positions (2*i*n + n) // (2*COUNT).
Output columns: block, tile, size_bytes, etag, last_modified, url
Usage: select_tiles.py PAGES_DIR OUT_TSV
"""
import argparse
import glob
import os
import re

BASE = "https://noaa-nos-coastal-lidar-pds.s3.amazonaws.com/"
PREFIX = "laz/geoid18/9413/"
MIN_BYTES, MAX_BYTES = 4_000_000, 20_000_000
COUNT = 60


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pages")
    ap.add_argument("out")
    a = ap.parse_args()
    rows = {}
    keys_seen = 0
    for page in sorted(glob.glob(os.path.join(a.pages, "*.xml"))):
        text = open(page, encoding="utf-8").read()
        for c in re.findall(r"<Contents>(.*?)</Contents>", text, re.S):
            keys_seen += 1
            key = re.search(r"<Key>(.*?)</Key>", c).group(1)
            m = re.fullmatch(re.escape(PREFIX) + r"(vi_block_[AB])/([^/]+\.copc\.laz)", key)
            if not m:
                continue
            size = int(re.search(r"<Size>(\d+)</Size>", c).group(1))
            etag = re.search(r"<ETag>(.*?)</ETag>", c).group(1).replace("&quot;", "").strip('"')
            lm = re.search(r"<LastModified>(.*?)</LastModified>", c).group(1)
            rows[key] = (m.group(1), f"{m.group(1)}/{m.group(2)}", size, etag, lm)
    print(f"listed keys={keys_seen} copc tiles={len(rows)} bytes={sum(r[2] for r in rows.values())}")
    elig = sorted((r for r in rows.values() if MIN_BYTES <= r[2] <= MAX_BYTES), key=lambda r: r[1])
    n = len(elig)
    if n < COUNT:
        raise SystemExit(f"only {n} eligible tiles")
    picks = [elig[(2 * i * n + n) // (2 * COUNT)] for i in range(COUNT)]
    print(f"eligible={n} picked={len(picks)}")
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write("block\ttile\tsize_bytes\tetag\tlast_modified\turl\n")
        for blk, tile, size, etag, lm in picks:
            fh.write(f"{blk}\t{tile}\t{size}\t{etag}\t{lm}\t{BASE}{PREFIX}{tile}\n")
    print(f"selected tiles={len(picks)} bytes={sum(r[2] for r in picks)}")


if __name__ == "__main__":
    main()
