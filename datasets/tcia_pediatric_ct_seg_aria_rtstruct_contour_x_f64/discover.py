#!/usr/bin/env python3
"""Resolve pinned_series.tsv from the NBIA getSeries listing.

Input: getSeries?Collection=Pediatric-CT-SEG&Modality=RTSTRUCT (JSON, 359 rows
on 2026-12-22). Every row is checked to be one Varian ARIA RTM 4.2.7.0
RTSTRUCT object under CC BY 4.0, one per patient. The rows are sorted by
SeriesInstanceUID string and every STRIDE-th row is kept starting at rank 0
(ranks 0, 9, ..., 351 -> 40 series). The rule does not look at FileSize or any
content property. PatientID / PatientName are deliberately not copied.

The dicom_sha256 column is left empty here; it is filled from the first
validated download (the DICOM member of a getImage ZIP is byte-stable, the ZIP
container is not) and enforced by download.sh/build when present.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

EXPECTED_ROWS = 359
STRIDE = 9
EXPECTED_SERIES = 40
COLUMNS = ["ordinal", "rank", "study_instance_uid", "series_instance_uid", "file_size", "dicom_sha256"]
CHECKS = {
    "Collection": "Pediatric-CT-SEG",
    "Modality": "RTSTRUCT",
    "Manufacturer": "Varian Medical Systems",
    "ManufacturerModelName": "ARIA RTM",
    "SoftwareVersions": "4.2.7.0",
    "ImageCount": 1,
    "LicenseURI": "https://creativecommons.org/licenses/by/4.0/",
    "CollectionURI": "https://doi.org/10.7937/tcia.x0h0-1706",
}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--listing", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    rows = json.loads(Path(args.listing).read_text(encoding="utf-8"))
    if not isinstance(rows, list):
        raise SystemExit("listing is not a JSON array")
    for row in rows:
        for key, value in CHECKS.items():
            if row.get(key) != value:
                raise SystemExit(f"{row.get('SeriesInstanceUID')}: {key}={row.get(key)!r}, expected {value!r}")
        if "Attribution 4.0" not in str(row.get("LicenseName", "")):
            raise SystemExit(f"{row.get('SeriesInstanceUID')}: unexpected LicenseName")
    if len(rows) != EXPECTED_ROWS:
        raise SystemExit(f"expected {EXPECTED_ROWS} rows, found {len(rows)}")
    if len({r["SeriesInstanceUID"] for r in rows}) != len(rows) or len({r["PatientID"] for r in rows}) != len(rows):
        raise SystemExit("series or patients are not one-to-one")
    rows.sort(key=lambda r: r["SeriesInstanceUID"])
    keep = [(rank, r) for rank, r in enumerate(rows) if rank % STRIDE == 0]
    if len(keep) != EXPECTED_SERIES:
        raise SystemExit(f"expected {EXPECTED_SERIES} selected series, found {len(keep)}")
    lines = ["\t".join(COLUMNS)]
    for i, (rank, r) in enumerate(keep, 1):
        lines.append("\t".join([f"{i:03d}", str(rank), r["StudyInstanceUID"], r["SeriesInstanceUID"],
                                str(int(r["FileSize"])), ""]))
    Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    total = sum(int(r["FileSize"]) for _rank, r in keep)
    print(f"pinned series={len(keep)} of {len(rows)} dicom_bytes={total}")


if __name__ == "__main__":
    main()
