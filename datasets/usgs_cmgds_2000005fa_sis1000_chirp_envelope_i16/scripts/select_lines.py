#!/usr/bin/env python3
"""Deterministic line-file selection for usgs_cmgds_2000005fa_sis1000_chirp_envelope_i16.

Input: inventory.tsv, one row per .segy file of
https://cmgds.marine.usgs.gov/data/2000_005_FA/ (152 files), with the exact
Content-Range size, ETag and Last-Modified of each file, and ns / trace count
read from a 3,840-byte range GET of each file's SEG-Y headers (see discover.sh).

Rule: sort the 152 files by (line number, file part). Split that list into
STRATA contiguous strata of near-equal size (stratum i covers
[i*n//STRATA, (i+1)*n//STRATA)). In each stratum keep the one file with
size >= MIN_BYTES whose size is closest to TARGET_BYTES (ties: lower line,
then lower part). This spreads the selection over the whole survey (both
MPAs, every survey day) while favouring median-or-smaller files so the
primary output stays well below the 1 GB cap.

Usage: select_lines.py inventory.tsv > sources.tsv
"""
import csv
import sys

# The sha256 column is "-" until the first verified download pins it.
STRATA = 20
MIN_BYTES = 10_000_000
TARGET_BYTES = 20_000_000


def main() -> None:
    with open(sys.argv[1], newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    if len(rows) != 152:
        raise SystemExit(f"expected 152 inventory rows, found {len(rows)}")
    for row in rows:
        size = int(row["size_bytes"])
        ns = int(row["ns"])
        traces = int(row["traces"])
        if size != 3600 + traces * (240 + 2 * ns):
            raise SystemExit(f"inventory row does not consume exactly: {row['file']}")
    rows.sort(key=lambda r: (int(r["line"]), int(r["part"])))
    n = len(rows)
    chosen = []
    for i in range(STRATA):
        stratum = rows[(i * n) // STRATA:((i + 1) * n) // STRATA]
        eligible = [r for r in stratum if int(r["size_bytes"]) >= MIN_BYTES]
        if not eligible:
            raise SystemExit(f"stratum {i} has no eligible file")
        best = min(eligible, key=lambda r: (abs(int(r["size_bytes"]) - TARGET_BYTES), int(r["line"]), int(r["part"])))
        chosen.append((i, best))
    out = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
    out.writerow(["file", "stratum", "line", "part", "size_bytes", "ns", "traces", "etag", "last_modified", "sha256"])
    for i, r in chosen:
        out.writerow([r["file"], i, r["line"], r["part"], r["size_bytes"], r["ns"], r["traces"], r["etag"], r["last_modified"], "-"])


if __name__ == "__main__":
    main()
