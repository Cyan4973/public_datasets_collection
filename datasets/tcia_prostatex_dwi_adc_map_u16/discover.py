#!/usr/bin/env python3
"""Select the pinned PROSTATEx ADC series from the NBIA collection listing.

Input: the JSON array returned by
  https://services.cancerimagingarchive.net/nbia-api/services/v1/getSeries?Collection=PROSTATEx
Output: pinned_series.tsv (one row per patient) plus a JSON selection report.

Rule (documented in README.md / manifest.toml):
  * Collection PROSTATEx, Modality MR, Manufacturer SIEMENS, model Skyra,
    SoftwareVersions 'syngo MR D11', ProtocolName 'ep2d_diff_tra',
    SeriesDescription exactly 'ep2d_diff_tra_DYNDIST_ADC' or
    'ep2d_diff_tra_DYNDIST_MIX_ADC', CC BY 3.0 license row.
  * one series per PatientID: lowest SeriesNumber, tie-break smallest
    SeriesInstanceUID (string order).
  * patients ordered by PatientID.
Every other ADC-named series (TrioTim protocols, Noise0 variants, ADC_S3_*,
MDDW-12dir, b1400, ...) is excluded and counted in the report.
"""
from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

KEEP_DESCRIPTIONS = ("ep2d_diff_tra_DYNDIST_ADC", "ep2d_diff_tra_DYNDIST_MIX_ADC")
LICENSE_URI = "http://creativecommons.org/licenses/by/3.0/"
COLUMNS = [
    "ordinal",
    "patient_id",
    "study_instance_uid",
    "series_instance_uid",
    "series_number",
    "series_description",
    "image_count",
    "file_size",
]


def eligible(row: dict) -> bool:
    return (
        row.get("Collection") == "PROSTATEx"
        and row.get("Modality") == "MR"
        and row.get("Manufacturer") == "SIEMENS"
        and row.get("ManufacturerModelName") == "Skyra"
        and row.get("SoftwareVersions") == "syngo MR D11"
        and row.get("ProtocolName") == "ep2d_diff_tra"
        and row.get("SeriesDescription") in KEEP_DESCRIPTIONS
        and row.get("LicenseURI") == LICENSE_URI
    )


def main() -> int:
    if len(sys.argv) != 4:
        print("usage: discover.py <getSeries.json> <out pinned_series.tsv> <out report.json>", file=sys.stderr)
        return 2
    rows = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    if not isinstance(rows, list) or not rows:
        raise SystemExit("listing is not a non-empty JSON array")
    adc = [r for r in rows if "ADC" in str(r.get("SeriesDescription", ""))]
    keep = [r for r in adc if eligible(r)]
    excluded = collections.Counter(
        f"{r.get('SeriesDescription')} | {r.get('ManufacturerModelName')}" for r in adc if not eligible(r)
    )
    by_patient: dict[str, list[dict]] = collections.defaultdict(list)
    for r in keep:
        by_patient[r["PatientID"]].append(r)
    chosen = []
    duplicates = {}
    for patient in sorted(by_patient):
        cands = sorted(by_patient[patient], key=lambda r: (int(r["SeriesNumber"]), r["SeriesInstanceUID"]))
        chosen.append(cands[0])
        if len(cands) > 1:
            duplicates[patient] = [c["SeriesInstanceUID"] for c in cands[1:]]
    with open(sys.argv[2], "w", encoding="utf-8", newline="") as out:
        out.write("\t".join(COLUMNS) + "\n")
        for i, r in enumerate(chosen, 1):
            vals = [
                str(i),
                r["PatientID"],
                r["StudyInstanceUID"],
                r["SeriesInstanceUID"],
                str(int(r["SeriesNumber"])),
                r["SeriesDescription"],
                str(int(r["ImageCount"])),
                str(int(r["FileSize"])),
            ]
            if any("\t" in v or "\n" in v for v in vals):
                raise SystemExit("tab/newline in a metadata value")
            out.write("\t".join(vals) + "\n")
    report = {
        "listing_series": len(rows),
        "listing_patients": len({r.get("PatientID") for r in rows}),
        "adc_named_series": len(adc),
        "adc_named_patients": len({r.get("PatientID") for r in adc}),
        "eligible_series": len(keep),
        "eligible_by_description": dict(collections.Counter(r["SeriesDescription"] for r in keep)),
        "pinned_series": len(chosen),
        "pinned_by_description": dict(collections.Counter(r["SeriesDescription"] for r in chosen)),
        "pinned_image_count": dict(sorted(collections.Counter(int(r["ImageCount"]) for r in chosen).items())),
        "pinned_total_file_size": sum(int(r["FileSize"]) for r in chosen),
        "pinned_total_slices": sum(int(r["ImageCount"]) for r in chosen),
        "dropped_same_patient_duplicates": duplicates,
        "excluded_adc_series": dict(excluded.most_common()),
    }
    Path(sys.argv[3]).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
