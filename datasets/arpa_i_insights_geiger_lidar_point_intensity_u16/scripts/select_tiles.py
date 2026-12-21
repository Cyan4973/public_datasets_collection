#!/usr/bin/env python3
"""Deterministic tile selection from saved S3 ListObjectsV2 pages (discover.sh).

Population: every lidar/v1/data/<sortie>/Dissemination/L3_laz/*.copc.laz key
of the arpa-i-insights bucket (82,429 tiles in 17 sorties on 2026-12-21).
Eligible tiles are 6,000,000..10,000,000 bytes (about 1.0-1.7 M points). This
skips the small edge tiles (some only 2-5 KB) and keeps the download bounded.
In each sortie, the eligible keys are sorted by name, which puts tile X first,
then Y, so the order runs along the corridor. PER_SORTIE keys are taken at
evenly spaced positions i*n/k + n/(2k).
Output columns: sortie, tile, size_bytes, etag, last_modified, url
Usage: select_tiles.py PAGES_DIR OUT_TSV [--exclude TILE ...]
"""
import argparse
import glob
import os
import re

BASE = "https://arpa-i-insights.s3.us-west-2.amazonaws.com/"
KEY_RE = re.compile(r"lidar/v1/data/([A-Za-z0-9]+)/Dissemination/L3_laz/([^/]+_PC3_X\d+_Y\d+\.copc\.laz)")
MIN_BYTES, MAX_BYTES = 6_000_000, 10_000_000
PER_SORTIE = 4


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pages")
    ap.add_argument("out")
    ap.add_argument("--exclude", nargs="*", default=[],
                    help="tiles (sortie/name) rejected by the decode probe")
    a = ap.parse_args()
    rows = {}
    for page in sorted(glob.glob(os.path.join(a.pages, "*.xml"))):
        text = open(page, encoding="utf-8").read()
        for c in re.findall(r"<Contents>(.*?)</Contents>", text, re.S):
            key = re.search(r"<Key>(.*?)</Key>", c).group(1)
            m = KEY_RE.fullmatch(key)
            if not m:
                continue
            size = int(re.search(r"<Size>(\d+)</Size>", c).group(1))
            etag = re.search(r"<ETag>(.*?)</ETag>", c).group(1).replace("&quot;", "").strip('"')
            lm = re.search(r"<LastModified>(.*?)</LastModified>", c).group(1)
            rows[key] = (m.group(1), f"{m.group(1)}/{m.group(2)}", size, etag, lm, key)
    print(f"population tiles={len(rows)} bytes={sum(r[2] for r in rows.values())}")
    out = []
    for sortie in sorted({r[0] for r in rows.values()}):
        elig = sorted((r for r in rows.values()
                       if r[0] == sortie and MIN_BYTES <= r[2] <= MAX_BYTES
                       and r[1] not in a.exclude), key=lambda r: r[1])
        n, k = len(elig), PER_SORTIE
        if n < k:
            raise SystemExit(f"{sortie}: only {n} eligible tiles")
        picks = [elig[(2 * i * n + n) // (2 * k)] for i in range(k)]
        print(f"{sortie}: tiles={sum(1 for r in rows.values() if r[0] == sortie)} "
              f"eligible={n} picked={len(picks)}")
        out.extend(picks)
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write("sortie\ttile\tsize_bytes\tetag\tlast_modified\turl\n")
        for s, tile, size, etag, lm, key in out:
            fh.write(f"{s}\t{tile}\t{size}\t{etag}\t{lm}\t{BASE}{key}\n")
    print(f"selected tiles={len(out)} bytes={sum(r[2] for r in out)}")


if __name__ == "__main__":
    main()
