#!/usr/bin/env python3
"""Authoring-time selection of the pinned MSL RAD obs-l2 daily files.

Input: the S3 ListObjectsV2 pages (XML) of the HelioCloud prefix
spdf/cdaweb/data/aaa_planetary/msl/rad/cdf/obs-l2/ fetched by discover.sh
with continuation tokens. Output: sources.tsv.

Rule (deterministic, documented in README.md):
  1. parse every key msl_rad_obs-l2_YYYYDDD_vNN.cdf; for each day keep only the
     highest vNN (the bucket also holds older re-processings of the same day);
  2. keep days 2015-274 .. 2025-365 (2015-273 is the day RAD's on-board
     histogram tables changed: before it, 8 of the 52 LET bins and half of the
     96 neutral-D bins are FILLVAL and the D energy grid is coarser; the
     partial year 2026 is excluded);
  3. sort the available days and keep every third one (index 0, 3, 6, ...).
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

KEY_RE = re.compile(r"^spdf/cdaweb/data/aaa_planetary/msl/rad/cdf/obs-l2/(\d{4})/msl_rad_obs-l2_(\d{4})(\d{3})_v(\d\d)\.cdf$")
FIRST_DAY = "2015274"
LAST_DAY = "2025365"
STRIDE = 3


def parse_pages(pages: list[Path]) -> list[tuple[str, int, str, str]]:
    rows = []
    for page in pages:
        text = page.read_text()
        if "<ListBucketResult" not in text:
            raise SystemExit(f"{page}: not an S3 ListBucketResult")
        for block in re.findall(r"<Contents>(.*?)</Contents>", text, re.S):
            key = re.search(r"<Key>(.*?)</Key>", block).group(1)
            size = int(re.search(r"<Size>(\d+)</Size>", block).group(1))
            etag = re.search(r"<ETag>(.*?)</ETag>", block).group(1).replace("&quot;", "").strip('"')
            lm = re.search(r"<LastModified>(.*?)</LastModified>", block).group(1)
            rows.append((key, size, etag, lm))
    if len({r[0] for r in rows}) != len(rows):
        raise SystemExit("duplicate keys across listing pages")
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", nargs="+", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    rows = parse_pages([Path(p) for p in a.pages])
    latest: dict[str, tuple] = {}
    for key, size, etag, lm in rows:
        m = KEY_RE.match(key)
        if not m:
            raise SystemExit(f"unexpected key {key}")
        if m.group(1) != m.group(2):
            raise SystemExit(f"year folder mismatch {key}")
        day = m.group(2) + m.group(3)
        ver = int(m.group(4))
        if day not in latest or ver > latest[day][0]:
            latest[day] = (ver, key, size, etag, lm)
    days = sorted(d for d in latest if FIRST_DAY <= d <= LAST_DAY)
    picked = days[::STRIDE]
    with open(a.out, "w") as fh:
        fh.write("day\tversion\tkey\tsize_bytes\ts3_etag\tlast_modified\n")
        for d in picked:
            ver, key, size, etag, lm = latest[d]
            if not re.fullmatch(r"[0-9a-f]{32}", etag):
                raise SystemExit(f"{key}: ETag {etag} is not a single-part MD5")
            fh.write(f"{d}\tv{ver:02d}\t{key}\t{size}\t{etag}\t{lm}\n")
    total = sum(latest[d][2] for d in picked)
    print(f"listed {len(rows)} keys, {len(latest)} distinct days; window {FIRST_DAY}..{LAST_DAY} has "
          f"{len(days)} days; picked {len(picked)} (every {STRIDE}rd), {total} bytes", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
