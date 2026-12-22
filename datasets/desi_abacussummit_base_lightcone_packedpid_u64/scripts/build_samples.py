#!/usr/bin/env python3
"""Decode the 25 pinned LightCone0 pid files and emit packedpid as raw little-endian uint64 samples."""
import argparse
import csv
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import abacus_pid  # noqa: E402

DATASET_ID = "desi_abacussummit_base_lightcone_packedpid_u64"
SERIES_ID = "lightcone0_particle_packedpid_u64"
STEP = 460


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
        path = os.path.join(dl, f"{box}_LightCone0_pid_Step{STEP:04d}.asdf")
        buf = open(path, "rb").read()
        if len(buf) != int(r["file_bytes"]):
            sys.exit(f"FATAL: {box} file size {len(buf)} != pinned {r['file_bytes']}")
        raw, facts = abacus_pid.decode_file(buf)
        del buf
        if facts["n"] != n or facts["block"]["checksum"] != r["block_md5"]:
            sys.exit(f"FATAL: {box} decoded n/MD5 differ from pins")
        h = facts["header"]
        if h.get("SimName") != box or h.get("FullStepNumber") != str(STEP) or h.get("OutputType") != "LightCone" \
                or h.get("ppd") != "6912.0" or h.get("Redshift") != r["redshift"]:
            sys.exit(f"FATAL: {box} header SimName/FullStepNumber/OutputType/ppd/Redshift differ")
        s = abacus_pid.field_stats(raw)
        try:
            abacus_pid.check_fields(s, n)
        except ValueError as e:
            sys.exit(f"FATAL: {box}: {e}")
        out = os.path.join(sdir, f"{box}_LightCone0_Step{STEP:04d}_packedpid.u64")
        with open(out + ".tmp", "wb") as fh:
            fh.write(raw)
        os.replace(out + ".tmp", out)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": os.path.relpath(out, root),
            "numeric_kind": "uint",
            "bit_width": 64,
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(raw),
            "value_count": n,
            "source_box": box,
            "source_url": r["url"],
            "source_field": "data.packedpid",
            "light_cone": 0,
            "full_step_number": STEP,
            "redshift": float(r["redshift"]),
            "coordinate_distance_hmpc": float(r["coordinate_distance_hmpc"]),
            "asdf_block_md5": facts["block"]["checksum"],
            "publisher_cksum": int(r["publisher_cksum"]),
            "sample_md5": hashlib.md5(raw).hexdigest(),
            "blosc_chunks": facts["chunks"],
            "unshuffled_blosc_blocks": facts["unshuffled_blocks"],
        }
        row.update(s)
        index.append(row)
        per_box.append({"box": box, "n": n, "redshift": float(r["redshift"]), **s})
        print(f"sample box={box} z={r['redshift']} n={n} word={s['min']}..{s['max']} "
              f"x={s['x_index_min']}..{s['x_index_max']} y={s['y_index_min']}..{s['y_index_max']} "
              f"z={s['z_index_min']}..{s['z_index_max']} tagged={s['tagged_count']} "
              f"dens_code={s['density_code_min']}..{s['density_code_max']} (median {s['density_code_median']}, "
              f"{s['density_code_distinct']} distinct, top share {s['density_code_top_share']}) "
              f"distinct_words={s['distinct_values']} chunks={facts['chunks']} unshuffled={facts['unshuffled_blocks']}")
        del raw
    tmp = os.path.join(idir, "samples.jsonl.tmp")
    with open(tmp, "w") as fh:
        for row in index:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, os.path.join(idir, "samples.jsonl"))
    total = sum(p["n"] for p in per_box)
    with open(os.path.join(fdir, "ingest_stats.json"), "w") as fh:
        json.dump({"dataset_id": DATASET_ID, "series_id": SERIES_ID, "samples": len(per_box),
                   "values": total, "bytes": 8 * total,
                   "min_word": min(p["min"] for p in per_box), "max_word": max(p["max"] for p in per_box),
                   "per_box": per_box}, fh, indent=1)
    print(f"build_summary samples={len(per_box)} values={total} bytes={8 * total} "
          f"word_range={min(p['min'] for p in per_box)}..{max(p['max'] for p in per_box)}")


if __name__ == "__main__":
    main()
