#!/usr/bin/env python3
"""Documented, deterministic selection of the pinned hourly EK80 files.

Input: saved S3 ListObjectsV2 XML pages for the SD1045 and SD1046 EK80
folders (prefix data/raw/Reuben_Lasker/<drone>-2019-06/). Output: the FILES
table pasted into ek80_raw.py (drone, object name, size, ETag).

Rule (one file per drone and survey day, hour of day rotating through the
diel cycle):
  * keep only keys under <drone>-2019-06/EK80/ ending in .raw with size >=
    200,000,000 bytes (complete ~240 MB hourly files; this drops the few
    restart stubs);
  * group by the D<yyyymmdd> date in the file name and sort the days;
  * for day number i (0-based) of drone number d (SD1045 = 0, SD1046 = 1),
    the target start time is ((7 * i + 11 * d) mod 24):00:00;
  * pick the file whose T<hhmmss> start time is closest to the target on a
    24 h circle; ties go to the lexicographically smaller name.

SD1047 is excluded: every sampled SD1047 file records the 38 kHz channel with
3451 range samples instead of 5750 (a different range setting), see README.

Usage: discover.py SD1045=page1.xml[,page2.xml] SD1046=page.xml
"""
from __future__ import annotations

import re
import sys

MIN_SIZE = 200_000_000
DRONE_ORDER = ["SD1045", "SD1046"]
NAME_RE = re.compile(r"^SD2019_WCS_v05-Phase0-D(\d{8})-T(\d{2})(\d{2})(\d{2})-0\.raw$")
CONTENT_RE = re.compile(
    r"<Contents><Key>(.*?)</Key><LastModified>.*?</LastModified><ETag>(.*?)</ETag>.*?<Size>(\d+)</Size>"
)


def parse_pages(paths: list[str]) -> list[tuple[str, int, str]]:
    out = []
    for path in paths:
        text = open(path, encoding="utf-8").read()
        for key, etag, size in CONTENT_RE.findall(text):
            out.append((key, int(size), etag.replace("&quot;", "").strip('"')))
    return out


def select(drone: str, objects: list[tuple[str, int, str]]) -> list[tuple[str, str, int, str]]:
    folder = f"data/raw/Reuben_Lasker/{drone}-2019-06/EK80/"
    by_day: dict[str, list[tuple[int, str, int, str]]] = {}
    for key, size, etag in objects:
        if not key.startswith(folder) or size < MIN_SIZE:
            continue
        name = key[len(folder):]
        match = NAME_RE.match(name)
        if not match:
            continue
        day, hh, mm, ss = match.groups()
        seconds = int(hh) * 3600 + int(mm) * 60 + int(ss)
        by_day.setdefault(day, []).append((seconds, name, size, etag))
    d = DRONE_ORDER.index(drone)
    chosen = []
    for i, day in enumerate(sorted(by_day)):
        target = ((7 * i + 11 * d) % 24) * 3600

        def distance(item):
            delta = abs(item[0] - target)
            return (min(delta, 86400 - delta), item[1])

        _, name, size, etag = min(by_day[day], key=distance)
        chosen.append((drone, name, size, etag))
    return chosen


def main() -> int:
    groups = {}
    for arg in sys.argv[1:]:
        drone, _, paths = arg.partition("=")
        groups[drone] = paths.split(",")
    for drone in DRONE_ORDER:
        for row in select(drone, parse_pages(groups[drone])):
            print(f'    ("{row[0]}", "{row[1]}", {row[2]}, "{row[3]}"),')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
