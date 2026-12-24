#!/usr/bin/env python3
"""Emit one little-endian float64 fold-enrichment vector per pinned narrowPeak file."""
import argparse
import hashlib
import json
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import narrowpeak  # noqa: E402

DATASET_ID = "encode_histone_h3k4me3_macs2_narrowpeak_fold_enrichment_f64"
SERIES_ID = "h3k4me3_narrowpeak_summit_fold_enrichment_f64"
EXPECTED_FILES = 522


def read_sources(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            rows.append(dict(zip(hdr, line.rstrip("\n").split("\t"))))
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()

    src = read_sources(os.path.join(a.recipe_dir, "sources.tsv"))
    if len(src) != EXPECTED_FILES:
        raise SystemExit(f"FATAL: sources.tsv has {len(src)} rows, expected {EXPECTED_FILES}")
    dl = os.path.join(a.data_root, "downloads", DATASET_ID, "files")
    out_dir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(a.data_root, "index", DATASET_ID)
    for d in (out_dir, idx_dir):
        os.makedirs(d, exist_ok=True)
    for f in os.listdir(out_dir):
        if f.endswith(".bin") or f.endswith(".part"):
            os.remove(os.path.join(out_dir, f))

    index_rows = []
    seen = {}
    total_bytes = 0
    total_values = 0
    for r in src:
        acc = r["accession"]
        path = os.path.join(dl, acc + ".bed.gz")
        try:
            vals = narrowpeak.check_file(path, int(r["file_size"]), r["md5sum"])
        except (narrowpeak.PeakError, OSError) as e:
            raise SystemExit(f"FATAL: {acc}: {e}")
        blob = struct.pack("<%dd" % len(vals), *vals)
        sha = hashlib.sha256(blob).hexdigest()
        if sha in seen:
            raise SystemExit(f"FATAL: {acc} is byte-identical to {seen[sha]}")
        seen[sha] = acc
        stored = struct.unpack("<%dd" % len(vals), blob)
        distinct = len(set(stored))
        name = f"{r['experiment']}.{acc}.bin"
        with open(os.path.join(out_dir, name + ".part"), "wb") as fh:
            fh.write(blob)
        os.replace(os.path.join(out_dir, name + ".part"), os.path.join(out_dir, name))
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(blob),
            "value_count": len(stored),
            "sha256": sha,
            "min": min(stored),
            "max": max(stored),
            "distinct_count": distinct,
            "source_accession": acc,
            "source_experiment": r["experiment"],
            "biosample_term_name": r["biosample_term_name"],
            "biosample_classification": r["biosample_classification"],
            "biological_replicates": r["biological_replicates"],
            "analysis": r["analysis"],
            "source_md5": r["md5sum"],
        })
        total_bytes += len(blob)
        total_values += len(stored)
        print(f"sample {name} peaks={len(stored)} distinct={distinct} min={min(stored)} max={max(stored)}")

    with open(os.path.join(idx_dir, "samples.jsonl.part"), "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(os.path.join(idx_dir, "samples.jsonl.part"), os.path.join(idx_dir, "samples.jsonl"))
    print(f"built samples={len(index_rows)} values={total_values} bytes={total_bytes}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
