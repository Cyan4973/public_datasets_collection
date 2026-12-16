#!/usr/bin/env python3
"""Independently re-derive and check the GOOSE-Ex ALICE semantic-class samples.

Does not reuse build code. For every pinned sources.tsv row it inflates the
stored deflate stream, checks size and CRC32, decodes the uint32 words with
array('I') (byte-swapped on big-endian hosts), applies `word & 0xFFFF`, checks
every key is < 64 (fatal otherwise, same policy as build), and compares the
result byte-for-byte with the sample file. It also checks index fields,
SHA-256, min/max, per-sample mode share, inventory and manifest totals, and
rejects constant samples.
"""
from __future__ import annotations

import argparse
import array
import collections
import csv
import hashlib
import json
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "gooseex_alice_lidar_point_semantic_class_u8"
SERIES_ID = "alice_point_semantic_class_u8"
NUM_CLASSES = 64
MODE_FLAG_SHARE = 0.80
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--sources", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    args = parser.parse_args()

    with args.sources.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    index_path = args.data_root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(index) != len(rows):
        fail(f"index has {len(index)} rows, sources.tsv {len(rows)}")
    if len({r["member_name"] for r in rows}) != len(rows):
        fail("duplicate source members")

    downloads = args.data_root / "downloads" / DATASET_ID
    series_counts = collections.Counter()
    flagged = []
    total_bytes = 0
    sizes = []
    for row, item in zip(rows, index):
        for key in REQUIRED:
            if key not in item:
                fail(f"index row missing {key}")
        if (item["dataset_id"], item["series_id"], item["numeric_kind"], item["bit_width"], item["endianness"],
                item["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "uint", 8, "little", 1):
            fail(f"{item['sample_path']}: wrong type fields")
        if item["source_member"] != row["member_name"]:
            fail(f"index order differs from sources.tsv at {row['member_name']}")
        src = downloads / "labels" / row["split"] / row["scenario"] / (row["member_name"].rsplit("/", 1)[1] + ".deflate")
        raw = zlib.decompress(src.read_bytes(), -15)
        if len(raw) != int(row["uncompressed_bytes"]) or zlib.crc32(raw) & 0xFFFFFFFF != int(row["crc32"], 16):
            fail(f"{src}: inflated size/CRC32 mismatch")
        words = array.array("I")
        if words.itemsize != 4:
            fail("array('I') is not 32-bit on this host")
        words.frombytes(raw)
        if sys.byteorder == "big":
            words.byteswap()
        keys = [w & 0xFFFF for w in words]
        top = max(keys)
        if top >= NUM_CLASSES:
            fail(f"{src}: semantic key {top} >= {NUM_CLASSES}")
        expected = bytes(keys)
        sample_path = args.data_root / item["sample_path"]
        actual = sample_path.read_bytes()
        if actual != expected:
            fail(f"{sample_path}: bytes differ from the re-derived semantic keys")
        n = len(expected)
        if n != int(row["point_count"]) or item["value_count"] != n or item["sample_size_bytes"] != n:
            fail(f"{sample_path}: value count mismatch")
        if hashlib.sha256(actual).hexdigest() != item["sha256"]:
            fail(f"{sample_path}: sha256 mismatch")
        counts = collections.Counter(keys)
        if len(counts) < 2:
            fail(f"{sample_path}: constant sample")
        if (min(counts), max(counts), len(counts)) != (item["min"], item["max"], item["distinct_classes"]):
            fail(f"{sample_path}: min/max/distinct mismatch")
        mode_class, mode_count = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
        share = mode_count / n
        if mode_class != item["mode_class"] or abs(share - item["mode_share"]) > 1e-6:
            fail(f"{sample_path}: mode class/share mismatch")
        if share > MODE_FLAG_SHARE:
            flagged.append((item["sample_path"], mode_class, round(share, 4)))
        series_counts.update(counts)
        total_bytes += n
        sizes.append(n)

    sample_dir = args.data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {str(p.relative_to(args.data_root)) for p in sample_dir.iterdir()}
    if on_disk != {item["sample_path"] for item in index}:
        fail("sample directory inventory differs from the index")

    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    if (series[0]["sample_count"], series[0]["total_size_bytes"]) != (len(index), total_bytes):
        fail(f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/{series[0]['total_size_bytes']} "
             f"!= realized {len(index)}/{total_bytes}")

    total = sum(series_counts.values())
    series_mode_class, series_mode = series_counts.most_common(1)[0]
    if series_mode / total >= MODE_FLAG_SHARE:
        fail(f"series-wide mode share {series_mode / total:.3f} >= {MODE_FLAG_SHARE}")
    sizes.sort()
    median = (sizes[(len(sizes) - 1) // 2] + sizes[len(sizes) // 2]) / 2
    if total < 10_000 or median < 1_000:
        fail("below acceptance floor")
    shares = sorted(item["mode_share"] for item in index)
    print(f"mode_share per sample: min={shares[0]:.3f} median={shares[len(shares) // 2]:.3f} max={shares[-1]:.3f}")
    for path, cls, share in flagged:
        print(f"FLAG mode_share>{MODE_FLAG_SHARE}: {path} class={cls} share={share}")
    top5 = ", ".join(f"{k}:{v / total:.3f}" for k, v in series_counts.most_common(5))
    print(
        f"verify_samples=ok samples={len(index)} values={total} bytes={total_bytes} median={median} "
        f"classes_present={len(series_counts)} series_mode_class={series_mode_class} "
        f"series_mode_share={series_mode / total:.4f} flagged_over_0.80={len(flagged)} top5=[{top5}]"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
