#!/usr/bin/env python3
"""Build Thingi10K binary-STL facet-vertex Z float32 samples from local files.

Usage: python3 -I build.py <recipe_dir> <data_root>
"""
import csv
import hashlib
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__))))
import stl_z  # noqa: E402

DATASET_ID = "thingi10k_binary_stl_facet_vertex_z_f32"
SERIES_ID = "thingi10k_stl_facet_vertex_z_f32"
PERMISSIVE = {
    "Creative Commons - Attribution - Share Alike",
    "Creative Commons - Attribution",
    "Creative Commons - Public Domain Dedication",
    "Public Domain",
    "BSD License",
}
MIN_FACETS = 1000
MAX_PRIMARY_BYTES = 1_000_000_000


def main():
    recipe_dir, data_root = sys.argv[1], sys.argv[2]
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    sample_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    index_dir = os.path.join(data_root, "index", DATASET_ID)
    filtered_dir = os.path.join(data_root, "filtered", DATASET_ID)
    if os.path.isdir(os.path.join(data_root, "samples", DATASET_ID)):
        shutil.rmtree(os.path.join(data_root, "samples", DATASET_ID))
    os.makedirs(sample_dir)
    os.makedirs(index_dir, exist_ok=True)
    os.makedirs(filtered_dir, exist_ok=True)

    summary = {r["ID"]: r for r in csv.DictReader(open(os.path.join(dl, "metadata", "input_summary.csv"), newline=""))}
    ctx = {r["Thing ID"]: r for r in csv.DictReader(open(os.path.join(dl, "metadata", "contextual_data.csv"), newline=""))}
    sources = list(csv.DictReader(open(os.path.join(recipe_dir, "sources.tsv"), newline=""), delimiter="\t"))

    rows, excluded = [], []
    things, shas = set(), set()
    total_bytes = 0
    for src in sources:
        fid, thing = src["file_id"], src["thing_id"]
        s = summary.get(fid)
        c = ctx.get(thing)
        if s is None or c is None or s["Thing ID"] != thing:
            raise SystemExit(f"file {fid}: metadata rows missing or thing id mismatch")
        if s["License"] not in PERMISSIVE or c["License"] != s["License"] or src["license"] != s["License"]:
            raise SystemExit(f"file {fid}: license not permissive or inconsistent ({s['License']!r})")
        if thing in things:
            raise SystemExit(f"thing {thing} selected twice")
        things.add(thing)
        data = open(os.path.join(dl, "raw_meshes", f"{fid}.stl"), "rb").read()
        sha = hashlib.sha256(data).hexdigest()
        if sha != src["sha256"] or sha in shas:
            raise SystemExit(f"file {fid}: sha256 mismatch or duplicate content")
        shas.add(sha)
        n, raw = stl_z.extract_z(data)
        if n != int(src["n_facets"]) or n < MIN_FACETS:
            raise SystemExit(f"file {fid}: facet count {n} unexpected")
        nonfinite, distinct, lo, hi, top = stl_z.finite_stats(raw)
        if nonfinite:
            excluded.append({"file_id": fid, "reason": f"nonfinite_z_values={nonfinite}"})
            continue
        if distinct < 2:
            excluded.append({"file_id": fid, "reason": "constant_z"})
            continue
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{fid}.bin"
        with open(os.path.join(data_root, rel), "wb") as f:
            f.write(raw)
        total_bytes += len(raw)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 32,
            "endianness": "little",
            "float_format": "ieee754",
            "element_size_bytes": 4,
            "sample_size_bytes": len(raw),
            "value_count": 3 * n,
            "file_id": int(fid),
            "thing_id": int(thing),
            "license": s["License"],
            "author": c["Author"],
            "source_url": f"https://www.thingiverse.com/thing:{thing}",
            "n_facets": n,
            "distinct_values": distinct,
            "top_value_share": round(top, 6),
            "min": lo,
            "max": hi,
            "sha256": hashlib.sha256(raw).hexdigest(),
            "source_sha256": sha,
        })
    if total_bytes > MAX_PRIMARY_BYTES:
        raise SystemExit("primary output exceeds 1 GB cap")
    with open(os.path.join(index_dir, "samples.jsonl"), "w") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in rows)
    stats = {
        "dataset_id": DATASET_ID,
        "selected_files": len(sources),
        "emitted_samples": len(rows),
        "excluded": excluded,
        "total_values": sum(counts),
        "total_bytes": total_bytes,
        "median_values": counts[len(counts) // 2] if counts else 0,
        "high_fill_samples": sum(1 for r in rows if r["top_value_share"] >= 0.8),
        "licenses": {lic: sum(1 for r in rows if r["license"] == lic) for lic in sorted({r["license"] for r in rows})},
    }
    with open(os.path.join(filtered_dir, "ingest_stats.json"), "w") as f:
        json.dump(stats, f, indent=1, sort_keys=True)
        f.write("\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "excluded"}, sort_keys=True))
    print(f"excluded={len(excluded)} {excluded[:10]}")
    if len(rows) < 500:
        raise SystemExit(f"too few samples emitted: {len(rows)}")


if __name__ == "__main__":
    main()
