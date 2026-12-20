#!/usr/bin/env python3
"""Resolve the station files of DWD CDC derived_germany/fire_danger_index/woodland/recomputed/historical/.

Usage:
  discover.py <listing.html> <stations_list.txt> <out.tsv> [<pinned.tsv>]

Selection: every
  derived_germany_fire_danger_index_woodland_recomputed_historical_<station>_v2-3--0.csv.gz
in the nginx autoindex listing (file name, exact size, listing mtime). Only the
model/input version v2-3--0 is accepted; any other version string in a csv.gz
name is reported and makes the script fail (a version change must be reviewed).
The rolling recent/ directory is never consulted.

Station name and Bundesland come from the version's stations_list.txt
(latin-1, ';'-separated: Stationsindex; Hoehe in m;Breite;Laenge;Name;Bundesland,
fields space padded). They are labels only and play no role in selection.

If <pinned.tsv> is given, its sha256 column is carried over for unchanged
(name, size) rows, so a re-discovery does not lose pinned checksums.

Writes: file_name, size_bytes, listing_mtime, station_id, station_name,
bundesland, sha256 (empty when not yet pinned).

scripts/pinned_files.tsv was produced this way on 2026-12-20 from the listing
(all csv.gz dated 03-Mar-2026, the annual version with data to 2024-12-31):
482 files, 18,771,489 bytes; 484 stations described.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

PREFIX = "derived_germany_fire_danger_index_woodland_recomputed_historical_"
VERSION = "v2-3--0"
ROW = re.compile(
    r'href="(' + PREFIX + r'(\d+)_(v[0-9-]+)\.csv\.gz)">[^<]*</a>\s+'
    r'(\d{2}-[A-Za-z]{3}-\d{4} \d{2}:\d{2}(?::\d{2})?)\s+(\d+)\s*$',
    re.M,
)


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
    other = [r[0] for r in rows if r[2] != VERSION]
    if other:
        print(f"listing holds csv.gz files of another version: {other[:5]}", file=sys.stderr)
        return 1
    if len(rows) < 400:
        print(f"listing parse found only {len(rows)} station files; refusing", file=sys.stderr)
        return 1
    if text.count(".csv.gz\"") != len(rows):
        print("listing holds csv.gz entries the row pattern did not parse; refusing", file=sys.stderr)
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
            if len(f) >= 7 and f[6]:
                pinned_sha[(f[0], f[1])] = f[6]
    stations = parse_station_list(Path(args[1]))
    out = ["file_name\tsize_bytes\tlisting_mtime\tstation_id\tstation_name\tbundesland\tsha256"]
    total = 0
    unlabeled = 0
    for name, sid, _ver, mtime, size in sorted(rows, key=lambda r: int(r[1])):
        label = stations.get(int(sid))
        if label is None:
            unlabeled += 1
            label = ("", "")
        out.append(f"{name}\t{size}\t{mtime}\t{int(sid)}\t{label[0]}\t{label[1]}\t{pinned_sha.get((name, size), '')}")
        total += int(size)
    Path(args[2]).write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"listing_station_files={len(rows)} file_bytes={total} stations_described={len(stations)} "
          f"files_without_station_label={unlabeled}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
