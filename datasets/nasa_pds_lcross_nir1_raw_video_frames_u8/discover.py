#!/usr/bin/env python3
"""Regenerate sources.tsv from a local copy of the PDS index (no network).

How the resources were resolved (2026-12-24):
  curl -fL -o NIR1_RAW_INDEX.TAB https://planetarydata.jpl.nasa.gov/img/data/lcross/LCRO_0001/INDEX/NIR1_RAW_INDEX.TAB
  curl -fL -o NIR1_RAW_INDEX.LBL https://planetarydata.jpl.nasa.gov/img/data/lcross/LCRO_0001/INDEX/NIR1_RAW_INDEX.LBL
  python3 discover.py NIR1_RAW_INDEX.TAB NIR1_RAW_INDEX.LBL > sources.tsv

The index has 1,987 rows (QUICKLOOK 46, SWINGBY 323, EARTHLOOK1 55, MIRLOOK 70,
EARTHLOOK2 70, PREIMPACT 1,195, IMPACT 228). Dropping TARGET_NAME = TEST_IMAGE
(camera ramps / all-high / all-low initialization frames, 88 rows incl. all 46
QUICKLOOK rows) leaves 1,899 science frames (MOON 1,779, EARTH 120), already in
START_TIME order. Every 2nd of them (positions 0, 2, ...) gives 950 products.

The volume publishes no per-file checksums. img_sha256/lbl_sha256 are left
empty here; download.sh records SHA256SUMS on first fetch and
scripts/freeze_checksums.py copies them into sources.tsv, after which
download.sh enforces them.
"""
from __future__ import annotations

import hashlib
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "scripts"))
import lcross  # noqa: E402


def main() -> int:
    tab, lbl = Path(sys.argv[1]), Path(sys.argv[2])
    for path, pin in ((tab, lcross.INDEX_TAB), (lbl, lcross.INDEX_LBL)):
        data = path.read_bytes()
        if len(data) != pin["size"] or hashlib.sha256(data).hexdigest() != pin["sha256"]:
            raise SystemExit(f"{path} does not match the pinned size/SHA-256")
    rows = lcross.select(lcross.parse_index(tab, lbl))
    buf = io.StringIO()
    import csv
    w = csv.DictWriter(buf, fieldnames=lcross.SOURCES_COLUMNS, delimiter="\t", lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow(r)
    sys.stdout.write(buf.getvalue())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
