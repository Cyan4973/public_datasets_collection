#!/usr/bin/env python3
"""Resolve the station zips of DWD CDC hourly/cloud_type/historical/ to download.

Usage:
  discover.py <listing.html> <CS_Stundenwerte_Beschreibung_Stationen.txt> <out.tsv>

Population: every stundenwerte_CS_<id>_<begin>_<end>_hist.zip in the nginx
listing (file name, exact size and mtime; begin/end dates come from the
names, never hard-coded).

Download selection (a pre-filter only; station-year selection happens in the
build from the data itself):
  * the name span must overlap the genus era 1991..2025 by >= 2 calendar
    years (the build needs >= 2 contiguous qualifying years from 1991 on), and
  * the zip must be >= 300,000 bytes. The listing is bimodal: 314 zips are
    below 100 kB, and author-phase probes of four zips of 77-177 kB
    (00222, 00954, 01185, 02503) found at most ~1,750 rows per year (3-hourly
    or daytime-only cadence), while one hourly year of this 22-column product
    takes roughly 100-150 kB compressed. Zips below 300 kB therefore cannot hold
    the two hourly (>= 8000 rows) years the build requires.
On the 2026-12-20 listing (595 zips, 1,236,588,474 bytes, all dated
10-Jun-2026) this keeps 247 zips, 1,206,976,459 bytes (97.6% of the bytes).

Station names and Bundesland come from the station description file (latin-1,
space-padded columns, parsed by tokens) and are labels only.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROW = re.compile(
    r'href="(stundenwerte_CS_(\d{5})_(\d{8})_(\d{8})_hist\.zip)">[^<]*</a>\s+'
    r'(\d{2}-[A-Za-z]{3}-\d{4} \d{2}:\d{2}(?::\d{2})?)\s+(\d+)\s*$',
    re.M,
)
ERA_FIRST, ERA_LAST = 1991, 2025
MIN_OVERLAP_YEARS = 2
MIN_ZIP_BYTES = 300_000

LAENDER = {
    "Baden-Württemberg", "Bayern", "Berlin", "Brandenburg", "Bremen", "Hamburg", "Hessen",
    "Mecklenburg-Vorpommern", "Niedersachsen", "Nordrhein-Westfalen", "Rheinland-Pfalz",
    "Saarland", "Sachsen", "Sachsen-Anhalt", "Schleswig-Holstein", "Thüringen",
}


def parse_station_list(path: Path) -> dict[str, dict[str, str]]:
    lines = path.read_text(encoding="latin-1").splitlines()
    if len(lines) < 3 or not lines[0].startswith("Stations_id von_datum bis_datum"):
        raise SystemExit("station list header unexpected")
    out: dict[str, dict[str, str]] = {}
    for line in lines[2:]:
        tok = line.split()
        if not tok:
            continue
        if len(tok) < 7:
            raise SystemExit(f"malformed station line: {line[:100]!r}")
        rec = dict(zip(["id", "von", "bis", "hoehe", "lat", "lon"], tok[:6]))
        li = max((i for i in range(7, len(tok)) if tok[i] in LAENDER), default=len(tok))
        rec["name"] = " ".join(tok[6:li])
        rec["land"] = tok[li] if li < len(tok) else ""
        if not re.fullmatch(r"\d{5}", rec["id"]):
            raise SystemExit(f"malformed station line: {line[:100]!r}")
        if rec["id"] in out:
            raise SystemExit(f"duplicate station {rec['id']} in station list")
        out[rec["id"]] = rec
    return out


def main() -> int:
    args = sys.argv[1:]
    if len(args) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    rows = ROW.findall(Path(args[0]).read_text(encoding="utf-8", errors="replace"))
    if len(rows) < 500:
        print(f"listing parse found only {len(rows)} hist zips; refusing", file=sys.stderr)
        return 1
    seen: set[str] = set()
    for r in rows:
        if r[1] in seen:
            print(f"duplicate station id {r[1]} in listing", file=sys.stderr)
            return 1
        seen.add(r[1])
    stations = parse_station_list(Path(args[1]))
    out = ["file_name\tsize_bytes\tlisting_mtime\tstation_id\tstation_name\tbundesland\tname_begin\tname_end"]
    unlabeled = kept = total = all_bytes = 0
    for name, sid, begin, end, mtime, size in sorted(rows, key=lambda r: r[1]):
        all_bytes += int(size)
        overlap = min(int(end[:4]), ERA_LAST) - max(int(begin[:4]), ERA_FIRST) + 1
        if overlap < MIN_OVERLAP_YEARS or int(size) < MIN_ZIP_BYTES:
            continue
        st = stations.get(sid, {})
        if not st:
            unlabeled += 1
        out.append(f"{name}\t{size}\t{mtime}\t{sid}\t{st.get('name', '')}\t{st.get('land', '')}\t{begin}\t{end}")
        kept += 1
        total += int(size)
    Path(args[2]).write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"listing_hist_zips={len(rows)} listing_bytes={all_bytes} planned_zips={kept} planned_bytes={total} "
          f"stations_described={len(stations)} planned_without_station_label={unlabeled}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
