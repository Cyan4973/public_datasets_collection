#!/usr/bin/env python3
"""Resolve the station files of DWD CDC derived_germany/soil/daily/historical/.

Usage:
  discover.py <listing.html> <stations_list.txt> <out.tsv> [<pinned.tsv>]

Selection: every
  derived_germany_soil_daily_historical_v2_<station>.txt.gz
in the nginx autoindex listing (file name, exact size, listing mtime). Only the
v2 product is accepted; a .txt.gz with any other name pattern (for instance a
v3 version) is reported and makes the script fail, so a version change gets
reviewed. The rolling recent/ directory is never consulted. The AMBETI.pdf
model document and the stations map PNG are not station files and are ignored.

Station name and Bundesland come from the stations list
(latin-1, ';'-separated: Stationsindex; Hoehe in m;Breite;Laenge;Name;Bundesland,
fields space padded). They are labels only and play no role in selection.

If <pinned.tsv> is given, its sha256 column is carried over for unchanged
(name, size) rows, so a re-discovery keeps the pinned checksums.

Writes: file_name, size_bytes, listing_mtime, station_id, station_name,
bundesland, sha256 ('-' when not yet pinned).

scripts/pinned_files.tsv was produced this way on 2026-12-20 from the listing:
493 files, 223,694,829 bytes (485 files dated 01-Feb-2026, 4 dated
01-Feb-2025 and 4 dated 13-Mar-2024, stations whose record ends earlier).
The sha256 of the 17 files fetched as authoring probes is pinned; the other
rows are recorded by download.sh in download_inventory.tsv.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

PREFIX = "derived_germany_soil_daily_historical_v2_"
ROW = re.compile(
    r'href="(' + PREFIX + r'(\d+)\.txt\.gz)">[^<]*</a>\s+'
    r'(\d{2}-[A-Za-z]{3}-\d{4} \d{2}:\d{2}(?::\d{2})?)\s+(\d+)\s*$',
    re.M,
)
ANY_GZ = re.compile(r'href="([^"]+\.txt\.gz)"')


def parse_station_list(path: Path) -> dict[int, tuple[str, str]]:
    lines = path.read_text(encoding="latin-1").splitlines()
    if not lines or not lines[0].startswith("Stationsindex;"):
        raise SystemExit("stations list header unexpected")
    out: dict[int, tuple[str, str]] = {}
    for line in lines[1:]:
        if not line.strip():
            continue
        f = [x.strip() for x in line.split(";")]
        if len(f) != 6 or not f[0].isdigit():
            raise SystemExit(f"malformed stations list line: {line[:100]!r}")
        sid = int(f[0])
        if sid in out:
            raise SystemExit(f"duplicate station {sid} in stations list")
        out[sid] = (f[4], f[5])
    return out


def main() -> int:
    args = sys.argv[1:]
    if len(args) not in (3, 4):
        print(__doc__, file=sys.stderr)
        return 2
    text = Path(args[0]).read_text(encoding="utf-8", errors="replace")
    rows = ROW.findall(text)
    all_gz = ANY_GZ.findall(text)
    parsed = {r[0] for r in rows}
    other = [n for n in all_gz if n not in parsed]
    if other:
        print(f"listing holds .txt.gz entries outside the v2 station pattern: {other[:5]}", file=sys.stderr)
        return 1
    if len(rows) < 400:
        print(f"listing parse found only {len(rows)} station files; refusing", file=sys.stderr)
        return 1
    seen: set[int] = set()
    for r in rows:
        sid = int(r[1])
        if sid in seen:
            print(f"duplicate station id {sid} in listing", file=sys.stderr)
            return 1
        seen.add(sid)
    pinned_sha: dict[tuple[str, str], str] = {}
    if len(args) == 4 and Path(args[3]).exists():
        for line in Path(args[3]).read_text(encoding="utf-8").splitlines()[1:]:
            f = line.split("\t")
            if len(f) >= 7 and f[6] and f[6] != "-":
                pinned_sha[(f[0], f[1])] = f[6]
    stations = parse_station_list(Path(args[1]))
    out = ["file_name\tsize_bytes\tlisting_mtime\tstation_id\tstation_name\tbundesland\tsha256"]
    total = 0
    unlabeled = 0
    for name, sid, mtime, size in sorted(rows, key=lambda r: int(r[1])):
        label = stations.get(int(sid))
        if label is None:
            unlabeled += 1
            label = ("", "")
        out.append(f"{name}\t{size}\t{mtime}\t{int(sid)}\t{label[0]}\t{label[1]}\t{pinned_sha.get((name, size), '-')}")
        total += int(size)
    Path(args[2]).write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"listing_station_files={len(rows)} file_bytes={total} stations_described={len(stations)} "
          f"files_without_station_label={unlabeled}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
