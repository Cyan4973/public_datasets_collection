#!/usr/bin/env python3
"""Resolve the station zips of DWD CDC hourly/sun/historical/.

Usage:
  discover.py <listing.html> <SD_Stundenwerte_Beschreibung_Stationen.txt> <out.tsv> [--min-end YYYYMMDD]

Selection (screener rule): keep the stations whose bis_datum in the station
description file (latin-1, space-padded columns; rows are not aligned to the
dashed ruler, so it is parsed by tokens) is >= --min-end (default 20200101), i.e. stations still reporting
in 2020 or later. The matching stundenwerte_SD_<id>_<begin>_<end>_hist.zip is
taken from the nginx listing (file name and size; end dates are never
hard-coded). Every selected station must have exactly one hist zip.

Writes file_name, size_bytes, listing_mtime, station_id, station_name,
bundesland, station_bis_datum. scripts/pinned_files.tsv was produced this way
on 2026-12-15 (listing zips all dated 10-Jun-2026, the annual version):
636 hist zips listed, 707 stations described, 289 selected. On that date the
selection was identical to "file-name end date >= 20200101".
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROW = re.compile(
    r'href="(stundenwerte_SD_(\d{5})_(\d{8})_(\d{8})_hist\.zip)">[^<]*</a>\s+'
    r'(\d{2}-[A-Za-z]{3}-\d{4} \d{2}:\d{2}(?::\d{2})?)\s+(\d+)\s*$',
    re.M,
)


LAENDER = {
    "Baden-Württemberg", "Bayern", "Berlin", "Brandenburg", "Bremen", "Hamburg", "Hessen",
    "Mecklenburg-Vorpommern", "Niedersachsen", "Nordrhein-Westfalen", "Rheinland-Pfalz",
    "Saarland", "Sachsen", "Sachsen-Anhalt", "Schleswig-Holstein", "Thüringen",
}


def parse_station_list(path: Path) -> dict[str, dict[str, str]]:
    """Rows are not aligned to the dashed ruler, so parse by tokens: six leading
    fields, a free-text name, then Bundesland (one token) and Abgabe (sometimes
    absent). Only id, von_datum and bis_datum are required; name/land are labels."""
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
        if (not re.fullmatch(r"\d{5}", rec["id"]) or not re.fullmatch(r"\d{8}", rec["von"])
                or not re.fullmatch(r"\d{8}", rec["bis"])):
            raise SystemExit(f"malformed station line: {line[:100]!r}")
        if rec["id"] in out:
            raise SystemExit(f"duplicate station {rec['id']} in station list")
        out[rec["id"]] = rec
    return out


def main() -> int:
    args = sys.argv[1:]
    min_end = "20200101"
    if "--min-end" in args:
        i = args.index("--min-end")
        min_end = args[i + 1]
        del args[i : i + 2]
    if len(args) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    rows = ROW.findall(Path(args[0]).read_text(encoding="utf-8", errors="replace"))
    if len(rows) < 300:
        print(f"listing parse found only {len(rows)} hist zips; refusing", file=sys.stderr)
        return 1
    by_sid: dict[str, tuple] = {}
    for r in rows:
        if r[1] in by_sid:
            print(f"duplicate station id {r[1]} in listing", file=sys.stderr)
            return 1
        by_sid[r[1]] = r
    stations = parse_station_list(Path(args[1]))
    out = ["file_name\tsize_bytes\tlisting_mtime\tstation_id\tstation_name\tbundesland\tstation_bis_datum"]
    kept = 0
    disagree = 0
    for sid in sorted(stations):
        st = stations[sid]
        if st["bis"] < min_end:
            continue
        if sid not in by_sid:
            print(f"selected station {sid} has no hist zip in the listing", file=sys.stderr)
            return 1
        name, _sid, _begin, end, mtime, size = by_sid[sid]
        if end < min_end:
            disagree += 1
        out.append(f"{name}\t{size}\t{mtime}\t{sid}\t{st['name']}\t{st['land']}\t{st['bis']}")
        kept += 1
    Path(args[2]).write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"listing_hist_zips={len(rows)} stations_described={len(stations)} "
          f"selected_bis_ge_{min_end}={kept} zip_end_before_cutoff={disagree}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
