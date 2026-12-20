#!/usr/bin/env python3
"""Deterministic selection of SOFIE Level-2 v1.3 daily files from S3 listings.

Usage: discover.py --pages list_*.xml --count K --min-size BYTES --out sources.tsv

Population: every key matching .../SOFIE_Level2_YYYYDDD_01.3.nc under
spdf/cdaweb/data/aim/sofie/data/Level2/data_files/ (both the Level2/<year>/
folders and the separate 2023/ folder). A day present under both prefixes
must have identical size and ETag; the Level2/<year>/ key is preferred.
Eligible days have size >= --min-size (excludes near-empty days with fewer
than ~4 occultation events). Selected: eligible days sorted by YYYYDDD,
indexes floor((2k+1) N / (2K)), k = 0..K-1.
"""
from __future__ import annotations

import argparse
import re
import sys
import xml.etree.ElementTree as ET

NS = "{http://s3.amazonaws.com/doc/2006-03-01/}"
KEY_RE = re.compile(r"^spdf/cdaweb/data/aim/sofie/data/Level2/data_files/(?:Level2/(\d{4})|(\d{4}))/SOFIE_Level2_(\d{7})_01\.3\.nc$")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", nargs="+", required=True)
    ap.add_argument("--count", type=int, required=True)
    ap.add_argument("--min-size", type=int, required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    days: dict = {}
    seen = set()
    for page in a.pages:
        root = ET.parse(page).getroot()
        for c in root.iter(NS + "Contents"):
            key = c.findtext(NS + "Key")
            if key in seen:
                continue
            seen.add(key)
            m = KEY_RE.match(key)
            if not m:
                continue
            year = m.group(1) or m.group(2)
            day = m.group(3)
            if day[:4] != year:
                raise SystemExit(f"year folder mismatch: {key}")
            size = int(c.findtext(NS + "Size"))
            etag = c.findtext(NS + "ETag").strip('"')
            lm = c.findtext(NS + "LastModified")
            preferred = m.group(1) is not None
            days.setdefault(day, []).append((preferred, key, size, etag, lm))
    rows = []
    for day in sorted(days):
        cands = days[day]
        if len({(s, e) for _, _, s, e, _ in cands}) != 1:
            raise SystemExit(f"{day}: duplicate keys differ in size/ETag: {cands}")
        cands.sort(key=lambda t: (not t[0], t[1]))
        _, key, size, etag, lm = cands[0]
        if "-" in etag or not re.fullmatch(r"[0-9a-f]{32}", etag):
            raise SystemExit(f"{day}: unexpected (multipart?) ETag {etag}")
        rows.append((day, key, size, etag, lm))
    eligible = [r for r in rows if r[2] >= a.min_size]
    n, k = len(eligible), a.count
    if k > n:
        raise SystemExit(f"only {n} eligible days")
    sel = [eligible[(2 * i + 1) * n // (2 * k)] for i in range(k)]
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write("day\tkey\tsize_bytes\ts3_etag\tlast_modified\n")
        for r in sel:
            fh.write("\t".join(map(str, r)) + "\n")
    print(f"population {len(rows)} days, eligible {n} (size >= {a.min_size}), selected {k}, "
          f"bytes {sum(r[2] for r in sel)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
