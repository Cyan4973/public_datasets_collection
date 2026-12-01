#!/usr/bin/env python3
"""Select PHSEN-A daily port-agent files from saved month listings.

Usage: select_files.py LISTING_DIR > selection.tsv
LISTING_DIR holds month listings named <SITE>_<NODE>_<INSTRUMENT>_<YYYY>_<MM>.html
(as written by discover.sh). Output columns: instrument, dir, filename,
listing_date, listing_size.

Rules (deterministic):
  * file name <INSTRUMENT>_<ip>_2101_<YYYYMMDD>T<HHMM>_UTC.dat for one of the
    six PHSEN-A instruments;
  * file date <= CUTOFF (2026-10-31), so no still-growing file is pinned;
  * listed size between 8K and 100K: below 8K a file cannot hold the 12
    records the build requires; above 100K the archive holds multi-day dumps,
    status-only logs and non-0A record floods (4.0M, 7.1M, 322K files).
Every remaining file is selected (whole population, no subsampling).
"""
import re
import sys
from pathlib import Path

INSTRUMENTS = {"PHSENA101", "PHSENA102", "PHSENA106", "PHSENA108", "PHSENA301", "PHSENA302"}
CUTOFF = "20261031"
ROW_RE = re.compile(r'href="([^"/]+\.dat)">[^<]*</a>\s*(\d{4}-\d\d-\d\d \d\d:\d\d)\s+([0-9.]+[KMG]?)')
NAME_RE = re.compile(r"^(PHSENA\d{3})_[0-9.]+_2101_(\d{8})T\d{4}_UTC\.dat$")


def kib(s: str) -> float:
    mult = {"K": 1.0, "M": 1024.0, "G": 1024.0 ** 2}
    if s[-1] in mult:
        return float(s[:-1]) * mult[s[-1]]
    return float(s) / 1024.0


def main() -> int:
    rows = []
    for f in sorted(Path(sys.argv[1]).glob("*.html")):
        site, node, inst, year, month = f.stem.split("_")
        d = f"{site}/{node}/{inst}/{year}/{month}"
        for m in ROW_RE.finditer(f.read_text(errors="replace")):
            name, ldate, lsize = m.groups()
            nm = NAME_RE.match(name)
            if not nm or nm.group(1) != inst or inst not in INSTRUMENTS:
                continue
            if nm.group(2) > CUTOFF or nm.group(2)[:4] != year or nm.group(2)[4:6] != month:
                continue
            if not (8.0 <= kib(lsize) <= 100.0):
                continue
            rows.append((inst, d, name, ldate, lsize))
    rows.sort(key=lambda r: (r[0], r[2]))
    for r in rows:
        print("\t".join(r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
