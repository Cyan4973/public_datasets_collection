#!/usr/bin/env python3
"""Decode the 25 pinned LightCone0 rv files and emit the rvint x column as raw little-endian int32 samples."""
import argparse
import csv
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import abacus_rv  # noqa: E402

DATASET_ID = "desi_abacussummit_base_lightcone_rvint_x_word_i32"
SERIES_ID = "lightcone0_particle_rvint_x_word_i32"
STEP = 1090
POS_LIMIT = 520_000
ORIGIN_X_HMPC = -990.0  # LightCone0 origin (header LightConeOrigins[0:3])
BOX_HMPC = 2000.0


def pos_upper_bound(cdist_hmpc):
    """Largest x position (word >> 12, unit box * 1e6) a LightCone0 shell of radius
    ~cdist can reach inside the box, with 25 Mpc/h margin for the step width."""
    return int((ORIGIN_X_HMPC + cdist_hmpc + 25.0) / BOX_HMPC * 1e6)


def stream_stats(v):
    """Stats over the stored int32 values (and their documented bit fields)."""
    n = len(v)
    s = sorted(v)
    distinct = 1
    top_val, top_n, run = s[0], 1, 1
    for i in range(1, n):
        if s[i] == s[i - 1]:
            run += 1
        else:
            distinct += 1
            run = 1
        if run > top_n:
            top_n, top_val = run, s[i]
    vel = sorted(w & 4095 for w in v)
    return {"min": s[0], "max": s[-1], "pos_min": s[0] >> 12, "pos_max": s[-1] >> 12,
            "vel_code_min": vel[0], "vel_code_max": vel[-1], "vel_code_median": vel[n // 2],
            "distinct_values": distinct, "most_common_value": top_val,
            "most_common_share": round(top_n / n, 6),
            "negative_count": sum(1 for w in v if w < 0)}


def check(box, s, cdist):
    if not (-POS_LIMIT <= s["pos_min"] <= s["pos_max"] <= POS_LIMIT):
        sys.exit(f"FATAL: {box} position range {s['pos_min']}..{s['pos_max']} outside +-{POS_LIMIT}")
    if s["pos_max"] > pos_upper_bound(cdist):
        sys.exit(f"FATAL: {box} pos_max {s['pos_max']} beyond the LightCone0 shell bound {pos_upper_bound(cdist)}")
    if max(abs(s["min"]), abs(s["max"])) < (1 << 30):
        sys.exit(f"FATAL: {box} words do not use the upper bits ({s['min']}..{s['max']})")
    if s["distinct_values"] < 1000 or s["most_common_share"] >= 0.80 or s["min"] == s["max"]:
        sys.exit(f"FATAL: {box} degenerate stream {s}")
    if s["pos_max"] - s["pos_min"] < 1000 or s["vel_code_max"] - s["vel_code_min"] < 100:
        sys.exit(f"FATAL: {box} degenerate position/velocity fields {s}")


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
        n = int(r["n_rows"])
        path = os.path.join(dl, f"{box}_LightCone0_rv_Step{STEP}.asdf")
        buf = open(path, "rb").read()
        if len(buf) != int(r["file_bytes"]):
            sys.exit(f"FATAL: {box} file size {len(buf)} != pinned {r['file_bytes']}")
        raw, facts = abacus_rv.decode_file(buf)
        if facts["n"] != n or facts["block"]["checksum"] != r["block_md5"]:
            sys.exit(f"FATAL: {box} decoded n/MD5 differ from pins")
        h = facts["header"]
        if h.get("SimName") != box or h.get("FullStepNumber") != str(STEP) or h.get("OutputType") != "LightCone":
            sys.exit(f"FATAL: {box} header SimName/FullStepNumber/OutputType differ")
        del buf
        xb = abacus_rv.x_column(raw)
        del raw
        v = memoryview(xb).cast("i")
        s = stream_stats(v)
        check(box, s, float(r["coordinate_distance_hmpc"]))
        out = os.path.join(sdir, f"{box}_LightCone0_Step{STEP}_x.i32")
        with open(out + ".tmp", "wb") as fh:
            fh.write(xb)
        os.replace(out + ".tmp", out)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": os.path.relpath(out, root),
            "numeric_kind": "int",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(xb),
            "value_count": n,
            "source_box": box,
            "source_url": r["url"],
            "source_field": "data.rvint[:,0]",
            "light_cone": 0,
            "full_step_number": STEP,
            "redshift": float(r["redshift"]),
            "coordinate_distance_hmpc": float(r["coordinate_distance_hmpc"]),
            "asdf_block_md5": facts["block"]["checksum"],
            "publisher_cksum": int(r["publisher_cksum"]),
            "sample_md5": hashlib.md5(xb).hexdigest(),
            "blosc_chunks": facts["chunks"],
            "unshuffled_blosc_blocks": facts["unshuffled_blocks"],
        }
        row.update(s)
        index.append(row)
        per_box.append({"box": box, "n": n, **s})
        print(f"sample box={box} n={n} word={s['min']}..{s['max']} pos={s['pos_min']}..{s['pos_max']} "
              f"vel_code={s['vel_code_min']}..{s['vel_code_max']} (median {s['vel_code_median']}) "
              f"distinct={s['distinct_values']} negative={s['negative_count']} top_share={s['most_common_share']}")
    tmp = os.path.join(idir, "samples.jsonl.tmp")
    with open(tmp, "w") as fh:
        for row in index:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, os.path.join(idir, "samples.jsonl"))
    total = sum(p["n"] for p in per_box)
    with open(os.path.join(fdir, "ingest_stats.json"), "w") as fh:
        json.dump({"dataset_id": DATASET_ID, "series_id": SERIES_ID, "samples": len(per_box),
                   "values": total, "bytes": 4 * total,
                   "min_word": min(p["min"] for p in per_box), "max_word": max(p["max"] for p in per_box),
                   "per_box": per_box}, fh, indent=1)
    print(f"build_summary samples={len(per_box)} values={total} bytes={4 * total} "
          f"word_range={min(p['min'] for p in per_box)}..{max(p['max'] for p in per_box)}")


if __name__ == "__main__":
    main()
