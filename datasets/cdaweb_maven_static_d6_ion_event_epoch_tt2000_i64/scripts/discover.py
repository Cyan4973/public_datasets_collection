#!/usr/bin/env python3
"""Authoring-time selection of the pinned MAVEN STATIC d6-events daily files.

Input: the S3 ListObjectsV2 pages (XML) of the HelioCloud prefix
spdf/cdaweb/data/maven/static/l2/d6-events/ fetched by discover.sh with
continuation tokens. Output: sources.tsv.

Rule (deterministic, documented in README.md):
  1. parse every key .../YYYY/MM/mvn_sta_l2_d6-events_YYYYMMDD_v02_rNN.cdf
     (any other version than v02 or any other key shape is an error); for each
     day keep only the highest rNN (on 2026-12-20 every day had exactly one);
  2. keep days 2015-01-01 .. 2025-12-31 (whole science-phase years; the
     2014 commissioning/transition months are excluded);
  3. drop days whose file is smaller than MIN_BYTES (1,000,000 bytes, roughly
     48,000 events at ~21 file bytes per event), so near-empty telemetry days
     do not dominate the median;
  4. sort the remaining days and keep every STRIDE-th one (index 0, 36, 72...).
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

KEY_RE = re.compile(
    r"^spdf/cdaweb/data/maven/static/l2/d6-events/(\d{4})/(\d\d)/"
    r"mvn_sta_l2_d6-events_(\d{4})(\d\d)(\d\d)_v(\d\d)_r(\d\d)\.cdf$")
FIRST_DAY = "20150101"
LAST_DAY = "20251231"
MIN_BYTES = 1_000_000
STRIDE = 36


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
        if m.group(1) != m.group(3) or m.group(2) != m.group(4):
            raise SystemExit(f"year/month folder mismatch {key}")
        if m.group(6) != "02":
            raise SystemExit(f"unexpected product version v{m.group(6)} in {key}")
        day = m.group(3) + m.group(4) + m.group(5)
        rev = int(m.group(7))
        if day not in latest or rev > latest[day][0]:
            latest[day] = (rev, key, size, etag, lm)
    window = sorted(d for d in latest if FIRST_DAY <= d <= LAST_DAY)
    eligible = [d for d in window if latest[d][2] >= MIN_BYTES]
    picked = eligible[::STRIDE]
    with open(a.out, "w") as fh:
        fh.write("day\trevision\tkey\tsize_bytes\ts3_etag\tlast_modified\n")
        for d in picked:
            rev, key, size, etag, lm = latest[d]
            if not re.fullmatch(r"[0-9a-f]{32}", etag):
                raise SystemExit(f"{key}: ETag {etag} is not a single-part MD5")
            fh.write(f"{d}\tr{rev:02d}\t{key}\t{size}\t{etag}\t{lm}\n")
    total = sum(latest[d][2] for d in picked)
    print(f"listed {len(rows)} keys, {len(latest)} distinct days; window {FIRST_DAY}..{LAST_DAY} has "
          f"{len(window)} days, {len(eligible)} with >= {MIN_BYTES} bytes; picked {len(picked)} "
          f"(every {STRIDE}th), {total} bytes", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
