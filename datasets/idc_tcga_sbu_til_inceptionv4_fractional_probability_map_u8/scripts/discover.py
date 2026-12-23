#!/usr/bin/env python3
"""Resolve and pin the TCGA-SBU-TIL-Maps Inception-V4 2022 FRACTIONAL objects.

Documents how `sources.tsv` was produced; download.sh never runs it.
Network I/O goes through curl (subprocess) so the ~/.curlrc proxy applies.

Steps:
 1. POST the population query (POPULATION_WHERE below) to the anonymous IDC v3
    /sql endpoint, paged by ORDER BY crdc_series_uuid LIMIT 5000 OFFSET k
    (the API caps responses at 5000 rows), and check that the paged total
    equals COUNT(*) = 7742 and that every row is CC BY 4.0, Explicit VR
    Little Endian, one instance, Segmentation Storage.
 2. Keep population ranks 0, 4, 8, ... (every 4th series in crdc_series_uuid
    order): 1936 series.
 3. For each kept series, ListObjectsV2 its prefix on the public idc-open-data
    bucket and pin the single <crdc_instance_uuid>.dcm key, its size and its
    plain-MD5 ETag.
 4. Range-GET the first 20 KiB of 64 evenly spaced pinned objects and run the
    full header regime check of til_seg.validate_header (FRACTIONAL,
    PROBABILITY, MaximumFractionalValue 255, 8-bit, one frame, PixelSpacing
    0.05 mm, Pixel Data length = Rows*Columns (+1 even pad) ending the object).

Usage: discover.py <output sources.tsv> [--population-json path]
"""
from __future__ import annotations

import argparse
import concurrent.futures
import csv
import json
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import til_seg as t  # noqa: E402

SQL_URL = "https://api.imaging.datacommons.cancer.gov/v3/sql"
S3 = "https://idc-open-data.s3.amazonaws.com"
POPULATION_WHERE = (
    "FROM seg_index s JOIN index i ON s.SeriesInstanceUID = i.SeriesInstanceUID "
    "WHERE i.analysis_result_id = 'tcga_sbu_til_maps' AND s.SegmentationType = 'FRACTIONAL' "
    "AND s.AlgorithmName = 'Stony Brook TIL Segmentation Inception-V4 2022' "
    "AND i.series_size_MB >= 0.032"
)
COLUMNS = ("i.crdc_series_uuid, i.SeriesInstanceUID, i.collection_id, i.PatientID, i.series_size_MB, "
           "i.license_short_name, i.TransferSyntaxUID, i.instanceCount, i.SOPClassUID, i.series_aws_url, "
           "i.source_DOI, i.series_revised_idc_version")
POPULATION = 7742
STRIDE = 4
HEADER_PROBES = 64


def curl(args: list[str], data: str | None = None) -> bytes:
    command = ["curl", "--fail", "--silent", "--show-error", "--location", "--retry", "5",
               "--retry-delay", "2", "--max-time", "120"] + args
    result = subprocess.run(command, input=data.encode() if data else None, capture_output=True, check=False)
    if result.returncode != 0:
        raise SystemExit(f"curl failed ({result.returncode}): {' '.join(args)} {result.stderr.decode()[:300]}")
    return result.stdout


def sql(query: str) -> dict:
    body = json.dumps({"sql": query})
    return json.loads(curl(["-X", "POST", "-H", "Content-Type: application/json", "--data-binary", "@-", SQL_URL], body))


def population() -> list[dict]:
    total = sql(f"SELECT COUNT(*) AS n {POPULATION_WHERE}")["rows"][0]["n"]
    if total != POPULATION:
        raise SystemExit(f"population count {total} != {POPULATION}")
    rows: list[dict] = []
    offset = 0
    while offset < total:
        page = sql(f"SELECT {COLUMNS} {POPULATION_WHERE} ORDER BY i.crdc_series_uuid LIMIT 5000 OFFSET {offset}")
        if page.get("truncated"):
            raise SystemExit("page unexpectedly truncated")
        rows.extend(page["rows"])
        offset += 5000
    uuids = [r["crdc_series_uuid"] for r in rows]
    if len(rows) != total or uuids != sorted(uuids) or len(set(uuids)) != total:
        raise SystemExit("paged population is not the ordered, unique population")
    for r in rows:
        if (r["license_short_name"] != "CC BY 4.0" or r["TransferSyntaxUID"] != t.TRANSFER_SYNTAX
                or r["instanceCount"] != 1 or r["SOPClassUID"] != t.SEG_SOP_CLASS
                or r["series_aws_url"] != f"s3://idc-open-data/{r['crdc_series_uuid']}/*"
                or r["source_DOI"] != "10.5281/zenodo.16966285"):
            raise SystemExit(f"population row drifted: {r}")
    return rows


def list_series(uuid: str) -> tuple[str, int, str]:
    xml = curl([f"{S3}/?list-type=2&prefix={uuid}/"]).decode()
    if "<IsTruncated>false</IsTruncated>" not in xml:
        raise SystemExit("unexpected truncated listing")
    entries = re.findall(r"<Key>([^<]+)</Key>.*?<ETag>&quot;([0-9a-f]{32})&quot;</ETag>.*?<Size>(\d+)</Size>", xml)
    if len(entries) != 1 or not entries[0][0].endswith(".dcm"):
        raise SystemExit(f"series {uuid}: expected exactly one .dcm object, got {entries}")
    key, md5, size = entries[0]
    return key, int(size), md5


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("output")
    parser.add_argument("--population-json")
    args = parser.parse_args()
    rows = population()
    if args.population_json:
        Path(args.population_json).write_text(json.dumps(rows, indent=0) + "\n", encoding="utf-8")
    kept = [(rank, r) for rank, r in enumerate(rows) if rank % STRIDE == 0]
    if len(kept) != t.EXPECTED_OBJECTS:
        raise SystemExit(f"kept {len(kept)} != {t.EXPECTED_OBJECTS}")
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
        listings = list(pool.map(lambda item: list_series(item[1]["crdc_series_uuid"]), kept))
    pins = []
    for ordinal, ((rank, r), (key, size, md5)) in enumerate(zip(kept, listings), start=1):
        if abs(size / 1e6 - r["series_size_MB"]) > 0.001:
            raise SystemExit(f"{key}: object size {size} disagrees with series_size_MB {r['series_size_MB']}")
        pins.append({
            "ordinal": ordinal,
            "rank_in_population": rank,
            "collection_id": r["collection_id"],
            "patient_id": r["PatientID"],
            "series_instance_uid": r["SeriesInstanceUID"],
            "crdc_series_uuid": r["crdc_series_uuid"],
            "s3_key": key,
            "file_size": size,
            "md5": md5,
            "series_size_mb": r["series_size_MB"],
        })
    probe_ordinals = sorted({1 + (i * (len(pins) - 1)) // (HEADER_PROBES - 1) for i in range(HEADER_PROBES)})

    def probe(ordinal: int) -> dict:
        pin = pins[ordinal - 1]
        prefix = curl(["-r", "0-20479", f"{S3}/{pin['s3_key']}"])
        p = t.parse(prefix)
        facts = t.validate_header(p, None, pin["series_instance_uid"])
        if facts["pixel_offset"] + facts["pixel_length"] != pin["file_size"]:
            raise SystemExit(f"ordinal {ordinal}: Pixel Data does not end the object")
        return {"ordinal": ordinal, "rows": facts["rows"], "cols": facts["cols"]}

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        probes = list(pool.map(probe, probe_ordinals))
    with open(args.output, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=t.PIN_COLUMNS, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(pins)
    total = sum(p["file_size"] for p in pins)
    print(json.dumps({"pinned": len(pins), "total_bytes": total,
                      "collections": len({p["collection_id"] for p in pins}),
                      "patients": len({p["patient_id"] for p in pins}),
                      "header_probes": len(probes),
                      "probe_values": sorted(p["rows"] * p["cols"] for p in probes)}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
