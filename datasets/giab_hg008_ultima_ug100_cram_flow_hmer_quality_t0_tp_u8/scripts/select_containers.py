"""Deterministic container selection from the two pinned .crai files.

Usage: select_containers.py DOWNLOAD_DIR [--check]

Rule: per CRAM, keep .crai rows with ref id 0..22 (chr1..chr22, chrX) whose
container byte offset occurs once (single-slice container); with n eligible
rows, pick index floor((2k+1)*n/60) for k = 0..29. The byte length of each
pick (container header + data) was resolved at authoring time (2026-12-22) by
a 64-byte range request per container and frozen in containers.tsv; the data
length must equal the .crai slice offset + slice size, so --check verifies
byte_length - (slice_offset + slice_size) is a plausible container-header size.
"""

import csv
import gzip
import os
import sys

PER_CRAM = 30
CHROMS = [f"chr{i}" for i in range(1, 23)] + ["chrX"]


def select(crai_path):
    rows = [tuple(map(int, line.split("\t"))) for line in gzip.open(crai_path, "rt") if line.strip()]
    per_off = {}
    for r in rows:
        per_off[r[3]] = per_off.get(r[3], 0) + 1
    eligible = [r for r in rows if 0 <= r[0] <= 22 and per_off[r[3]] == 1]
    n = len(eligible)
    return [eligible[(2 * k + 1) * n // (2 * PER_CRAM)] for k in range(PER_CRAM)]


def main():
    ddir = sys.argv[1]
    check = "--check" in sys.argv[2:]
    here = os.path.dirname(os.path.abspath(__file__))
    crams = list(csv.DictReader(open(os.path.join(here, "crams.tsv"), encoding="utf-8"), delimiter="\t"))
    pins = list(csv.DictReader(open(os.path.join(here, "containers.tsv"), encoding="utf-8"), delimiter="\t"))
    expected = []
    for cr in crams:
        for k, r in enumerate(select(os.path.join(ddir, cr["file_name"] + ".crai")), 1):
            sid = f"{cr['cram']}{k:02d}_{CHROMS[r[0]]}_{r[1]}"
            expected.append((sid, cr["cram"], r))
    if not check:
        for sid, code, r in expected:
            print(sid, code, *r, sep="\t")
        return
    if len(expected) != len(pins):
        raise SystemExit(f"selection has {len(expected)} containers, containers.tsv {len(pins)}")
    for (sid, code, r), p in zip(expected, pins):
        got = (p["sample_id"], p["cram"], int(p["ref_id"]), int(p["ref_start"]), int(p["span"]), int(p["byte_offset"]))
        if got != (sid, code, r[0], r[1], r[2], r[3]):
            raise SystemExit(f"containers.tsv row {p['sample_id']} differs from the .crai selection {sid}")
        hdr = int(p["byte_length"]) - (r[4] + r[5])
        if not 15 <= hdr <= 64:
            raise SystemExit(f"{sid}: byte_length implies a {hdr}-byte container header")
    print(f"selection_check=ok containers={len(pins)}")


if __name__ == "__main__":
    main()
