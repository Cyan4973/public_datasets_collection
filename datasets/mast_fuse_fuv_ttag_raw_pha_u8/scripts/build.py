#!/usr/bin/env python3
"""Build raw uint8 PHA samples from the pinned local FUSE 1A raw TTAG files."""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fuse_ttag as F  # noqa: E402

DATASET_ID = "mast_fuse_fuv_ttag_raw_pha_u8"
SERIES_ID = "fuse_1a_ttag_raw_pha_u8"
EXPECTED_FILES = 445
EXPECTED_EVENTS = 115115574
MAX_MODE_FRACTION = F.MAX_MODE_FRACTION
MIN_DISTINCT = F.MIN_DISTINCT


def load_sources(recipe: Path) -> list[dict]:
    with (recipe / "sources.tsv").open(newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def load_plan(downloads: Path) -> dict[str, str]:
    plan = downloads / "download_plan.tsv"
    if not plan.is_file():
        raise SystemExit(f"missing {plan}; run download.sh first")
    with plan.open(newline="") as fh:
        return {r["filename"]: r["sha256"] for r in csv.DictReader(fh, delimiter="\t")}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", type=Path, required=True)
    ap.add_argument("--recipe-dir", type=Path, required=True)
    a = ap.parse_args()
    data = a.data_dir
    downloads = data / "downloads" / DATASET_ID
    samples_root = data / "samples" / DATASET_ID
    out_dir = samples_root / SERIES_ID
    index_dir = data / "index" / DATASET_ID
    filtered_dir = data / "filtered" / DATASET_ID

    rows = load_sources(a.recipe_dir)
    if len(rows) != EXPECTED_FILES:
        raise SystemExit(f"sources.tsv has {len(rows)} rows, expected {EXPECTED_FILES}")
    plan = load_plan(downloads)

    if samples_root.exists():
        shutil.rmtree(samples_root)
    out_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)

    index_rows = []
    hist = collections.Counter()
    seen_digests: dict[str, str] = {}
    total = 0
    for row in rows:
        name = row["filename"]
        path = downloads / "ttag" / name
        blob = path.read_bytes()
        if len(blob) != int(row["size_bytes"]):
            raise SystemExit(f"{name}: size {len(blob)} != pinned {row['size_bytes']}")
        sha = hashlib.sha256(blob).hexdigest()
        if plan.get(name) != sha:
            raise SystemExit(f"{name}: sha256 {sha} does not match download_plan.tsv")
        raw = F.gunzip_checked(blob, row["gzip_crc32"], int(row["gzip_isize"]))
        pha, prim, _ev = F.decode(raw)
        n = len(pha)
        if n != int(row["nevents"]):
            raise SystemExit(f"{name}: {n} events, pinned {row['nevents']}")
        counts = collections.Counter(pha)
        mode_val, mode_cnt = counts.most_common(1)[0]
        if len(counts) < MIN_DISTINCT or mode_cnt / n > MAX_MODE_FRACTION:
            raise SystemExit(f"{name}: degenerate PHA (distinct={len(counts)}, mode share={mode_cnt / n:.3f})")
        digest = hashlib.sha256(pha).hexdigest()
        if digest in seen_digests:
            raise SystemExit(f"{name}: PHA stream duplicates {seen_digests[digest]}")
        seen_digests[digest] = name
        stem = name.split(".")[0]
        sample = out_dir / f"{stem}.bin"
        sample.write_bytes(pha)
        hist.update(counts)
        total += n
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(sample.relative_to(data)),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": n,
            "value_count": n,
            "sample_sha256": digest,
            "min_value": min(pha),
            "max_value": max(pha),
            "distinct_values": len(counts),
            "mode_value": mode_val,
            "mode_fraction": round(mode_cnt / n, 6),
            "source_file": name,
            "source_url": row["url"],
            "source_sha256": sha,
            "obs_dir": row["obs_dir"],
            "program_id": prim.get("PRGRM_ID", ""),
            "date_obs": prim.get("DATEOBS", ""),
            "time_obs": prim.get("TIMEOBS", ""),
            "exptime_s": float(prim.get("EXPTIME", "nan")),
            "aperture": prim.get("APERTURE", ""),
            "objclass": prim.get("OBJCLASS", ""),
            "target_name": prim.get("TARGNAME", ""),
        })
    if total != EXPECTED_EVENTS:
        raise SystemExit(f"total events {total} != expected {EXPECTED_EVENTS}")
    with (index_dir / "samples.jsonl").open("w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    sizes = sorted(r["value_count"] for r in index_rows)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(index_rows),
        "total_values": total,
        "total_size_bytes": total,
        "median_values": sizes[len(sizes) // 2] if len(sizes) % 2 else (sizes[len(sizes) // 2 - 1] + sizes[len(sizes) // 2]) / 2,
        "min_values": sizes[0],
        "max_values": sizes[-1],
        "pha_histogram": {str(k): hist[k] for k in range(32)},
        "years": dict(sorted(collections.Counter(r["date_obs"][:4] for r in index_rows).items())),
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "pha_histogram"}))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except F.TtagError as exc:
        raise SystemExit(f"decode failure: {exc}")
