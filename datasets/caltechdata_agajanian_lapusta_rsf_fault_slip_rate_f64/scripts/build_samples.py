"""Build the vdat slip-rate samples from the locally extracted MAT v5 members.

Usage: build_samples.py <selection.tsv> <mat_dir> <samples_dir> <index.jsonl>
                        <stats.json> <dataset_id> <series_id> <data_root>

One sample per (case, station) MAT file: the miDOUBLE real part of the
variable named 'vdat' (rows = along-line positions, cols = output snapshots),
copied byte-for-byte in its stored MATLAB column-major order (each snapshot's
along-line profile is contiguous), little-endian float64.
"""
import collections
import hashlib
import json
import math
import os
import struct
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mat5z  # noqa: E402
import zipcd  # noqa: E402

PLATE_RATE = 1e-9
# Downloaded and CRC-checked, but not emitted: in the quasi-dynamic case the
# fault is mirror-symmetric about the centre line and nothing breaks the
# symmetry, so station 3 (z = +1.125 h*) is a near-copy of station 2
# (z = -1.125 h*): log10 correlation 1.00, mean |difference| 0.02 decades.
# In the 12 other cases the two stations differ (r ~0.8, ~0.45 decades).
EXCLUDED = {("dynamics", "qd", "3")}


def main():
    (sel_path, mat_dir, samples_dir, index_path, stats_path, dataset_id, series_id,
     data_root) = sys.argv[1:9]
    if sys.byteorder != "little":
        raise SystemExit("this builder assumes a little-endian host")
    rows = zipcd.read_selection(sel_path)
    if len(rows) != 39:
        raise SystemExit(f"selection has {len(rows)} rows, expected 39")
    out_dir = os.path.join(samples_dir, series_id)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.dirname(index_path), exist_ok=True)
    os.makedirs(os.path.dirname(stats_path), exist_ok=True)
    index_rows, stats = [], []
    for r in rows:
        if (r["group"], r["case"], r["station"]) in EXCLUDED:
            continue
        stem = f"{r['group']}__{r['case']}__stn{r['station']}"
        mat_path = os.path.join(mat_dir, stem + ".mat")
        buf = open(mat_path, "rb").read()
        if len(buf) != int(r["usize"]) or (zlib.crc32(buf) & 0xFFFFFFFF) != int(r["crc32"]):
            raise SystemExit(f"{stem}: local MAT size/CRC-32 does not match the pinned central directory")
        header, v, allv = mat5z.get_variable(buf, "vdat")
        if v["class"] != "double" or v["data_type"] != 9:
            raise SystemExit(f"{stem}: vdat class {v['class']} stored as MAT type {v['data_type']}, expected double/miDOUBLE")
        nrow, ncol = int(r["vdat_rows"]), int(r["vdat_cols"])
        if v["dims"] != [nrow, ncol]:
            raise SystemExit(f"{stem}: vdat dims {v['dims']} != pinned {[nrow, ncol]}")
        data = v["data"]
        n = nrow * ncol
        vals = struct.unpack(f"<{n}d", data)
        bad = sum(1 for x in vals if not (math.isfinite(x) and x > 0.0))
        if bad:
            raise SystemExit(f"{stem}: {bad} non-finite or non-positive slip-rate values")
        counts = collections.Counter(vals)
        mode_val, mode_n = counts.most_common(1)[0]
        vmin, vmax = min(vals), max(vals)
        if vmin == vmax:
            raise SystemExit(f"{stem}: constant vdat")
        rel = os.path.join("samples", dataset_id, series_id, stem + ".f64")
        dst = os.path.join(data_root, rel)
        with open(dst + ".tmp", "wb") as f:
            f.write(data)
        os.replace(dst + ".tmp", dst)
        sha = hashlib.sha256(data).hexdigest()
        idx = {
            "dataset_id": dataset_id,
            "series_id": series_id,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(data),
            "value_count": n,
            "case_group": r["group"],
            "case": r["case"],
            "station": int(r["station"]),
            "source_member": r["member"],
            "vdat_dims": [nrow, ncol],
            "storage_order": "column_major_position_fastest",
            "min": vmin,
            "max": vmax,
            "distinct_values": len(counts),
            "mode_value": mode_val,
            "mode_fraction": round(mode_n / n, 6),
            "plate_rate_fraction": round(counts.get(PLATE_RATE, 0) / n, 6),
            "sha256": sha,
        }
        index_rows.append(idx)
        stats.append({"sample": stem, "mat_header": header,
                      "variables": [[x["name"], x["class"], x["dims"]] for x in allv],
                      "values": n, "min": vmin, "max": vmax,
                      "mode_fraction": idx["mode_fraction"],
                      "plate_rate_fraction": idx["plate_rate_fraction"],
                      "distinct_fraction": round(len(counts) / n, 6)})
        print(f"{stem}: vdat {nrow}x{ncol} min={vmin:.4g} max={vmax:.4g} "
              f"plate_rate={idx['plate_rate_fraction']:.3f} mode={idx['mode_fraction']:.3f} "
              f"distinct={len(counts) / n:.3f}")
    with open(index_path + ".tmp", "w") as f:
        for idx in index_rows:
            f.write(json.dumps(idx, sort_keys=True) + "\n")
    os.replace(index_path + ".tmp", index_path)
    total_vals = sum(i["value_count"] for i in index_rows)
    total_bytes = sum(i["sample_size_bytes"] for i in index_rows)
    with open(stats_path, "w") as f:
        json.dump({"samples": len(index_rows), "values": total_vals, "bytes": total_bytes,
                   "dropped": [], "per_sample": stats}, f, indent=1)
    print(f"built samples={len(index_rows)} values={total_vals} bytes={total_bytes}")


if __name__ == "__main__":
    main()
