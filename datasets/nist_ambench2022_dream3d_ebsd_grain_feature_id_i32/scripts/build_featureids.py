#!/usr/bin/env python3
"""Build FeatureIds section-plane samples from local range pieces only.

For each volume: re-walk the HDF5 metadata strictly from the locally stored
pieces (every pin re-asserted, every HDF5 checksum verified), check each
downloaded plane against the download receipt (length, sha256, single ETag per
file), decode it as little-endian int32, apply the fixed skip rule (drop planes
with >= 80% zero voxels), and copy the kept planes verbatim to
samples/<id>/feature_ids_i32/<volume>_z<NNN>.bin with one index row each.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dream3d_featureids import (  # noqa: E402
    DATASET_ID, SERIES_ID, VOLUMES, ZERO_SKIP_FRACTION, H5Reader, keep_plane, load_pieces,
    plane_stats, planes, walk, fail,
)

ALLOY = {"in625": "IN625", "in718": "IN718"}


def read_receipt(path: Path) -> dict[str, dict]:
    if not path.is_file():
        fail(f"plane receipt {path} missing; run download.sh")
    rows = {}
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    for line in lines[1:]:
        if line.strip():
            row = dict(zip(header, line.split("\t")))
            rows[row["name"]] = row
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    root = Path(args.data_root)
    dl = root / "downloads" / DATASET_ID
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_dir = root / "index" / DATASET_ID
    filtered_dir = root / "filtered" / DATASET_ID
    receipt = read_receipt(dl / "plane_receipt.tsv")

    for key, vol in VOLUMES.items():
        info = walk(H5Reader(load_pieces(dl / "meta", key, vol["size"])), key)
        print(f"walk_ok {key} FeatureIds@{info['address']} dims={info['shape']} "
              f"features={info['n_feature_tuples']} checked_blocks={info['checked_blocks']}")

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)

    etags: dict[str, set] = {}
    rows, stats_all = [], []
    for key, vol in VOLUMES.items():
        for p in planes(key):
            path = dl / "planes" / p["name"]
            if not path.is_file():
                fail(f"missing plane {path}")
            blob = path.read_bytes()
            if len(blob) != p["end"] - p["start"]:
                fail(f"{path}: {len(blob)} bytes, expected {p['end'] - p['start']}")
            sha = hashlib.sha256(blob).hexdigest()
            rec = receipt.get(p["name"])
            if rec is None or rec["sha256"] != sha or int(rec["start"]) != p["start"] or int(rec["end_inclusive"]) != p["end"] - 1:
                fail(f"{p['name']}: not matching plane_receipt.tsv")
            etags.setdefault(key, set()).add(rec["etag"])
            st = plane_stats(blob, vol["n_feature_tuples"])
            keep = keep_plane(st)
            stats_all.append({"name": p["name"], "volume": key, "z_index": p["z"], "keep": keep,
                              "sha256": sha, **st})
            if not keep:
                print(f"skip {p['name']} zero_fraction={st['zero_fraction']:.4f} (>= {ZERO_SKIP_FRACTION})")
                continue
            if st["distinct"] < 2:
                fail(f"{p['name']}: constant kept plane")
            dest = out_dir / p["name"]
            tmp = dest.with_suffix(".bin.tmp")
            tmp.write_bytes(blob)
            os.replace(tmp, dest)
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(dest.relative_to(root)),
                "numeric_kind": "int",
                "bit_width": 32,
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(blob),
                "value_count": st["value_count"],
                "sample_shape": [p["ny"], p["nx"]],
                "sample_axes": ["y", "x"],
                "volume": key,
                "alloy": ALLOY[key],
                "z_index": p["z"],
                "z_spacing_um": vol["geometry_spacing"][2],
                "source_record": vol["record"],
                "source_file": vol["filepath"],
                "source_field": f"/DataContainers/{vol['container']}/CellData/FeatureIds",
                "source_byte_range": [p["start"], p["end"] - 1],
                "min": st["min"],
                "max": st["max"],
                "zero_fraction": round(st["zero_fraction"], 6),
                "distinct_values": st["distinct"],
                "mean_run_length": round(st["value_count"] / st["runs"], 3),
                "above_u16_fraction": round(st["above_u16_fraction"], 6),
                "sha256": sha,
            })
            print(f"keep {p['name']} zero_fraction={st['zero_fraction']:.4f} distinct={st['distinct']} max={st['max']}")
    for key, tags in etags.items():
        if len(tags) != 1:
            fail(f"{key}: planes were fetched under different ETags {sorted(tags)}")

    index_path = index_dir / "samples.jsonl"
    tmp = index_path.with_suffix(".jsonl.tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, index_path)
    (filtered_dir / "plane_stats.json").write_text(json.dumps(stats_all, indent=1, sort_keys=True), encoding="utf-8")
    total = sum(r["sample_size_bytes"] for r in rows)
    per = {k: sum(1 for r in rows if r["volume"] == k) for k in VOLUMES}
    print(f"samples={len(rows)} total_bytes={total} per_volume={per} "
          f"skipped={[s['name'] for s in stats_all if not s['keep']]}")
    if not rows:
        fail("no samples kept")


if __name__ == "__main__":
    main()
