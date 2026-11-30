#!/usr/bin/env python3
"""Resolve pinned_series.tsv from the NBIA getSeries listing.

Input: getSeries?Collection=Vestibular-Schwannoma-SEG&Modality=RTSTRUCT (JSON).
Keeps every series (the whole collection population) after checking that each
is one Elekta GammaPlan RTSTRUCT object under CC BY 4.0. Rows are sorted by
SeriesInstanceUID string. PatientID / PatientName are deliberately not copied.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

EXPECTED_SERIES = 484
COLUMNS = ["ordinal", "study_instance_uid", "series_instance_uid", "file_size", "software_versions"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--listing", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    rows = json.loads(Path(args.listing).read_text(encoding="utf-8"))
    if not isinstance(rows, list):
        raise SystemExit("listing is not a JSON array")
    keep = []
    for row in rows:
        checks = {
            "Collection": "Vestibular-Schwannoma-SEG",
            "Modality": "RTSTRUCT",
            "Manufacturer": "Elekta",
            "ManufacturerModelName": "GammaPlan",
            "ImageCount": 1,
            "LicenseURI": "https://creativecommons.org/licenses/by/4.0/",
            "CollectionURI": "https://doi.org/10.7937/TCIA.9YTJ-5Q73",
        }
        for key, value in checks.items():
            if row.get(key) != value:
                raise SystemExit(f"{row.get('SeriesInstanceUID')}: {key}={row.get(key)!r}, expected {value!r}")
        if row.get("SoftwareVersions") not in ("10.2.1", "11.1.1"):
            raise SystemExit(f"unexpected GammaPlan version {row.get('SoftwareVersions')!r}")
        keep.append(row)
    keep.sort(key=lambda r: r["SeriesInstanceUID"])
    if len(keep) != EXPECTED_SERIES or len({r["SeriesInstanceUID"] for r in keep}) != EXPECTED_SERIES:
        raise SystemExit(f"expected {EXPECTED_SERIES} unique series, found {len(keep)}")
    lines = ["\t".join(COLUMNS)]
    for i, r in enumerate(keep, 1):
        lines.append("\t".join([f"{i:03d}", r["StudyInstanceUID"], r["SeriesInstanceUID"],
                                str(int(r["FileSize"])), r["SoftwareVersions"]]))
    Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    total = sum(int(r["FileSize"]) for r in keep)
    print(f"pinned series={len(keep)} dicom_bytes={total} studies={len({r['StudyInstanceUID'] for r in keep})}")


if __name__ == "__main__":
    main()
