#!/usr/bin/env python3
"""Emit one little-endian float64 SPP signalValue vector per admitted IDR peak file.

Every pinned file is format-validated (fatal on error).  Files with fewer than
1,000 peaks, or whose column 7 is not non-increasing in stored order, are
excluded (never re-sorted) and listed in index/<id>/excluded.tsv.
"""
import argparse
import hashlib
import json
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import idrpeak  # noqa: E402

DATASET_ID = "encode4_tf_chipseq_spp_idr_peak_signal_value_f64"
SERIES_ID = "tf_chipseq_idr_spp_signal_value_f64"
EXPECTED_FILES = 927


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
    excluded = []
    seen = {}
    total_bytes = 0
    total_values = 0
    for r in src:
        acc = r["accession"]
        path = os.path.join(dl, acc + ".bed.gz")
        try:
            vals = idrpeak.check_file(path, int(r["file_size"]), r["md5sum"])
        except (idrpeak.PeakError, OSError) as e:
            raise SystemExit(f"FATAL: {acc}: {e}")
        reason = idrpeak.admission(vals)
        if reason is not None:
            excluded.append((acc, r["experiment"], len(vals), reason))
            print(f"excluded {acc} experiment={r['experiment']} peaks={len(vals)} reason={reason}")
            continue
        blob = struct.pack("<%dd" % len(vals), *vals)
        sha = hashlib.sha256(blob).hexdigest()
        if sha in seen:
            raise SystemExit(f"FATAL: {acc} is byte-identical to {seen[sha]}")
        seen[sha] = acc
        stored = struct.unpack("<%dd" % len(vals), blob)
        distinct = len(set(stored))
        if distinct < idrpeak.MIN_DISTINCT:
            raise SystemExit(f"FATAL: {acc}: only {distinct} distinct values")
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
            "target": r["target"],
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
    with open(os.path.join(idx_dir, "excluded.tsv.part"), "w", encoding="utf-8") as fh:
        fh.write("accession\texperiment\tpeaks\treason\n")
        for e in excluded:
            fh.write("\t".join(str(x) for x in e) + "\n")
    os.replace(os.path.join(idx_dir, "excluded.tsv.part"), os.path.join(idx_dir, "excluded.tsv"))
    n_order = sum(1 for e in excluded if e[3].startswith("not_non_increasing"))
    print(f"built samples={len(index_rows)} values={total_values} bytes={total_bytes} "
          f"excluded={len(excluded)} (lt_1000_peaks={len(excluded) - n_order}, not_non_increasing={n_order})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
