#!/usr/bin/env python3
"""Resolve the station zips of DWD CDC subdaily/wind/historical/ (FK_TER).

Usage:
  discover.py <listing.html> <FK_Terminwerte_Beschreibung_Stationen.txt> <out.tsv>

Selection: every terminwerte_FK_<id>_<begin>_<end>_hist.zip in the nginx
listing (file name and exact size; begin/end dates are taken from the names,
never hard-coded). The whole historical population is planned, one zip per
station (the listing must not repeat a station id); the period, era and term
selection happens in the build from the data and the per-station parameter
metadata. recent/ is never used (rolling, quality control unfinished,
overlaps historical/). Station names and Bundesland come from the station
description file (latin-1, space-padded columns, parsed by tokens) and are
labels only.

Writes file_name, size_bytes, listing_mtime, station_id, station_name,
bundesland, name_begin, name_end. scripts/pinned_files.tsv was produced this
way on 2026-12-24 from the listing of that day: 1147 hist zips,
180,206,829 bytes.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROW = re.compile(
    r'href="(terminwerte_FK_(\d{5})_(\d{8})_(\d{8})_hist\.zip)">[^<]*</a>\s+'
    r'(\d{2}-[A-Za-z]{3}-\d{4} \d{2}:\d{2}(?::\d{2})?)\s+(\d+)\s*$',
    re.M,
)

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
        if len(tok) < 7 or not re.fullmatch(r"\d{5}", tok[0]):
            raise SystemExit(f"malformed station line: {line[:100]!r}")
        rec = dict(zip(["id", "von", "bis", "hoehe", "lat", "lon"], tok[:6]))
        li = next((i for i in range(7, len(tok)) if tok[i] in LAENDER), len(tok))
        rec["name"] = " ".join(tok[6:li])
        rec["land"] = tok[li] if li < len(tok) else ""
        out[rec["id"]] = rec
    return out


def main() -> int:
    args = sys.argv[1:]
    if len(args) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    rows = ROW.findall(Path(args[0]).read_text(encoding="utf-8", errors="replace"))
    if len(rows) < 1000:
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
    unlabeled = 0
    total = 0
    for name, sid, begin, end, mtime, size in sorted(rows, key=lambda r: r[1]):
        st = stations.get(sid, {})
        if not st:
            unlabeled += 1
        out.append(f"{name}\t{size}\t{mtime}\t{sid}\t{st.get('name', '')}\t{st.get('land', '')}\t{begin}\t{end}")
        total += int(size)
    Path(args[2]).write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"listing_hist_zips={len(rows)} zip_bytes={total} stations_described={len(stations)} "
          f"zips_without_station_label={unlabeled}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
