#!/usr/bin/env python3
"""Deterministic file selection for hf_m4raw_lowfield_gre_brain_kspace_f32.

Rule (applied to the pinned metadata/acquisitions.tsv and file_inventory.tsv):
  1. rows with sequence == GRE and repetition == 1 (one acquisition per
     participant; repetition 2 is a repeat scan of the same subject), kept in
     acquisitions.tsv order (183 rows);
  2. keep the phase-corrected regime only: bytes > 12,800,000.  The upstream
     README states that scanner k-space was "corrected for image off-centering
     by phase modulation"; files with a non-zero correction carry rotated,
     full-mantissa float32 values and are 13.0-14.2 MB, files without one hold
     exact small-integer ADC counts and are 12.2-12.6 MB (85 vs 98 GRE01
     files, empty gap 12.61-13.06 MB).  The size is only the pre-download
     proxy; build.py and verify.py check the regime on content and fail if a
     selected file is integer-valued;
  3. take the first 24 (24 x 37,748,736 decoded bytes = 905,969,664 <= 1 GB).

`python3 selection.py ACQ_TSV INV_TSV` prints the selection as sources.tsv.
"""
from __future__ import annotations

import csv
import sys

SEQUENCE = "GRE"
REPETITION = "1"
MIN_BYTES_EXCLUSIVE = 12_800_000
COUNT = 24
HEADER = ["scan_id", "relative_path", "bytes", "sha256", "source_crc32"]
EXPECTED = {"slices": "18", "coils": "4", "frequency_encode": "256", "phase_encode": "256",
            "kspace_dtype": "complex64", "acquired_pe_lines": "256",
            "native_axis_order": "slice,coil,FE,PE", "acquisition": "AXGRE"}


def load_inventory(path: str) -> dict[str, tuple[int, str]]:
    inv: dict[str, tuple[int, str]] = {}
    with open(path, newline="") as fh:
        reader = csv.reader(fh, delimiter="\t")
        if next(reader) != ["relative_path", "bytes", "sha256"]:
            raise SystemExit("file_inventory.tsv header changed")
        for row in reader:
            inv[row[0]] = (int(row[1]), row[2])
    return inv


def select(acq_path: str, inv_path: str) -> list[list[str]]:
    inv = load_inventory(inv_path)
    with open(acq_path, newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    gre = [r for r in rows if r["sequence"] == SEQUENCE and r["repetition"] == REPETITION]
    if len(gre) != 183:
        raise SystemExit(f"expected 183 GRE repetition-1 rows, got {len(gre)}")
    out: list[list[str]] = []
    for r in gre:
        if int(r["bytes"]) <= MIN_BYTES_EXCLUSIVE:
            continue
        for k, v in EXPECTED.items():
            if r[k] != v:
                raise SystemExit(f"{r['relative_path']}: {k}={r[k]!r}, expected {v!r}")
        path = r["relative_path"]
        if path not in inv:
            raise SystemExit(f"{path} missing from file_inventory.tsv")
        size, sha = inv[path]
        if size != int(r["bytes"]):
            raise SystemExit(f"{path}: inventory size {size} != acquisitions size {r['bytes']}")
        if path != f"multicoil_gre/{r['scan_id']}_GRE01.h5":
            raise SystemExit(f"unexpected path {path}")
        out.append([r["scan_id"], path, str(size), sha, r["source_crc32"]])
        if len(out) == COUNT:
            break
    if len(out) != COUNT:
        raise SystemExit(f"only {len(out)} files selected")
    return out


def main() -> int:
    if len(sys.argv) != 3:
        raise SystemExit("usage: selection.py ACQ_TSV INV_TSV")
    w = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
    w.writerow(HEADER)
    for row in select(sys.argv[1], sys.argv[2]):
        w.writerow(row)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
