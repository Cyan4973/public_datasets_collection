#!/usr/bin/env python3
"""Build uint8 Forel-Ule samples from the locally fetched HDF5 byte ranges.

usage: fu_build.py DATA_ROOT RECIPE_DIR

For each month of months.tsv: walk the HDF5 metadata (fu_h5.locate_fu),
require the positions pinned in months.tsv, inflate the single FU chunk,
require its SHA-256 to equal the one recorded by download.sh (and the pinned
one when months.tsv has it), convert float32 -> uint8 (exact integers 0..21
kept, NaN -> 255, anything else fatal) in stored row-major order
(time=1, lat=4320 north->south, lon=8640 west->east), and write
samples/<id>/forel_ule_index_u8/<YYYYMM>.bin plus the sample index.
"""
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fu_h5  # noqa: E402

DATASET_ID = "pangaea_pitarch2019_occci_monthly_forel_ule_index_u8"
SERIES_ID = "forel_ule_index_u8"
FILL_WARN = 0.80


def main(data_root, recipe_dir):
    pinned = fu_h5.load_pinned(os.path.join(recipe_dir, "months.tsv"))
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    recorded = {}
    with open(os.path.join(dl, "chunks.sha256"), encoding="utf-8") as fh:
        for line in fh:
            sha, month = line.split()
            recorded[month] = sha
    if set(recorded) != set(pinned):
        raise SystemExit("FATAL: chunks.sha256 does not cover exactly the pinned months")
    out_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(data_root, "index", DATASET_ID)
    flt_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, flt_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(out_dir):
        if name.endswith(".bin") and name[:-4] not in pinned:
            os.remove(os.path.join(out_dir, name))
    rows = []
    stats = {}
    warnings = []
    for month in sorted(pinned):
        rec = pinned[month]
        fb = int(rec["file_bytes"])
        sp = fu_h5.Sparse.from_dir(os.path.join(dl, "ranges", month))
        info = fu_h5.locate_fu(sp, fb)
        for key in ("fu_ohdr_addr", "btree_addr", "chunk_addr", "chunk_bytes"):
            if info[key] != int(rec[key]):
                raise SystemExit(f"FATAL: {month} {key} {info[key]} != pinned {rec[key]}")
        comp, raw = fu_h5.inflate_chunk(sp, info)
        sha = hashlib.sha256(comp).hexdigest()
        if sha != recorded[month]:
            raise SystemExit(f"FATAL: {month} chunk sha256 {sha} != recorded {recorded[month]}")
        if rec.get("chunk_sha256", "-") not in ("-", "", sha):
            raise SystemExit(f"FATAL: {month} chunk sha256 {sha} != pinned {rec['chunk_sha256']}")
        out, hist = fu_h5.convert(raw)
        n = len(out)
        miss = hist[fu_h5.MISSING_U8]
        valid_codes = [k for k in range(fu_h5.FU_MAX + 1) if hist[k]]
        if n - miss < 1_000_000 or len(valid_codes) < 10:
            raise SystemExit(f"FATAL: {month} is degenerate ({n - miss} valid, {len(valid_codes)} classes)")
        frac = miss / n
        if frac >= FILL_WARN:
            warnings.append(f"{month}: missing fraction {frac:.4f} >= {FILL_WARN}")
        path = os.path.join(out_dir, f"{month}.bin")
        tmp = path + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(out)
        os.replace(tmp, path)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": os.path.relpath(path, data_root),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": n,
            "value_count": n,
            "shape": list(fu_h5.SHAPE),
            "axes": ["time", "lat (89.979N -> 89.979S)", "lon (-179.979 -> 179.979)"],
            "month": f"{month[:4]}-{month[4:]}",
            "source_file": rec["file_name"],
            "source_chunk_sha256": sha,
            "missing_value": fu_h5.MISSING_U8,
            "missing_count": miss,
            "missing_fraction": round(frac, 6),
            "valid_min": min(valid_codes),
            "valid_max": max(valid_codes),
            "min": min(valid_codes),
            "max": fu_h5.MISSING_U8 if miss else max(valid_codes),
            "distinct_values": len(valid_codes) + (1 if miss else 0),
            "sha256": hashlib.sha256(out).hexdigest(),
        })
        stats[month] = {"missing_fraction": round(frac, 6),
                        "histogram": {str(k): hist[k] for k in range(256) if hist[k]},
                        "chunk_bytes": info["chunk_bytes"]}
        print(f"{month}: {n} values, missing {frac:.4f}, FU {min(valid_codes)}..{max(valid_codes)} "
              f"({len(valid_codes)} classes)", flush=True)
    tmp = os.path.join(idx_dir, "samples.jsonl.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(tmp, os.path.join(idx_dir, "samples.jsonl"))
    with open(os.path.join(flt_dir, "build_stats.json"), "w", encoding="utf-8") as fh:
        json.dump({"months": stats, "warnings": warnings,
                   "total_bytes": sum(r["sample_size_bytes"] for r in rows),
                   "sample_count": len(rows)}, fh, indent=1, sort_keys=True)
    for w in warnings:
        print("WARNING:", w)
    print(f"built {len(rows)} samples, {sum(r['sample_size_bytes'] for r in rows)} bytes")


if __name__ == "__main__":
    try:
        main(sys.argv[1], sys.argv[2])
    except (fu_h5.H5Error, fu_h5.Need) as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        sys.exit(1)
