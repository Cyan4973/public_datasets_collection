#!/usr/bin/env python3
"""Resolve the pinned RHESSI observing-summary file list from the catalog listing.

Usage: python3 -I discover.py <catalog.html> <files.tsv>

The HESPERIA catalog directory
https://hesperia.gsfc.nasa.gov/hessidata/metadata/catalog/ lists one
`hsi_obssumm_YYYYMMDD_NNN.fits` per UT day (6,031 files, 2002-02-12..2018-08-05;
11 dates carry several reprocessing versions). This script:

* keeps the highest `_NNN` version for every date (the probed lower versions of
  duplicated dates are truncated reprocessings, e.g. 20020419_111 is 70% zero
  where 20020419_121 is 24% zero);
* selects every 3rd calendar day starting 2002-02-12 through 2017-12-31
  (2018 is after the end of science operations: probed days are all-zero);
* writes `date<TAB>file_name<TAB>version` sorted by date.

It was run once at authoring time (2026-12-16) to produce `files.tsv`, which
the recipe pins; `download.sh` re-checks that every pinned name is still listed.
"""
from __future__ import annotations

import datetime as dt
import re
import sys
from pathlib import Path

START = dt.date(2002, 2, 12)
END = dt.date(2017, 12, 31)
STEP_DAYS = 3


def main() -> int:
    listing = Path(sys.argv[1]).read_text(encoding="utf-8", errors="replace")
    names = sorted(set(re.findall(r'href="(hsi_obssumm_(\d{8})_(\d{3})\.fits)"', listing)))
    best: dict[str, tuple[str, int]] = {}
    for name, day, version in names:
        if day not in best or int(version) > best[day][1]:
            best[day] = (name, int(version))
    rows = []
    missing = []
    day = START
    while day <= END:
        key = day.strftime("%Y%m%d")
        if key in best:
            rows.append(f"{key}\t{best[key][0]}\t{best[key][1]:03d}")
        else:
            missing.append(key)
        day += dt.timedelta(days=STEP_DAYS)
    Path(sys.argv[2]).write_text("\n".join(rows) + "\n", encoding="utf-8")
    print(f"listed={len(names)} dates={len(best)} selected={len(rows)} missing={len(missing)} {missing[:10]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
