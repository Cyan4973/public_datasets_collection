#!/usr/bin/env python3
"""Resolve pinned_series.tsv from the NBIA getSeries listing.

Input: getSeries?Collection=Pancreatic-CT-CBCT-SEG&Modality=RTSTRUCT (JSON).
Keeps every series (the whole RTSTRUCT population of the collection) after
checking that each is one MIM Software RTSTRUCT object under CC BY 4.0. Rows
are sorted by SeriesInstanceUID string. PatientID / PatientName are
deliberately not copied; StudyInstanceUID (one study per patient in this
collection) is kept to group fractions of the same patient.

--known-sha optionally supplies "series_uid<TAB>dicom_sha256" lines (DICOM
payload checksums observed from fetched getImage ZIPs; ZIP checksums are not
stable because NBIA rebuilds the ZIP with fresh timestamps on every request).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

EXPECTED_SERIES = 130
COLUMNS = ["ordinal", "study_instance_uid", "series_instance_uid", "file_size", "software_versions",
           "series_description", "dicom_sha256"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--listing", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--known-sha", default="")
    args = ap.parse_args()
    rows = json.loads(Path(args.listing).read_text(encoding="utf-8"))
    if not isinstance(rows, list):
        raise SystemExit("listing is not a JSON array")
    known: dict[str, str] = {}
    if args.known_sha:
        for line in Path(args.known_sha).read_text(encoding="utf-8").splitlines():
            if line.strip():
                uid, sha = line.split("\t")
                known[uid] = sha
    keep = []
    for row in rows:
        checks = {
            "Collection": "Pancreatic-CT-CBCT-SEG",
            "Modality": "RTSTRUCT",
            "Manufacturer": "MIM Software Inc.",
            "ManufacturerModelName": "MIM",
            "ImageCount": 1,
            "LicenseURI": "https://creativecommons.org/licenses/by/4.0/",
            "CollectionURI": "https://doi.org/10.7937/TCIA.ESHQ-4D90",
        }
        for key, value in checks.items():
            if row.get(key) != value:
                raise SystemExit(f"{row.get('SeriesInstanceUID')}: {key}={row.get(key)!r}, expected {value!r}")
        if row.get("SoftwareVersions") not in ("6.9.7", "7.1.6"):
            raise SystemExit(f"unexpected MIM version {row.get('SoftwareVersions')!r}")
        if "\t" in row.get("SeriesDescription", "") or not row.get("SeriesDescription"):
            raise SystemExit(f"bad SeriesDescription {row.get('SeriesDescription')!r}")
        keep.append(row)
    keep.sort(key=lambda r: r["SeriesInstanceUID"])
    if len(keep) != EXPECTED_SERIES or len({r["SeriesInstanceUID"] for r in keep}) != EXPECTED_SERIES:
        raise SystemExit(f"expected {EXPECTED_SERIES} unique series, found {len(keep)}")
    unknown = set(known) - {r["SeriesInstanceUID"] for r in keep}
    if unknown:
        raise SystemExit(f"known-sha UIDs not in listing: {sorted(unknown)[:3]}")
    lines = ["\t".join(COLUMNS)]
    for i, r in enumerate(keep, 1):
        lines.append("\t".join([f"{i:03d}", r["StudyInstanceUID"], r["SeriesInstanceUID"],
                                str(int(r["FileSize"])), r["SoftwareVersions"], r["SeriesDescription"],
                                known.get(r["SeriesInstanceUID"], "")]))
    Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    total = sum(int(r["FileSize"]) for r in keep)
    print(f"pinned series={len(keep)} dicom_bytes={total} studies={len({r['StudyInstanceUID'] for r in keep})} "
          f"sha_pinned={sum(1 for r in keep if r['SeriesInstanceUID'] in known)}")


if __name__ == "__main__":
    main()
