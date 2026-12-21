#!/usr/bin/env python3
"""Select the pinned volumes from per-day S3 ListObjectsV2 XML pages of
fmi-opendata-radar-volume-hdf5 (prefix YYYY/MM/DD/fikor/).

Rule (deterministic, documented in README.md):
1. keep keys YYYYMMDDHH15_fikor_PVOL.h5 (the :15 slot of the 15-minute
   13-sweep task) dated 2023-04-01 .. 2024-08-31;
2. keep files of at least MIN_SIZE bytes: file size tracks echo coverage, and
   in the calibration probes >= 30.5 MB volumes had <= ~65% PHIDP undetect
   gates while ~26-27 MB volumes reached 76-79%;
3. per day keep only the largest such file (one volume per day);
4. round-robin over the 17 calendar months, each round taking from every month
   its largest remaining day that is at least MIN_GAP_DAYS from every day
   already chosen, until TARGET volumes are chosen.
Prints volumes.tsv rows (key, size, ETag) in chronological order.
"""
from __future__ import annotations

import datetime as dt
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

NS = {"s": "http://s3.amazonaws.com/doc/2006-03-01/"}
FIRST, LAST = "20230401", "20240831"
MIN_SIZE = 30_500_000
MIN_GAP_DAYS = 3
TARGET = 32


def main() -> None:
    rows = []
    for xml in sorted(Path(sys.argv[1]).glob("*.xml")):
        root = ET.parse(xml).getroot()
        if root.findtext("s:IsTruncated", namespaces=NS) != "false":
            raise SystemExit(f"{xml}: truncated listing")
        for c in root.findall("s:Contents", NS):
            key = c.findtext("s:Key", namespaces=NS)
            name = key.rsplit("/", 1)[1]
            if not name.endswith("_fikor_PVOL.h5") or name[10:12] != "15":
                continue
            if not FIRST <= name[:8] <= LAST:
                continue
            size = int(c.findtext("s:Size", namespaces=NS))
            if size >= MIN_SIZE:
                rows.append((key, size, c.findtext("s:ETag", namespaces=NS).strip('"')))
    best: dict[str, tuple] = {}
    for r in rows:
        day = r[0].rsplit("/", 1)[1][:8]
        if day not in best or r[1] > best[day][1]:
            best[day] = r
    months: dict[str, list] = defaultdict(list)
    for day, r in best.items():
        months[day[:6]].append((day, r))
    for m in months:
        months[m].sort(key=lambda x: (-x[1][1], x[0]))
    chosen: dict[str, tuple] = {}

    def date(d: str) -> dt.date:
        return dt.date(int(d[:4]), int(d[4:6]), int(d[6:]))

    progress = True
    while len(chosen) < TARGET and progress:
        progress = False
        for m in sorted(months):
            if len(chosen) >= TARGET:
                break
            for i, (day, r) in enumerate(months[m]):
                if all(abs((date(day) - date(c)).days) >= MIN_GAP_DAYS for c in chosen):
                    chosen[day] = r
                    months[m].pop(i)
                    progress = True
                    break
    if len(chosen) != TARGET:
        raise SystemExit(f"only {len(chosen)} volumes selectable")
    print(f"# {TARGET} fikor :15-slot PVOL volumes; key\tsize_bytes\ts3_etag_multipart_8MiB")
    for day in sorted(chosen):
        print("\t".join(map(str, chosen[day])))


if __name__ == "__main__":
    main()
