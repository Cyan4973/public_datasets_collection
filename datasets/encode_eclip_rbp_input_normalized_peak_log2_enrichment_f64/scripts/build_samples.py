#!/usr/bin/env python3
"""Emit one little-endian float64 log2FC vector per pinned eCLIP peak file."""
import argparse
import collections
import hashlib
import json
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import eclip_bed  # noqa: E402

DATASET_ID = "encode_eclip_rbp_input_normalized_peak_log2_enrichment_f64"
SERIES_ID = "eclip_peak_log2_fold_enrichment_f64"
EXPECTED_FILES = 446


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
    filt_dir = os.path.join(a.data_root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for f in os.listdir(out_dir):
        if f.endswith(".bin") or f.endswith(".part"):
            os.remove(os.path.join(out_dir, f))

    index_rows = []
    stats_rows = []
    seen = {}
    total_bytes = 0
    total_values = 0
    for r in src:
        acc = r["accession"]
        path = os.path.join(dl, acc + ".bed.gz")
        try:
            vals, st = eclip_bed.check_file(path, int(r["file_size"]), r["md5sum"])
        except (eclip_bed.EclipBedError, EOFError, OSError, UnicodeDecodeError) as e:
            raise SystemExit(f"FATAL: {acc}: {e}")
        blob = struct.pack("<%dd" % len(vals), *vals)
        sha = hashlib.sha256(blob).hexdigest()
        if sha in seen:
            raise SystemExit(f"FATAL: {acc} is byte-identical to {seen[sha]}")
        seen[sha] = acc
        stored = struct.unpack("<%dd" % len(vals), blob)
        cnt = collections.Counter(stored)
        distinct = len(cnt)
        top_frac = cnt.most_common(1)[0][1] / len(stored)
        neg = sum(1 for v in stored if v < 0.0)
        if distinct < 20 or top_frac >= 0.8:
            raise SystemExit(f"FATAL: {acc}: degenerate (distinct={distinct}, top_fraction={top_frac:.3f})")
        name = f"{r['experiment']}.rep{r['biological_replicate']}.{acc}.bin"
        tmp = os.path.join(out_dir, name + ".part")
        with open(tmp, "wb") as fh:
            fh.write(blob)
        os.replace(tmp, os.path.join(out_dir, name))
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
            "negative_count": neg,
            "distinct_count": distinct,
            "top_value_fraction": round(top_frac, 6),
            "source_accession": acc,
            "source_experiment": r["experiment"],
            "target": r["target"],
            "biosample_term_name": r["biosample_term_name"],
            "biological_replicate": int(r["biological_replicate"]),
            "analysis_step": r["analysis_step"],
            "source_md5": r["md5sum"],
        })
        stats_rows.append({"accession": acc, "rows": st["rows"], "pvalue_zero_rows": st["pvalue_zero_rows"],
                           "chrom_strand_blocks": st["chrom_strand_blocks"],
                           "negative_log2fc_rows": neg, "distinct": distinct})
        total_bytes += len(blob)
        total_values += len(stored)
        print(f"sample {name} values={len(stored)} distinct={distinct} top={top_frac:.3f} "
              f"neg={neg} min={min(stored)} max={max(stored)}")

    with open(os.path.join(filt_dir, "ingest_stats.json"), "w", encoding="utf-8") as fh:
        json.dump({"files": len(stats_rows), "values": total_values, "bytes": total_bytes,
                   "per_file": stats_rows}, fh, indent=1)
    with open(os.path.join(idx_dir, "samples.jsonl.part"), "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(os.path.join(idx_dir, "samples.jsonl.part"), os.path.join(idx_dir, "samples.jsonl"))
    print(f"built samples={len(index_rows)} values={total_values} bytes={total_bytes}")
    if total_bytes > 1_000_000_000:
        raise SystemExit("FATAL: primary output above 1 GB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
