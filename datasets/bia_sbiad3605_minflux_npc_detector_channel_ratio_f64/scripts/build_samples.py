"""Build final-iteration MINFLUX dcr samples from the locally fetched ranges.

Usage: build_samples.py <selection.tsv> <download_dir> <samples_dir> <index.jsonl>
                        <stats.json> <dataset_id> <series_id> <data_root>
"""
import hashlib
import json
import math
import os
import sys
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mat5  # noqa: E402
import schema  # noqa: E402
from fetch_helpers import bulk_ranges, fragments_from_blob, load_selection, stem  # noqa: E402

MIN_VALUES = 1000


def main():
    sel, dl, samples_dir, index_path, stats_path, dataset_id, series_id, data_root = sys.argv[1:9]
    if sys.byteorder != "little":
        raise SystemExit("FATAL: build expects a little-endian host")
    out_dir = os.path.join(samples_dir, series_id)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.dirname(index_path), exist_ok=True)
    os.makedirs(os.path.dirname(stats_path), exist_ok=True)
    rows_out, stats = [], {"files": [], "dropped": []}
    for r in load_selection(sel):
        fdir = os.path.join(dl, "mat", stem(r["file_name"]))
        blob = open(os.path.join(fdir, "headers.bin"), "rb").read()
        frags = fragments_from_blob(r, blob)
        bulk = {}
        for fn, (off, ln) in bulk_ranges(r).items():
            data = open(os.path.join(fdir, fn), "rb").read()
            if len(data) != ln:
                raise SystemExit(f"FATAL: {fdir}/{fn} has {len(data)} bytes, expected {ln}")
            frags[off] = data
            bulk[fn] = data
        sr = mat5.SparseReader(frags, r["file_size"])
        w = schema.walk(sr, r["file_size"])  # re-walk the MAT chain from the fetched headers
        if (w["n"], w["k"], w["itr_last"][0], w["dcr_last"][0], w["vld"][0]) != (
                r["n"], r["k"], r["itr_last_offset"], r["dcr_last_offset"], r["vld_offset"]):
            raise SystemExit(f"FATAL: {r['file_name']}: re-walked offsets differ from the selection pin")
        n = w["n"]
        itr = schema.unpack_le("i", sr.read(*w["itr_last"]))
        if set(itr) != {9}:
            raise SystemExit(f"FATAL: {r['file_name']}: final column is not iteration 9")
        vld = sr.read(*w["vld"])
        if set(vld) - {0, 1}:
            raise SystemExit(f"FATAL: {r['file_name']}: vld not in {{0,1}}")
        dcr = schema.unpack_le("d", sr.read(*w["dcr_last"]))
        out = array("d", (x for x, v in zip(dcr, vld) if v == 1))
        for x in out:
            if not (math.isfinite(x) and 0.0 <= x <= 1.0):
                raise SystemExit(f"FATAL: {r['file_name']}: valid localization with dcr {x!r}")
        rec = {"file_name": r["file_name"], "treatment": r["treatment"], "n_localizations": n,
               "n_valid": len(out), "k_columns": w["k"]}
        if len(out) < MIN_VALUES:
            stats["dropped"].append({**rec, "reason": f"fewer than {MIN_VALUES} valid values"})
            continue
        payload = out.tobytes()
        name = f"{r['treatment']}__{stem(r['file_name'])}.f64"
        path = os.path.join(out_dir, name)
        with open(path + ".part", "wb") as f:
            f.write(payload)
        os.replace(path + ".part", path)
        distinct = len(set(out))
        row = {
            "dataset_id": dataset_id,
            "series_id": series_id,
            "sample_path": os.path.relpath(path, data_root),
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": len(out),
            "treatment": r["treatment"],
            "source_file": r["rel_path"],
            "source_field": "itr.dcr[:, K-1] where vld == 1",
            "n_localizations": n,
            "n_valid": len(out),
            "k_columns": w["k"],
            "final_iteration_index": 9,
            "min": min(out),
            "max": max(out),
            "distinct_values": distinct,
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        rows_out.append(row)
        stats["files"].append({**rec, "distinct_values": distinct, "min": row["min"], "max": row["max"]})
        print(f"sample {name} values={len(out)} valid_frac={len(out) / n:.4f} distinct={distinct} "
              f"range=[{row['min']:.6f},{row['max']:.6f}]", flush=True)
    with open(index_path + ".part", "w", encoding="utf-8") as f:
        for row in rows_out:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(index_path + ".part", index_path)
    stats["sample_count"] = len(rows_out)
    stats["total_values"] = sum(r["value_count"] for r in rows_out)
    stats["total_size_bytes"] = sum(r["sample_size_bytes"] for r in rows_out)
    vc = sorted(r["value_count"] for r in rows_out)
    stats["median_values"] = vc[len(vc) // 2] if vc else 0
    with open(stats_path, "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=1, sort_keys=True)
    print(f"build_summary samples={stats['sample_count']} values={stats['total_values']} "
          f"bytes={stats['total_size_bytes']} dropped={len(stats['dropped'])}")


if __name__ == "__main__":
    main()
