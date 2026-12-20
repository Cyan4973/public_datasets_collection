#!/usr/bin/env python3
"""Deterministic selection of SUNA-era NUTNR daily logs from saved listings.

Input: a directory of saved Apache listings named <path with '/' -> '~'>.html,
one per /files/<SITE>/D000NN/[cg_data/]dclNN/nutnr/ directory.
Output (stdout, TSV): site, deployment, directory path, file name.

Rules (documented in manifest.toml deterministic_notes):
- Only SUNA V2 deployments. A one-log range probe per deployment (2026-12-20)
  showed ISUS frames (SATNLC/SATNDC 8-field concentration frames, then 277-field
  SATNLF full frames) up to and SUNA SATSLF 286-field frames from these
  deployments on: CE01ISSM D00008, CE02SHSM D00007, CE04OSSM D00006,
  CE06ISSM D00008, CE07SHSM D00007, CE09OSSM D00007.
- File name <YYYYMMDD>.nutnr.log with 2017-01-01 <= date <= DATE_CUTOFF
  (no clock-reset 1970 names; no still-growing files of live deployments).
- Listed size >= 20K (drops empty and stub logs from power cycles).
- Within each nutnr directory, files sorted by name; keep position i with
  i % STRIDE == OFFSET (every 25th day, starting at the 13th).
"""
import re
import sys
from pathlib import Path

FIRST_SUNA = {"CE01ISSM": 8, "CE02SHSM": 7, "CE04OSSM": 6, "CE06ISSM": 8, "CE07SHSM": 7, "CE09OSSM": 7}
STRIDE = 25
OFFSET = 12
MIN_LISTED = 20 * 1024
DATE_MIN = "20170101"
DATE_CUTOFF = "20261215"
ROW = re.compile(r'<a href="(\d{8})\.nutnr\.log">[^<]*</a>\s+\S+ \S+\s+([0-9.]+[KMG]?)\s')


def listed_bytes(s: str) -> float:
    if s[-1] in "KMG":
        return float(s[:-1]) * 1024 ** ("KMG".index(s[-1]) + 1)
    return float(s)


def main() -> int:
    out = []
    for f in sorted(Path(sys.argv[1]).glob("*.html")):
        path = f.stem.replace("~", "/") + "/nutnr"
        parts = path.split("/")
        site, dep = parts[0], parts[1]
        if site not in FIRST_SUNA or not re.fullmatch(r"D\d{5}", dep) or int(dep[1:]) < FIRST_SUNA[site]:
            continue
        names = sorted({m.group(1) for m in ROW.finditer(f.read_text(errors="replace"))
                        if DATE_MIN <= m.group(1) <= DATE_CUTOFF and listed_bytes(m.group(2)) >= MIN_LISTED})
        for i, d in enumerate(names):
            if i % STRIDE == OFFSET:
                out.append((site, dep, path, f"{d}.nutnr.log"))
    for r in sorted(out):
        print("\t".join(r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
