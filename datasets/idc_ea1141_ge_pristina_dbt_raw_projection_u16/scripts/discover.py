#!/usr/bin/env python3
"""Resolve and pin the 56 EA1141 GE Senographe Pristina 3D_PROJ projections.

Documents how `pinned_projections.tsv` was produced; download.sh never runs it.
Network I/O goes through curl (subprocess) so the ~/.curlrc proxy applies.

Steps:
 1. POST one read-only DuckDB query to the IDC v3 /sql endpoint for every
    ea1141 series with ManufacturerModelName='Senographe Pristina' and
    SeriesDescription='3D_PROJ' (177 series, 35 patients, 9 instances each,
    all CC BY 4.0).
 2. Order patients by sha256("<dataset_id>:patient:<PatientID>") and each
    patient's series by sha256("<dataset_id>:series:<SeriesInstanceUID>").
 3. For a series under consideration, list its prefix on the public
    idc-open-data bucket (key, size, MD5 ETag) and range-GET the first 8 KiB
    of each of its 9 instances; every header must pass the regime checks of
    dbt_dicom.validate_header and Pixel Data must end the object.
    A candidate projection is eligible only if its estimated ceiling share
    (pixels == 16383, from 10 complete rows 142 + 285*i, i = 0..9, fetched
    by byte range) is <= MAX_SAMPLED_CEILING = 0.70. 16383 is both the
    shutter/collimator fill and saturated direct exposure; the rule keeps a
    >= 0.10 margin under the build's fatal 0.80 fill limit.
 4. Round 1 (35 picks): for every patient, the first eligible series; take
    its central projection (smallest |DetectorSecondaryAngle|).
 5. Round 2 (21 picks): for the first 21 patients in patient order, the next
    eligible series in series order, preferring a different ImageLaterality
    AND ViewPosition than the round-1 series, then a different laterality,
    then any; take its extreme projection (largest |DetectorSecondaryAngle|).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dbt_dicom as d  # noqa: E402

SQL_URL = "https://api.imaging.datacommons.cancer.gov/v3/sql"
S3 = "https://idc-open-data.s3.amazonaws.com"
SQL = (
    "SELECT PatientID, StudyInstanceUID, SeriesInstanceUID, SeriesNumber, instanceCount, "
    "crdc_series_uuid, series_aws_url, series_size_MB, license_short_name, source_DOI, "
    "TransferSyntaxUID, PhotometricInterpretation, series_revised_idc_version "
    "FROM index WHERE collection_id='ea1141' AND ManufacturerModelName='Senographe Pristina' "
    "AND SeriesDescription='3D_PROJ' ORDER BY PatientID, SeriesInstanceUID"
)
ROUND1 = 35
ROUND2 = 21
MAX_SAMPLED_CEILING = 0.70
SAMPLE_ROWS = [142 + 285 * i for i in range(10)]


def curl(args: list[str], data: str | None = None) -> bytes:
    command = ["curl", "--fail", "--silent", "--show-error", "--location", "--retry", "5",
               "--retry-delay", "2", "--max-time", "120"] + args
    result = subprocess.run(command, input=data.encode() if data else None, capture_output=True, check=False)
    if result.returncode != 0:
        raise SystemExit(f"curl failed ({result.returncode}): {' '.join(args)} {result.stderr.decode()[:300]}")
    return result.stdout


def query_series() -> list[dict]:
    body = json.dumps({"sql": SQL})
    payload = json.loads(curl(["-X", "POST", "-H", "Content-Type: application/json", "--data-binary", "@-", SQL_URL], body))
    rows = payload["rows"]
    if payload.get("truncated") or len(rows) != 177:
        raise SystemExit(f"unexpected series count {len(rows)}")
    for row in rows:
        if row["instanceCount"] != 9 or row["license_short_name"] != "CC BY 4.0" or row["source_DOI"] != "10.7937/2bas-hr33":
            raise SystemExit(f"series metadata drifted: {row['SeriesInstanceUID']}")
        if row["TransferSyntaxUID"] != d.TRANSFER_SYNTAX or row["PhotometricInterpretation"] != "MONOCHROME1":
            raise SystemExit(f"series pixel metadata drifted: {row['SeriesInstanceUID']}")
        if row["series_aws_url"] != f"s3://idc-open-data/{row['crdc_series_uuid']}/*":
            raise SystemExit("series_aws_url layout changed")
    return rows


def key_hash(kind: str, value: str) -> str:
    return hashlib.sha256(f"{d.DATASET_ID}:{kind}:{value}".encode()).hexdigest()


def list_series(uuid: str) -> list[tuple[str, int, str]]:
    xml = curl([f"{S3}/?list-type=2&prefix={uuid}/"]).decode()
    if "<IsTruncated>false</IsTruncated>" not in xml:
        raise SystemExit("unexpected truncated listing")
    entries = re.findall(r"<Key>([^<]+\.dcm)</Key>.*?<ETag>&quot;([0-9a-f]{32})&quot;</ETag><Size>(\d+)</Size>", xml)
    return [(key, int(size), md5) for key, md5, size in entries]


def evaluate(series: dict, cache: dict) -> list[dict] | None:
    uid = series["SeriesInstanceUID"]
    if uid in cache:
        return cache[uid]
    entries = list_series(series["crdc_series_uuid"])
    if len(entries) != 9:
        print(f"skip series {uid}: {len(entries)} objects", file=sys.stderr)
        cache[uid] = None
        return None
    instances = []
    for key, size, md5 in entries:
        prefix = curl(["-r", "0-8191", f"{S3}/{key}"])
        try:
            top = d.parse_header(prefix)
            facts = d.validate_header(top, None, None)
        except d.DicomError as exc:
            print(f"skip series {uid}: {key}: {exc}", file=sys.stderr)
            cache[uid] = None
            return None
        if facts["pixel_value_offset"] + d.PIXEL_BYTES != size:
            print(f"skip series {uid}: Pixel Data does not end {key}", file=sys.stderr)
            cache[uid] = None
            return None
        if facts["series_instance_uid"] != uid or facts["patient_id"] != series["PatientID"] \
                or facts["study_instance_uid"] != series["StudyInstanceUID"]:
            raise SystemExit(f"identity mismatch in {key}")
        header_bytes = facts["pixel_value_offset"]
        facts.update({
            "s3_key": key,
            "file_size": size,
            "md5": md5,
            "header_bytes": header_bytes,
            "header_sha256": hashlib.sha256(prefix[:header_bytes]).hexdigest(),
            "crdc_series_uuid": series["crdc_series_uuid"],
        })
        instances.append(facts)
    if sorted(int(item["instance_number"]) for item in instances) != list(range(1, 10)):
        print(f"skip series {uid}: instance numbers not 1..9", file=sys.stderr)
        cache[uid] = None
        return None
    if len({item["detector_secondary_angle"] for item in instances}) != 9:
        print(f"skip series {uid}: repeated angles", file=sys.stderr)
        cache[uid] = None
        return None
    cache[uid] = instances
    return instances


def sampled_ceiling_share(instance: dict) -> float:
    ceiling = total = 0
    row_bytes = d.COLUMNS * 2
    for row in SAMPLE_ROWS:
        start = instance["header_bytes"] + row * row_bytes
        raw = curl(["-r", f"{start}-{start + row_bytes - 1}", f"{S3}/{instance['s3_key']}"])
        if len(raw) != row_bytes:
            raise SystemExit(f"short row range for {instance['s3_key']}")
        values = d.array("H")
        values.frombytes(raw)
        if sys.byteorder != "little":
            values.byteswap()
        ceiling += values.count(d.MAX_STORED_VALUE)
        total += len(values)
    return ceiling / total


def eligible(instance: dict, uid: str) -> bool:
    if "sampled_ceiling_share" not in instance:
        instance["sampled_ceiling_share"] = f"{sampled_ceiling_share(instance):.4f}"
    if float(instance["sampled_ceiling_share"]) > MAX_SAMPLED_CEILING:
        print(f"skip series {uid}: instance {instance['instance_number']} sampled ceiling share "
              f"{instance['sampled_ceiling_share']}", file=sys.stderr)
        return False
    return True


def pick_instance(instances: list[dict], pick: str) -> dict:
    if pick == "central":
        return min(instances, key=lambda item: (abs(float(item["detector_secondary_angle"])), int(item["instance_number"])))
    return max(instances, key=lambda item: (abs(float(item["detector_secondary_angle"])), -int(item["instance_number"])))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--log", type=Path, required=True)
    args = parser.parse_args()

    rows = query_series()
    by_patient: dict[str, list[dict]] = {}
    for row in rows:
        by_patient.setdefault(row["PatientID"], []).append(row)
    if len(by_patient) != 35:
        raise SystemExit(f"expected 35 patients, found {len(by_patient)}")
    patients = sorted(by_patient, key=lambda pid: key_hash("patient", pid))
    for pid in patients:
        by_patient[pid].sort(key=lambda row: key_hash("series", row["SeriesInstanceUID"]))

    cache: dict = {}
    picks: list[dict] = []
    used: dict[str, dict] = {}
    for pid in patients:
        for series in by_patient[pid]:
            instances = evaluate(series, cache)
            if not instances:
                continue
            chosen = pick_instance(instances, "central")
            if not eligible(chosen, series["SeriesInstanceUID"]):
                continue
            picks.append({"round": 1, "pick": "central", **chosen})
            used[pid] = chosen
            break
        else:
            raise SystemExit(f"no eligible round-1 series for {pid}")
    for pid in patients[:ROUND2]:
        first = used[pid]
        remaining = [row for row in by_patient[pid] if row["SeriesInstanceUID"] != first["series_instance_uid"]]
        chosen = None
        for preference in ("lat_and_view", "lat", "any"):
            for series in remaining:
                instances = evaluate(series, cache)
                if not instances:
                    continue
                candidate = pick_instance(instances, "extreme")
                lat_ok = candidate["image_laterality"] != first["image_laterality"]
                view_ok = candidate["view_position"] != first["view_position"]
                if preference == "lat_and_view" and not (lat_ok and view_ok):
                    continue
                if preference == "lat" and not lat_ok:
                    continue
                if not eligible(candidate, series["SeriesInstanceUID"]):
                    continue
                chosen = candidate
                break
            if chosen:
                break
        if chosen is None:
            raise SystemExit(f"no eligible round-2 series for {pid}")
        picks.append({"round": 2, "pick": "extreme", **chosen})

    if len(picks) != ROUND1 + ROUND2 or len({p["series_instance_uid"] for p in picks}) != len(picks):
        raise SystemExit("selection is not 56 projections from distinct series")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=d.PIN_COLUMNS, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        for ordinal, pick in enumerate(picks, start=1):
            writer.writerow({"ordinal": ordinal, **{key: pick[key] for key in d.PIN_COLUMNS if key != "ordinal"}})
    args.log.parent.mkdir(parents=True, exist_ok=True)
    args.log.write_text(json.dumps({
        "series_rows": rows,
        "evaluated": {uid: inst for uid, inst in cache.items()},
    }, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"pinned={len(picks)} patients={len({p['patient_id'] for p in picks})} evaluated_series={len(cache)} "
          f"bytes={sum(int(p['file_size']) for p in picks)}")


if __name__ == "__main__":
    main()
