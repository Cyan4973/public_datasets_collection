#!/usr/bin/env python3
"""Resolve and pin the monthly GMGSI legacy longwave-IR selection.

Documents how selection.tsv was produced (run once at authoring time; not part
of download/build/verify).  Network I/O goes through curl (the environment's
proxy lives in ~/.curlrc); Python only parses the S3 ListObjectsV2 XML.

Selection rule (deterministic, calendar based):
  * months i = 0..46, 2021-07 .. 2025-05 (the legacy GLOBCOMPLIR_nc.YYYYMMDDHH
    product exists in the bucket from 2021-07-12 00z to 2025-06-03 20z; from
    2025-06-04 only GLOBCOMPLIR_v3r0_blend_*.nc exists, which is a different
    product with fractional blend values and is never used);
  * target slot: day 15 of month i, UTC hour (7 * i) mod 24, so the hour walks
    through all 24 hours of the diurnal cycle (7 is coprime with 24);
  * candidates: the target slot, then +1 h, +2 h, ... (crossing midnight into
    the following days) up to 48 steps;
  * accept the first candidate whose exact legacy key
    GMGSI_LW/YYYY/MM/DD/HH/GLOBCOMPLIR_nc.YYYYMMDDHH exists, whose ETag is a
    single-part MD5 (32 hex digits) and whose size is at least 95 % of the
    median size of that day's legacy files.  The size test skips outage hours,
    where a missing satellite leaves a large zero-filled area that deflates
    much better (e.g. 2021071518: 6,468,315 B vs a day median ~7.32 MB).

Usage: discover.py <recipe_dir>   (writes <recipe_dir>/selection.tsv)
"""
from __future__ import annotations

import datetime as dt
import re
import statistics
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

BUCKET = "https://noaa-gmgsi-pds.s3.amazonaws.com"
NS = "{http://s3.amazonaws.com/doc/2006-03-01/}"
FIRST_MONTH = (2021, 7)
N_MONTHS = 47
TARGET_DAY = 15
HOUR_STEP = 7
MAX_STEPS = 48
MIN_SIZE_FRACTION = 0.95


def list_day(day: dt.date) -> dict[int, dict]:
    prefix = f"GMGSI_LW/{day:%Y/%m/%d}/"
    url = f"{BUCKET}/?list-type=2&prefix={prefix}"
    xml = subprocess.run(["curl", "-fsS", "--max-time", "60", "--retry", "3", url],
                         check=True, capture_output=True).stdout
    root = ET.fromstring(xml)
    if root.findtext(f"{NS}IsTruncated") != "false":
        raise SystemExit(f"listing truncated for {prefix}")
    out: dict[int, dict] = {}
    for item in root.iter(f"{NS}Contents"):
        key = item.findtext(f"{NS}Key")
        m = re.fullmatch(rf"GMGSI_LW/{day:%Y/%m/%d}/(\d\d)/GLOBCOMPLIR_nc\.{day:%Y%m%d}(\d\d)", key)
        if not m or m.group(1) != m.group(2):
            continue
        out[int(m.group(1))] = {
            "key": key,
            "size": int(item.findtext(f"{NS}Size")),
            "etag": item.findtext(f"{NS}ETag").strip('"'),
            "last_modified": item.findtext(f"{NS}LastModified"),
        }
    return out


def main() -> None:
    recipe = Path(sys.argv[1])
    cache: dict[dt.date, dict[int, dict]] = {}
    rows = []
    for i in range(N_MONTHS):
        year = FIRST_MONTH[0] + (FIRST_MONTH[1] - 1 + i) // 12
        month = (FIRST_MONTH[1] - 1 + i) % 12 + 1
        target_hour = (HOUR_STEP * i) % 24
        start = dt.datetime(year, month, TARGET_DAY, target_hour)
        chosen = None
        for step in range(MAX_STEPS):
            t = start + dt.timedelta(hours=step)
            day = t.date()
            if day not in cache:
                cache[day] = list_day(day)
            listing = cache[day]
            item = listing.get(t.hour)
            if item is None:
                continue
            median = statistics.median(v["size"] for v in listing.values())
            if not re.fullmatch(r"[0-9a-f]{32}", item["etag"]):
                continue
            if item["size"] < MIN_SIZE_FRACTION * median:
                print(f"skip {item['key']} size={item['size']} day_median={median}", file=sys.stderr)
                continue
            chosen = (t, step, item, median)
            break
        if chosen is None:
            raise SystemExit(f"no acceptable legacy file for month {year}-{month:02d}")
        t, step, item, median = chosen
        rows.append([f"{year}-{month:02d}", f"{target_hour:02d}", f"{t:%Y%m%d%H}", str(step), item["key"],
                     str(item["size"]), item["etag"], item["last_modified"], str(int(median))])
        print(f"{year}-{month:02d} target={target_hour:02d} chosen={t:%Y%m%d%H} step={step} size={item['size']}",
              file=sys.stderr)
    header = ["month", "target_hour", "stamp", "fallback_steps", "key", "size", "etag_md5",
              "last_modified", "day_median_size"]
    text = "\t".join(header) + "\n" + "".join("\t".join(r) + "\n" for r in rows)
    (recipe / "selection.tsv").write_text(text)
    print(f"wrote {len(rows)} rows, total_bytes={sum(int(r[5]) for r in rows)}", file=sys.stderr)


if __name__ == "__main__":
    main()
