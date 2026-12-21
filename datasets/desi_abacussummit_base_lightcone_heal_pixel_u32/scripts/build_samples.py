#!/usr/bin/env python3
"""Decode the 25 pinned LightCone0 heal files into raw little-endian uint32 samples."""
import argparse
import collections
import csv
import json
import operator
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import abacus_heal  # noqa: E402

DATASET_ID = "desi_abacussummit_base_lightcone_heal_pixel_u32"
SERIES_ID = "lightcone0_particle_healpix_pixel_u32"
NPIX = 12 * 16384 * 16384


def stream_stats(v):
    n = len(v)
    mn, mx = min(v), max(v)
    cnt = collections.Counter(v)
    top_val, top_n = cnt.most_common(1)[0]
    zeros = sum(map(operator.eq, v[1:], v[:-1]))
    descents = sum(map(operator.lt, v[1:], v[:-1]))
    return {"min": mn, "max": mx, "distinct_values": len(cnt), "most_common_value": top_val,
            "most_common_share": round(top_n / n, 6), "zero_delta_count": zeros,
            "descent_count": descents}


def check(box, n, s):
    if s["max"] >= NPIX:
        sys.exit(f"FATAL: {box} pixel {s['max']} >= 12*16384^2")
    if s["max"] <= 65535:
        sys.exit(f"FATAL: {box} max {s['max']} fits in uint16")
    if s["distinct_values"] < 1000 or s["most_common_share"] >= 0.80 or s["min"] == s["max"]:
        sys.exit(f"FATAL: {box} degenerate stream {s}")
    if s["descent_count"] < 1 or s["zero_delta_count"] + s["descent_count"] >= n - 1:
        sys.exit(f"FATAL: {box} not a per-slab sorted pixel stream {s}")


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
    if len(rows) != 25:
        sys.exit(f"FATAL: expected 25 pinned boxes, got {len(rows)}")
    index = []
    per_box = []
    for r in rows:
        box = r["box"]
        n = int(r["n_values"])
        path = os.path.join(dl, f"{box}_LightCone0_heal_Step0440.asdf")
        buf = open(path, "rb").read()
        if len(buf) != int(r["file_bytes"]):
            sys.exit(f"FATAL: {box} file size {len(buf)} != pinned {r['file_bytes']}")
        raw, facts = abacus_heal.decode_file(buf)
        if facts["n"] != n or facts["block"]["checksum"] != r["block_md5"]:
            sys.exit(f"FATAL: {box} decoded n/MD5 differ from pins")
        if facts["header"].get("SimName") != box or facts["header"].get("FullStepNumber") != "440":
            sys.exit(f"FATAL: {box} header SimName/FullStepNumber differ")
        v = memoryview(raw).cast("I")
        s = stream_stats(v)
        check(box, n, s)
        out = os.path.join(sdir, f"{box}_LightCone0_Step0440.u32")
        with open(out + ".tmp", "wb") as fh:
            fh.write(raw)
        os.replace(out + ".tmp", out)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": os.path.relpath(out, root),
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(raw),
            "value_count": n,
            "source_box": box,
            "source_url": r["url"],
            "light_cone": 0,
            "full_step_number": 440,
            "redshift": float(r["redshift"]),
            "asdf_block_md5": facts["block"]["checksum"],
            "blosc_chunks": facts["chunks"],
        }
        row.update(s)
        index.append(row)
        per_box.append({"box": box, "n": n, **s})
        print(f"sample box={box} n={n} min={s['min']} max={s['max']} distinct={s['distinct_values']} "
              f"zero_delta={s['zero_delta_count'] / n:.4f} descents={s['descent_count']} "
              f"top_share={s['most_common_share']}")
    tmp = os.path.join(idir, "samples.jsonl.tmp")
    with open(tmp, "w") as fh:
        for row in index:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, os.path.join(idir, "samples.jsonl"))
    total = sum(p["n"] for p in per_box)
    with open(os.path.join(fdir, "ingest_stats.json"), "w") as fh:
        json.dump({"dataset_id": DATASET_ID, "series_id": SERIES_ID, "samples": len(per_box),
                   "values": total, "bytes": 4 * total,
                   "max_pixel": max(p["max"] for p in per_box),
                   "min_pixel": min(p["min"] for p in per_box), "per_box": per_box}, fh, indent=1)
    print(f"build_summary samples={len(per_box)} values={total} bytes={4 * total} "
          f"pixel_range={min(p['min'] for p in per_box)}..{max(p['max'] for p in per_box)}")


if __name__ == "__main__":
    main()
