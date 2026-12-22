#!/usr/bin/env python3
"""Resolve the pinned file list (sources.tsv) for
physionet_vet_anesthesia_drager_medibus_capnogram_co2_codes_u16.

Inputs are publisher files of PhysioNet veterinary-vitals-anesthesia 1.0.0
fetched by discover.sh (curl): track_inventory.csv, record_manifest.csv,
SHA256SUMS.txt and the nginx listing of vital/ (exact byte sizes).

Selection: every record file whose track_inventory.csv lists
device == 'MedibusX', track == 'MedibusX/CO2', type == 'wave',
srate_hz == '50.0', unit == 'mmHg'. The 16 files carrying the same track at
62.5 Hz (all 5-x cases) are excluded: different sampling rate and a different
burst pattern. Output rows are sorted by filename (byte order).

The `selection` subcommand prints only the filename + sha256 + case columns
derived from the CSVs, so download.sh can re-derive the selection from the
pinned publisher files without the listing.
"""

from __future__ import annotations

import argparse
import csv
import re
import sys

COLUMNS = ["filename", "size_bytes", "sha256", "case_id", "segment_index",
           "segments_in_case", "duration_min"]


def select(track_inventory: str, record_manifest: str, sums: str):
    inv = list(csv.DictReader(open(track_inventory, newline="")))
    man = {r["file"]: r for r in csv.DictReader(open(record_manifest, newline=""))}
    sha = {}
    for line in open(sums):
        parts = line.split()
        if len(parts) == 2:
            sha[parts[1]] = parts[0]
    files = sorted({r["file"] for r in inv
                    if r["device"] == "MedibusX" and r["track"] == "MedibusX/CO2"
                    and r["type"] == "wave" and r["srate_hz"] == "50.0" and r["unit"] == "mmHg"})
    rows = []
    for f in files:
        m = man[f]
        rows.append({"filename": f, "sha256": sha["vital/" + f], "case_id": m["case_id"],
                     "segment_index": m["segment_index"], "segments_in_case": m["segments_in_case"],
                     "duration_min": m["duration_min"]})
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("sources", "selection"):
        p = sub.add_parser(name)
        p.add_argument("--track-inventory", required=True)
        p.add_argument("--record-manifest", required=True)
        p.add_argument("--sha256sums", required=True)
        if name == "sources":
            p.add_argument("--listing", required=True)
    a = ap.parse_args()
    rows = select(a.track_inventory, a.record_manifest, a.sha256sums)
    if a.cmd == "selection":
        for r in rows:
            print("\t".join([r["filename"], r["sha256"], r["case_id"], r["segment_index"],
                             r["segments_in_case"], r["duration_min"]]))
        return
    listing = open(a.listing).read()
    sizes = {m.group(1): int(m.group(2))
             for m in re.finditer(r'href="([^"/]+\.vital)".*?\s(\d+)\s*$', listing, re.M)}
    out = sys.stdout
    out.write("\t".join(COLUMNS) + "\n")
    for r in rows:
        r["size_bytes"] = str(sizes[r["filename"]])
        out.write("\t".join(r[c] for c in COLUMNS) + "\n")


if __name__ == "__main__":
    main()
