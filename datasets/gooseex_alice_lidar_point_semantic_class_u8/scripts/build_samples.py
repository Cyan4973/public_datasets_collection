#!/usr/bin/env python3
"""Build one uint8 semantic-class sample per pinned GOOSE-Ex ALICE label member.

Input: the raw deflate streams stored by download.sh under
downloads/<id>/labels/<split>/<scenario>/<member>.label.deflate.
Each inflates to N little-endian uint32 SemanticKITTI label words
(semantic key in bits 0-15, instance id in bits 16-31). The sample is the
semantic key of every point, in source point order, as one uint8 per point.
The instance id is dropped. Any key >= 64 is fatal.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
import sys
import zlib
from pathlib import Path

DATASET_ID = "gooseex_alice_lidar_point_semantic_class_u8"
SERIES_ID = "alice_point_semantic_class_u8"
NUM_CLASSES = 64
MODE_FLAG_SHARE = 0.80


def read_sources(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def sample_name(row: dict) -> str:
    stem = Path(row["member_name"]).name[: -len("_goose.label")]
    return f"{row['split']}__{stem}.u8"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--sources", type=Path, required=True)
    args = parser.parse_args()

    downloads = args.data_root / "downloads" / DATASET_ID
    sample_dir = args.data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = args.data_root / "index" / DATASET_ID
    filtered_dir = args.data_root / "filtered" / DATASET_ID
    if sample_dir.exists():
        shutil.rmtree(sample_dir)
    sample_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)

    rows = read_sources(args.sources)
    class_totals = [0] * NUM_CLASSES
    index_rows = []
    flagged = []
    for row in rows:
        src = downloads / "labels" / row["split"] / row["scenario"] / (Path(row["member_name"]).name + ".deflate")
        stored = src.read_bytes()
        if len(stored) != int(row["compressed_bytes"]):
            raise SystemExit(f"{src}: size {len(stored)} != {row['compressed_bytes']}")
        raw = zlib.decompress(stored, -15)
        if len(raw) != int(row["uncompressed_bytes"]) or f"{zlib.crc32(raw) & 0xFFFFFFFF:08x}" != row["crc32"]:
            raise SystemExit(f"{src}: inflated size or CRC32 mismatch")
        if len(raw) % 4:
            raise SystemExit(f"{src}: not a whole number of uint32 label words")
        n = len(raw) // 4
        if n != int(row["point_count"]):
            raise SystemExit(f"{src}: point count {n} != {row['point_count']}")
        # Little-endian uint32: byte 0 holds bits 0-7 of the semantic key, byte 1 bits 8-15.
        high = raw[1::4]
        sem = raw[0::4]
        if high.count(0) != n:
            raise SystemExit(f"{src}: semantic key >= 256 present (fatal)")
        counts = [sem.count(k) for k in range(NUM_CLASSES)]
        if sum(counts) != n:
            raise SystemExit(f"{src}: semantic key >= {NUM_CLASSES} present (fatal)")
        distinct = [k for k in range(NUM_CLASSES) if counts[k]]
        if len(distinct) < 2:
            raise SystemExit(f"{src}: constant label sweep")
        for k in distinct:
            class_totals[k] += counts[k]
        mode = max(distinct, key=lambda k: (counts[k], -k))
        mode_share = counts[mode] / n
        name = sample_name(row)
        out = sample_dir / name
        out.write_bytes(sem)
        if mode_share > MODE_FLAG_SHARE:
            flagged.append(name)
        index_rows.append(
            {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(out.relative_to(args.data_root)),
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": n,
                "value_count": n,
                "sample_shape": [n],
                "split": row["split"],
                "scenario": row["scenario"],
                "sequence": row["sequence"],
                "frame": row["frame"],
                "timestamp_ns": row["timestamp_ns"],
                "source_member": row["member_name"],
                "source_crc32": row["crc32"],
                "sha256": hashlib.sha256(sem).hexdigest(),
                "min": distinct[0],
                "max": distinct[-1],
                "distinct_classes": len(distinct),
                "mode_class": mode,
                "mode_share": round(mode_share, 6),
                "undefined_share": round(counts[0] / n, 6),
            }
        )

    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for item in index_rows:
            handle.write(json.dumps(item, sort_keys=False) + "\n")

    for meta in ("LICENSE", "goose_label_mapping.csv", "CHANGELOG"):
        shutil.copyfile(downloads / "meta" / meta, filtered_dir / meta)
    names = {}
    mapping = (downloads / "meta" / "goose_label_mapping.csv").read_text(encoding="utf-8").strip().splitlines()[1:]
    for line in mapping:
        parts = line.split(",")
        names[int(parts[1])] = parts[0]
    total = sum(class_totals)
    total_bytes = sum(item["sample_size_bytes"] for item in index_rows)
    sizes = sorted(item["value_count"] for item in index_rows)
    median = (sizes[(len(sizes) - 1) // 2] + sizes[len(sizes) // 2]) / 2
    concat = hashlib.sha256()
    for item in index_rows:
        concat.update((args.data_root / item["sample_path"]).read_bytes())
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "samples": len(index_rows),
        "values": total,
        "bytes": total_bytes,
        "median_values": median,
        "min_values": sizes[0],
        "max_values": sizes[-1],
        "sequences": len({(r["split"], r["scenario"], r["sequence"]) for r in rows}),
        "scenarios": sorted({r["scenario"] for r in rows}),
        "class_totals": {f"{k}:{names.get(k, '?')}": class_totals[k] for k in range(NUM_CLASSES) if class_totals[k]},
        "series_mode_share": max(class_totals) / total,
        "samples_mode_share_over_0_80": flagged,
        "concat_sha256": concat.hexdigest(),
    }
    (filtered_dir / "build_stats.json").write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
    print(
        f"build_samples=ok samples={len(index_rows)} values={total} bytes={total_bytes} median={median} "
        f"classes_present={sum(1 for c in class_totals if c)} series_mode_share={stats['series_mode_share']:.4f} "
        f"samples_mode_share_over_0.80={len(flagged)} concat_sha256={stats['concat_sha256']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
