#!/usr/bin/env python3
"""Resolve the station zips of DWD CDC daily/more_precip/historical/ to download.

Usage:
  discover.py <listing.html> <RR_Tageswerte_Beschreibung_Stationen.txt> <out.tsv>

Selection (download scope, applied before any payload is fetched):
  * every tageswerte_RR_<id>_<begin>_<end>_hist.zip in the nginx autoindex
    listing (file name and exact size; begin/end dates come from the name);
  * the station must appear in the station description file with
    Stationshoehe <= 600 m (current station elevation; the build re-checks
    the full elevation history in Metadaten_Geographie_<id>.txt);
  * the zip's name span (end - begin) must be >= 30 years
    (>= 30 * 365.25 days).
recent/ (rolling, quality control unfinished, overlaps historical/) is never
used. The station description file is fixed-width latin-1 with space padding;
it is parsed by whitespace tokens: id, von_datum, bis_datum, Stationshoehe,
geoBreite, geoLaenge, Stationsname (may contain spaces), Bundesland, Abgabe.

Writes file_name, size_bytes, listing_mtime, station_id, station_name,
bundesland, elevation_m, name_begin, name_end. scripts/pinned_files.tsv was
produced this way on 2026-12-21 from the listing of that day (all zips dated
10-Jun-2026, the annual historical version 2026).
"""
from __future__ import annotations

import re
import sys
from datetime import date
from pathlib import Path

ROW = re.compile(
    r'href="(tageswerte_RR_(\d{5})_(\d{8})_(\d{8})_hist\.zip)">[^<]*</a>\s+'
    r'(\d{2}-[A-Za-z]{3}-\d{4} \d{2}:\d{2}(?::\d{2})?)\s+(\d+)\s*$',
    re.M,
)

LAENDER = {
    "Baden-Württemberg", "Bayern", "Berlin", "Brandenburg", "Bremen", "Hamburg", "Hessen",
    "Mecklenburg-Vorpommern", "Niedersachsen", "Nordrhein-Westfalen", "Rheinland-Pfalz",
    "Saarland", "Sachsen", "Sachsen-Anhalt", "Schleswig-Holstein", "Thüringen",
}
MAX_ELEVATION_M = 600
MIN_SPAN_DAYS = 30 * 365.25


def ymd(s: str) -> date:
    return date(int(s[:4]), int(s[4:6]), int(s[6:8]))


def parse_station_list(path: Path) -> dict[str, dict[str, str]]:
    lines = path.read_text(encoding="latin-1").splitlines()
    if len(lines) < 3 or not lines[0].startswith("Stations_id von_datum bis_datum Stationshoehe"):
        raise SystemExit("station list header unexpected")
    out: dict[str, dict[str, str]] = {}
    for line in lines[2:]:
        tok = line.split()
        if not tok:
            continue
        if len(tok) < 7 or not re.fullmatch(r"\d{5}", tok[0]) or not re.fullmatch(r"-?\d+", tok[3]):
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
    if len(rows) < 5000:
        print(f"listing parse found only {len(rows)} hist zips; refusing", file=sys.stderr)
        return 1
    seen: set[str] = set()
    for r in rows:
        if r[1] in seen:
            print(f"duplicate station id {r[1]} in listing", file=sys.stderr)
            return 1
        seen.add(r[1])
    stations = parse_station_list(Path(args[1]))
    out = ["file_name\tsize_bytes\tlisting_mtime\tstation_id\tstation_name\tbundesland\televation_m\tname_begin\tname_end"]
    n_nolabel = n_high = n_short = 0
    total = 0
    for name, sid, begin, end, mtime, size in sorted(rows, key=lambda r: r[1]):
        st = stations.get(sid)
        if not st:
            n_nolabel += 1
            continue
        if int(st["hoehe"]) > MAX_ELEVATION_M:
            n_high += 1
            continue
        if (ymd(end) - ymd(begin)).days < MIN_SPAN_DAYS:
            n_short += 1
            continue
        out.append(f"{name}\t{size}\t{mtime}\t{sid}\t{st['name']}\t{st['land']}\t{st['hoehe']}\t{begin}\t{end}")
        total += int(size)
    Path(args[2]).write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"listing_hist_zips={len(rows)} selected={len(out) - 1} selected_zip_bytes={total} "
          f"skipped_no_station_entry={n_nolabel} skipped_elevation_gt_{MAX_ELEVATION_M}={n_high} "
          f"skipped_span_lt_30y={n_short} stations_described={len(stations)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
