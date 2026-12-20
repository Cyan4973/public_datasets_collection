#!/usr/bin/env python3
"""Decode the pinned N blocks into one raw little-endian uint32 sample per box."""
import argparse
import collections
import csv
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import abacus_asdf  # noqa: E402

DATASET_ID = "desi_abacussummit_small_compaso_halo_npart_u32"
SERIES_ID = "compaso_l1_halo_npart_u32"
MIN_L1_HALO_NP = 35


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--pins", required=True)
    a = ap.parse_args()
    if sys.byteorder != "little":
        sys.exit("FATAL: big-endian host not supported")
    root = a.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idir = os.path.join(root, "index", DATASET_ID)
    fdir = os.path.join(root, "filtered", DATASET_ID)
    for d in (sdir, idir, fdir):
        os.makedirs(d, exist_ok=True)
    for f in os.listdir(sdir):
        os.remove(os.path.join(sdir, f))
    rows = list(csv.DictReader(open(a.pins), delimiter="\t"))
    index = []
    stats = []
    for r in rows:
        box = r["box"]
        n = int(r["n_halos"])
        buf = open(os.path.join(dl, f"{box}.N.block"), "rb").read()
        if len(buf) != int(r["block_bytes"]):
            sys.exit(f"FATAL: {box} block size {len(buf)} != pinned {r['block_bytes']}")
        raw, hdr, nchunks = abacus_asdf.decode_block_range(buf, n)
        if hdr["checksum"] != r["block_md5"]:
            sys.exit(f"FATAL: {box} block checksum differs from pin")
        v = memoryview(raw).cast("I")
        mn, mx = min(v), max(v)
        if len(v) != n:
            sys.exit(f"FATAL: {box} value count {len(v)} != {n}")
        if mn < MIN_L1_HALO_NP:
            sys.exit(f"FATAL: {box} min {mn} < {MIN_L1_HALO_NP} (also rules out zeros)")
        if mx <= 65535:
            sys.exit(f"FATAL: {box} max {mx} does not exceed the uint16 range")
        cnt = collections.Counter(v)
        top_val, top_n = cnt.most_common(1)[0]
        if top_n / n >= 0.80 or len(cnt) < 1000:
            sys.exit(f"FATAL: {box} degenerate (top share {top_n / n:.3f}, distinct {len(cnt)})")
        above16 = sum(c for val, c in cnt.items() if val > 65535)
        out = os.path.join(sdir, f"{box}_z0.500.u32")
        with open(out + ".tmp", "wb") as fh:
            fh.write(raw)
        os.replace(out + ".tmp", out)
        rel = os.path.relpath(out, root)
        index.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(raw),
            "value_count": n,
            "source_box": box,
            "redshift": 0.5,
            "source_url": r["url"],
            "source_block_offset": int(r["block_offset"]),
            "asdf_block_md5": hdr["checksum"],
            "blosc_chunks": nchunks,
            "min": mn,
            "max": mx,
            "distinct_values": len(cnt),
            "most_common_value": top_val,
            "most_common_share": round(top_n / n, 6),
            "values_above_65535": above16,
        })
        stats.append({"box": box, "n": n, "min": mn, "max": mx, "distinct": len(cnt),
                      "above_65535": above16, "md5": hashlib.md5(raw).hexdigest()})
        print(f"sample box={box} n={n} min={mn} max={mx} distinct={len(cnt)} above_u16={above16} "
              f"top={top_val}:{top_n / n:.4f}")
    with open(os.path.join(idir, "samples.jsonl.tmp"), "w") as fh:
        for row in index:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(os.path.join(idir, "samples.jsonl.tmp"), os.path.join(idir, "samples.jsonl"))
    total_vals = sum(s["n"] for s in stats)
    summary = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "samples": len(stats),
               "values": total_vals, "bytes": 4 * total_vals, "per_box": stats}
    with open(os.path.join(fdir, "ingest_stats.json"), "w") as fh:
        json.dump(summary, fh, indent=1)
    print(f"build_summary samples={len(stats)} values={total_vals} bytes={4 * total_vals}")


if __name__ == "__main__":
    main()
