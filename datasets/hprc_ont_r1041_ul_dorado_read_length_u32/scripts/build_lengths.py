#!/usr/bin/env python3
"""Build per-flowcell uint32 read-length samples from pinned dorado summaries.

usage: build_lengths.py DATA_ROOT RECIPE_DIR

For each summary listed in RECIPE_DIR/scripts/summaries.tsv, read the local
gzip TSV, require the exact 12-column dorado header, take the column named
sequence_length_template, and write every positive value as '<I' in file
order to samples/<id>/<series>/<ordinal>_<individual>.bin. Rows with length 0
are dropped and counted. A malformed row, a non-integer length, or a value
>= 2**32 is fatal. Duplicate read_ids are counted (rows kept as published).
The *_summary_stats.txt sidecar is only a cross-check (sum of lengths vs Gb,
read N50 vs read_N50), never payload.
"""
import array
import csv
import gzip
import hashlib
import json
import os
import sys

DATASET_ID = "hprc_ont_r1041_ul_dorado_read_length_u32"
SERIES_ID = "ont_ul_read_length_u32"
HEADER = ["filename", "read_id", "run_id", "channel", "mux", "start_time", "duration",
          "template_start", "template_duration", "sequence_length_template",
          "mean_qscore_template", "barcode"]
FIELD = "sequence_length_template"


def read_n50(values):
    s = sorted(values, reverse=True)
    half = sum(s) / 2.0
    acc = 0
    for v in s:
        acc += v
        if acc >= half:
            return v
    return 0


def parse_stats(path):
    lines = open(path, encoding="utf-8").read().splitlines()
    keys = [k.strip() for k in lines[0].split("\t")]
    vals = [v.strip() for v in lines[1].split("\t")]
    d = dict(zip(keys, vals))
    return int(d["read_N50"]), float(d["Gb"])


def build_one(path):
    vals = array.array("I")
    assert vals.itemsize == 4
    zeros = 0
    rows = 0
    seen = set()
    dup = 0
    with gzip.open(path, "rt", encoding="ascii", newline="\n") as g:
        header = g.readline().rstrip("\n").split("\t")
        if header != HEADER:
            raise SystemExit(f"{path}: header mismatch {header!r}")
        col = header.index(FIELD)
        idcol = header.index("read_id")
        for lineno, line in enumerate(g, start=2):
            parts = line.rstrip("\n").split("\t")
            if len(parts) != 12:
                raise SystemExit(f"{path}:{lineno}: {len(parts)} fields")
            rows += 1
            txt = parts[col]
            if not txt.isdigit():
                raise SystemExit(f"{path}:{lineno}: non-integer length {txt!r}")
            v = int(txt)
            if v >= 1 << 32:
                raise SystemExit(f"{path}:{lineno}: length {v} exceeds uint32")
            rid = parts[idcol]
            if rid in seen:
                dup += 1
            else:
                seen.add(rid)
            if v == 0:
                zeros += 1
                continue
            vals.append(v)
    return vals, rows, zeros, dup


def main():
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    ddir = os.path.join(data_root, "downloads", DATASET_ID)
    sdir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    idir = os.path.join(data_root, "index", DATASET_ID)
    fdir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (sdir, idir, fdir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(sdir):
        if name.endswith(".bin"):
            os.remove(os.path.join(sdir, name))
    rows = list(csv.DictReader(open(os.path.join(recipe_dir, "scripts", "summaries.tsv"), encoding="utf-8"), delimiter="\t"))
    index_rows = []
    stats = {"files": []}
    for r in rows:
        path = os.path.join(ddir, f"{r['ordinal']}_{r['individual']}_summary.txt.gz")
        spath = os.path.join(ddir, f"{r['ordinal']}_{r['individual']}_summary_stats.txt")
        if os.path.getsize(path) != int(r["size_bytes"]):
            raise SystemExit(f"{path}: size differs from pin")
        vals, nrows, zeros, dup = build_one(path)
        if sys.byteorder != "little":
            vals.byteswap()
        payload = vals.tobytes()
        if sys.byteorder != "little":
            vals.byteswap()
        name = f"{r['ordinal']}_{r['individual']}.bin"
        with open(os.path.join(sdir, name + ".part"), "wb") as f:
            f.write(payload)
        os.replace(os.path.join(sdir, name + ".part"), os.path.join(sdir, name))
        total = sum(vals)
        n50 = read_n50(vals)
        st_n50, st_gb = parse_stats(spath)
        gb_ratio = total / (st_gb * 1e9)
        n50_ratio = n50 / st_n50
        frac_u16 = sum(1 for v in vals if v > 65535) / len(vals)
        rec = {
            "ordinal": r["ordinal"], "individual": r["individual"], "run": r["run"],
            "rows": nrows, "kept": len(vals), "zero_length_dropped": zeros,
            "duplicate_read_ids": dup, "sum_bases": total, "stats_Gb": st_gb,
            "sum_over_stats_Gb": round(gb_ratio, 5), "read_n50": n50,
            "stats_read_N50": st_n50, "n50_over_stats": round(n50_ratio, 5),
            "frac_above_65535": round(frac_u16, 5),
        }
        stats["files"].append(rec)
        print(json.dumps(rec), flush=True)
        if not (0.85 <= gb_ratio <= 1.15) or not (0.85 <= n50_ratio <= 1.15):
            raise SystemExit(f"{name}: summary disagrees with stats sidecar beyond 15% (Gb ratio {gb_ratio:.4f}, N50 ratio {n50_ratio:.4f})")
        if abs(gb_ratio - 1) > 0.03 or abs(n50_ratio - 1) > 0.03:
            print(f"WARNING {name}: stats sidecar differs by more than 3% (Gb ratio {gb_ratio:.4f}, N50 ratio {n50_ratio:.4f})", flush=True)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(payload),
            "value_count": len(vals),
            "min": min(vals),
            "max": max(vals),
            "sha256": hashlib.sha256(payload).hexdigest(),
            "individual": r["individual"],
            "run": r["run"],
            "source_key": r["key"],
            "source_rows": nrows,
            "zero_length_dropped": zeros,
        })
    with open(os.path.join(idir, "samples.jsonl.part"), "w", encoding="utf-8") as f:
        for row in index_rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(os.path.join(idir, "samples.jsonl.part"), os.path.join(idir, "samples.jsonl"))
    stats["sample_count"] = len(index_rows)
    stats["total_values"] = sum(x["value_count"] for x in index_rows)
    stats["total_size_bytes"] = sum(x["sample_size_bytes"] for x in index_rows)
    stats["zero_length_dropped"] = sum(x["zero_length_dropped"] for x in stats["files"])
    stats["duplicate_read_ids"] = sum(x["duplicate_read_ids"] for x in stats["files"])
    with open(os.path.join(fdir, "ingest_stats.json"), "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=1)
    print(f"build_done samples={stats['sample_count']} values={stats['total_values']} bytes={stats['total_size_bytes']} "
          f"zeros_dropped={stats['zero_length_dropped']} duplicate_read_ids={stats['duplicate_read_ids']}")


if __name__ == "__main__":
    main()
