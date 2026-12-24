#!/usr/bin/env python3
"""Build little-endian uint16 NISP samples from local Neotoma pollen payloads.

One sample per Neotoma 'pollen' dataset (one collection unit's count table):
every datum of samples[] (served order) x datum[] (served order) with
units == 'NISP', element in {pollen, spore, pollen/spore},
ecologicalgroup != 'LABO' and value not null. A dataset is skipped (and
counted) when any kept value is not an integer in 0..65535, or when fewer than
1,000 values are kept. Served order is preserved exactly (no re-sorting).
Datasets whose emitted value sequence is identical to that of a lower
datasetid (re-uploads of the same count table) are skipped and logged.
"""
import argparse
import gzip
import hashlib
import json
import shutil
import struct
import sys
from pathlib import Path

DATASET_ID = "neotoma_fossil_pollen_spore_count_nisp_u16"
SERIES_ID = "pollen_spore_nisp_u16"
ELEMENTS = {"pollen", "spore", "pollen/spore"}
MIN_VALUES = 1000
MAX_U16 = 65535


def read_pin(path: Path) -> list[int]:
    ids = []
    with path.open(encoding="utf-8") as handle:
        next(handle)
        for line in handle:
            if line.strip():
                ids.append(int(line.split("\t", 1)[0]))
    return ids


def extract(dataset: dict) -> tuple[list[int] | None, str, int]:
    """Return (values, skip_reason, level_count)."""
    values: list[int] = []
    levels = 0
    for sample in dataset["samples"]:
        level_kept = 0
        for datum in sample.get("datum") or []:
            if datum.get("units") != "NISP":
                continue
            if datum.get("element") not in ELEMENTS:
                continue
            if datum.get("ecologicalgroup") == "LABO":
                continue
            value = datum.get("value")
            if value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return None, "non_numeric_value", 0
            if isinstance(value, float):
                if not value.is_integer():
                    return None, "non_integer_value", 0
                value = int(value)
            if value < 0 or value > MAX_U16:
                return None, "out_of_u16_range", 0
            values.append(value)
            level_kept += 1
        if level_kept:
            levels += 1
    if len(values) < MIN_VALUES:
        return None, "below_1000_values", 0
    return values, "", levels


def tsv_clean(text) -> str:
    return " ".join(str(text if text is not None else "").split())


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", required=True)
    parser.add_argument("--pin", required=True)
    args = parser.parse_args()
    root = Path(args.data_root)
    json_dir = root / "downloads" / DATASET_ID / "json"
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_dir = root / "index" / DATASET_ID
    filtered_dir = root / "filtered" / DATASET_ID
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)

    pinned = read_pin(Path(args.pin))
    stats = {"pinned": len(pinned), "absent_locally": 0, "parsed": 0, "emitted": 0, "skipped": {}}
    rows = []
    attribution = []
    skipped = []
    total_values = 0
    gt255 = 0
    zeros = 0
    first_by_digest: dict[str, int] = {}
    for datasetid in sorted(pinned):
        gz_path = json_dir / f"{datasetid}.json.gz"
        sha_path = json_dir / f"{datasetid}.sha256"
        if not gz_path.is_file() or not sha_path.is_file():
            stats["absent_locally"] += 1
            continue
        body = gzip.decompress(gz_path.read_bytes())
        json_sha = hashlib.sha256(body).hexdigest()
        if json_sha != sha_path.read_text().strip():
            sys.exit(f"sha256 mismatch for datasetid {datasetid}; re-run download.sh")
        doc = json.loads(body)
        if doc.get("status") != "success":
            sys.exit(f"datasetid {datasetid}: status {doc.get('status')!r}")
        site = doc["data"][0]["site"]
        unit = site["collectionunit"]
        dataset = unit["dataset"]
        if dataset["datasetid"] != datasetid or dataset["datasettype"] != "pollen":
            sys.exit(f"datasetid {datasetid}: payload identity mismatch")
        stats["parsed"] += 1
        values, reason, levels = extract(dataset)
        if values is None:
            stats["skipped"][reason] = stats["skipped"].get(reason, 0) + 1
            skipped.append((datasetid, reason))
            continue
        payload = struct.pack(f"<{len(values)}H", *values)
        digest = hashlib.sha256(payload).hexdigest()
        if digest in first_by_digest:
            # Same count table uploaded under another datasetid (re-upload or
            # constituent-database copy): keep the lowest datasetid only.
            reason = f"duplicate_content_of_{first_by_digest[digest]}"
            stats["skipped"]["duplicate_content"] = stats["skipped"].get("duplicate_content", 0) + 1
            skipped.append((datasetid, reason))
            continue
        first_by_digest[digest] = datasetid
        name =f"neotoma_dataset_{datasetid}.u16le.bin"
        (out_dir / name).write_bytes(payload)
        stats["emitted"] += 1
        total_values += len(values)
        gt255 += sum(1 for v in values if v > 255)
        zeros += values.count(0)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "min": min(values),
            "max": max(values),
            "sha256": digest,
            "neotoma_datasetid": datasetid,
            "neotoma_database": dataset.get("database"),
            "levels_with_values": levels,
            "source_json_sha256": json_sha,
        })
        pis = "; ".join(tsv_clean(pi.get("contactname")) for pi in dataset.get("datasetpi") or [] if isinstance(pi, dict))
        dois = "; ".join(tsv_clean(doi) for doi in dataset.get("doi") or [])
        attribution.append((datasetid, tsv_clean(dataset.get("database")), pis, dois,
                            tsv_clean(site.get("sitename")), tsv_clean(unit.get("handle")), json_sha))

    if not rows:
        sys.exit("no samples emitted")
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    with (filtered_dir / "attribution.tsv").open("w", encoding="utf-8") as handle:
        handle.write("datasetid\tconstituent_database\tdataset_pi\tdataset_doi\tsitename\tcollectionunit_handle\tsource_json_sha256\n")
        for record in attribution:
            handle.write("\t".join(str(field) for field in record) + "\n")
    with (filtered_dir / "skipped.tsv").open("w", encoding="utf-8") as handle:
        handle.write("datasetid\treason\n")
        for datasetid, reason in skipped:
            handle.write(f"{datasetid}\t{reason}\n")
    counts = sorted(row["value_count"] for row in rows)
    stats.update({
        "total_values": total_values,
        "total_bytes": 2 * total_values,
        "median_values": counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2,
        "min_sample_values": counts[0],
        "max_sample_values": counts[-1],
        "values_gt_255": gt255,
        "zero_values": zeros,
        "global_max": max(row["max"] for row in rows),
    })
    (filtered_dir / "build_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n")
    print(json.dumps(stats, sort_keys=True))


if __name__ == "__main__":
    main()
