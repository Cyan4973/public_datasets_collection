#!/usr/bin/env python3
"""Authoring-time helper for discover.sh (metadata only, no network I/O).

Two subcommands:

``select``  parse the Apache directory listings of
            data/hsbmhf/YYYY/MM/ (2015-01..2015-11), keep v02 day files with
            day in [FIRST_DAY, LAST_DAY], keep the highest rNN per day, and
            pick DAYS_PER_MONTH evenly spaced days per calendar month
            (positions floor((2i+1)*n/(2K)) among the n eligible days of the
            month, chronological order). Prints one "YYYY/MM/<stem>" per line.

``pin``     read the per-file PDS4 labels (.xml) fetched by discover.sh and
            write sources.tsv: day, revision, relative path, CDF size and MD5
            from <File>, record count (bursts) of the 'data' array.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

FIRST_DAY = "20150115"   # SIS: before 2015-01-15 LPW was not at optimal settings
LAST_DAY = "20151130"    # end of the daily HF-burst era
DAYS_PER_MONTH = 4
ROW = re.compile(r'href="(mvn_lpw_l0b_hsbmhf_(\d{8})_v(\d\d)_r(\d\d)\.cdf)"')


def select(listings: list[str]) -> list[str]:
    best: dict[str, tuple[int, str]] = {}
    for path in listings:
        text = Path(path).read_text(errors="strict")
        for name, day, ver, rev in ROW.findall(text):
            if ver != "02" or not FIRST_DAY <= day <= LAST_DAY:
                continue
            if day not in best or int(rev) > best[day][0]:
                best[day] = (int(rev), name)
    by_month: dict[str, list[str]] = {}
    for day in sorted(best):
        by_month.setdefault(day[:6], []).append(day)
    out = []
    for month in sorted(by_month):
        days = by_month[month]
        n = len(days)
        k = min(DAYS_PER_MONTH, n)
        for i in range(k):
            day = days[((2 * i + 1) * n) // (2 * k)]
            out.append(f"{day[:4]}/{day[4:6]}/{best[day][1][:-4]}")
    return out


def pin(labels: list[str], out: str) -> None:
    rows = ["day\trevision\trel_path\tcdf_size_bytes\tcdf_md5\tn_bursts"]
    for path in sorted(labels, key=lambda p: Path(p).name):
        raw = Path(path).read_bytes()
        text = raw.decode("utf-8")
        name = re.search(r"<file_name>(mvn_lpw_l0b_hsbmhf_(\d{8})_v02_(r\d\d)\.cdf)</file_name>", text)
        size = re.search(r'<file_size unit="byte">(\d+)</file_size>', text)
        md5 = re.search(r"<md5_checksum>([0-9a-f]{32})</md5_checksum>", text)
        arr = re.search(r"<local_identifier>data</local_identifier>.*?<data_type>IEEE754MSBSingle</data_type>"
                        r".*?<elements>(\d+)</elements>.*?<elements>4097</elements>", text, re.S)
        if not (name and size and md5 and arr):
            raise SystemExit(f"{path}: label does not have the expected File/Array content")
        if Path(path).name != name.group(1)[:-4] + ".xml":
            raise SystemExit(f"{path}: label names {name.group(1)}")
        day, rev = name.group(2), name.group(3)
        rel = f"{day[:4]}/{day[4:6]}/{name.group(1)}"
        rows.append("\t".join([day, rev, rel, size.group(1), md5.group(1), arr.group(1)]))
    Path(out).write_text("\n".join(rows) + "\n")
    print(f"wrote {out}: {len(rows) - 1} days", file=sys.stderr)


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("select")
    s.add_argument("listings", nargs="+")
    p = sub.add_parser("pin")
    p.add_argument("--out", required=True)
    p.add_argument("labels", nargs="+")
    a = ap.parse_args()
    if a.cmd == "select":
        print("\n".join(select(a.listings)))
    else:
        pin(a.labels, a.out)


if __name__ == "__main__":
    main()
