#!/usr/bin/env python3
"""Independently re-derive and check the Neotoma NISP uint16 samples.

Re-reads every locally stored pinned payload, re-applies the selection rule
(written separately from build_nisp.py), and checks that the emitted sample
set, bytes, index fields and manifest totals all agree. Rejects constant,
all-zero, duplicate or below-floor outputs.
"""
import argparse
import array
import gzip
import hashlib
import json
import sys
import tomllib
from pathlib import Path

DATASET_ID = "neotoma_fossil_pollen_spore_count_nisp_u16"
SERIES_ID = "pollen_spore_nisp_u16"


def fail(message: str) -> None:
    sys.exit(f"VERIFY FAILED: {message}")


def keep(datum: dict) -> bool:
    return (
        datum.get("units") == "NISP"
        and datum.get("element") in ("pollen", "spore", "pollen/spore")
        and datum.get("ecologicalgroup") != "LABO"
        and datum.get("value") is not None
    )


def rederive(dataset: dict):
    raw = [d["value"] for s in dataset["samples"] for d in (s.get("datum") or []) if keep(d)]
    for value in raw:
        if type(value) is bool or type(value) not in (int, float):
            return None
        if type(value) is float and not value.is_integer():
            return None
        if not 0 <= value <= 0xFFFF:
            return None
    if len(raw) < 1000:
        return None
    return [int(v) for v in raw]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", required=True)
    parser.add_argument("--pin", required=True)
    parser.add_argument("--manifest", required=True)
    args = parser.parse_args()
    root = Path(args.data_root)
    json_dir = root / "downloads" / DATASET_ID / "json"

    with open(args.pin, encoding="utf-8") as handle:
        pinned = [int(line.split("\t")[0]) for line in handle.readlines()[1:] if line.strip()]
    if len(pinned) != len(set(pinned)):
        fail("duplicate pinned ids")

    expected: dict[int, list[int]] = {}
    present = 0
    for datasetid in pinned:
        gz_path = json_dir / f"{datasetid}.json.gz"
        if not gz_path.is_file():
            continue
        present += 1
        body = gzip.decompress(gz_path.read_bytes())
        sha_file = json_dir / f"{datasetid}.sha256"
        if not sha_file.is_file() or hashlib.sha256(body).hexdigest() != sha_file.read_text().strip():
            fail(f"payload sha256 mismatch for {datasetid}")
        doc = json.loads(body)
        dataset = doc["data"][0]["site"]["collectionunit"]["dataset"]
        if doc["status"] != "success" or dataset["datasetid"] != datasetid or dataset["datasettype"] != "pollen":
            fail(f"payload identity mismatch for {datasetid}")
        values = rederive(dataset)
        if values is not None:
            expected[datasetid] = values
    if present * 10 < len(pinned) * 9:
        fail(f"only {present} of {len(pinned)} pinned payloads present locally")
    # Identical count tables served under several datasetids: only the lowest
    # datasetid is expected to be emitted.
    owner: dict[tuple, int] = {}
    duplicates = 0
    for datasetid in sorted(expected):
        key = tuple(expected[datasetid])
        if key in owner:
            del expected[datasetid]
            duplicates += 1
        else:
            owner[key] = datasetid

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    seen_ids = set()
    seen_hashes = set()
    total_values = 0
    total_bytes = 0
    counts = []
    global_max = 0
    for row in rows:
        if row["dataset_id"] != DATASET_ID or row["series_id"] != SERIES_ID:
            fail(f"bad ids in index row {row}")
        if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != ("uint", 16, "little", 2):
            fail(f"bad type fields in index row for {row['sample_path']}")
        datasetid = int(row["neotoma_datasetid"])
        if datasetid in seen_ids:
            fail(f"duplicate datasetid {datasetid}")
        seen_ids.add(datasetid)
        if datasetid not in expected:
            fail(f"indexed dataset {datasetid} does not qualify on re-derivation")
        payload = (root / row["sample_path"]).read_bytes()
        arr = array.array("H")
        arr.frombytes(payload)
        if sys.byteorder == "big":
            arr.byteswap()
        values = arr.tolist()
        if values != expected[datasetid]:
            fail(f"sample bytes differ from re-derived values for {datasetid}")
        if len(payload) != row["sample_size_bytes"] or len(values) != row["value_count"]:
            fail(f"size/count mismatch for {datasetid}")
        if min(values) != row["min"] or max(values) != row["max"]:
            fail(f"min/max mismatch for {datasetid}")
        digest = hashlib.sha256(payload).hexdigest()
        if digest != row["sha256"]:
            fail(f"sample sha256 mismatch for {datasetid}")
        if digest in seen_hashes:
            fail(f"duplicate sample content for {datasetid}")
        seen_hashes.add(digest)
        if len(set(values)) < 3 or max(values) == 0:
            fail(f"degenerate sample for {datasetid}")
        total_values += len(values)
        total_bytes += len(payload)
        counts.append(len(values))
        global_max = max(global_max, max(values))
    missing = sorted(set(expected) - seen_ids)
    if missing:
        fail(f"{len(missing)} qualifying datasets not emitted, e.g. {missing[:5]}")

    counts.sort()
    n = len(counts)
    median = counts[n // 2] if n % 2 else (counts[n // 2 - 1] + counts[n // 2]) / 2
    if total_values < 10000 or median < 1000:
        fail(f"below floor: values={total_values} median={median}")
    if global_max <= 255:
        fail("no value needs the upper byte; uint16 would be hollow")

    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare exactly one pollen_spore_nisp_u16 series")
    if series[0]["sample_count"] != n or series[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {series[0]['sample_count']}/{series[0]['total_size_bytes']} != realized {n}/{total_bytes}")
    sample_files = sorted(p.name for p in (root / "samples" / DATASET_ID / SERIES_ID).iterdir())
    if len(sample_files) != n:
        fail(f"{len(sample_files)} files on disk vs {n} indexed")
    print(json.dumps({"verified_samples": n, "values": total_values, "bytes": total_bytes,
                      "median_values": median, "global_max": global_max,
                      "pinned": len(pinned), "present": present,
                      "duplicate_tables_dropped": duplicates}, sort_keys=True))


if __name__ == "__main__":
    main()
