#!/usr/bin/env python3
"""Decode the pinned local COS FUVA rawtag files into raw little-endian float32 TIME samples."""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cos_rawtag as C  # noqa: E402

DATASET_ID = "mast_hst_cos_fuv_rawtag_photon_time_f32"
SERIES_ID = "cos_fuva_rawtag_event_time_f32"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    data = Path(args.data_dir)
    recipe = Path(args.recipe_dir)
    dl = data / "downloads" / DATASET_ID / "rawtag"
    plan_p = data / "downloads" / DATASET_ID / "download_plan.tsv"
    out_dir = data / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data / "index" / DATASET_ID
    filt_dir = data / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)

    with open(recipe / "sources.tsv", newline="") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    if not plan_p.exists():
        raise SystemExit(f"missing {plan_p}; run download.sh first")
    with open(plan_p, newline="") as fh:
        plan = {r["filename"]: r for r in csv.DictReader(fh, delimiter="\t")}

    for old in out_dir.glob("*.bin"):
        old.unlink()
    rows = []
    stats = []
    total_bytes = 0
    for src in sources:
        fn = src["filename"]
        path = dl / fn
        raw = path.read_bytes()
        if len(raw) != int(src["size_bytes"]):
            raise SystemExit(f"{fn}: size {len(raw)} != pinned {src['size_bytes']}")
        sha = hashlib.sha256(raw).hexdigest()
        if fn not in plan or plan[fn]["sha256"] != sha:
            raise SystemExit(f"{fn}: sha256 {sha} does not match download_plan.tsv")
        info = C.walk(raw, fn)
        if info["nrows"] != int(src["nevents"]) or info["data_off"] != int(src["data_offset"]):
            raise SystemExit(f"{fn}: NAXIS2/data offset differ from sources.tsv")
        le = C.time_column_le(raw, info["data_off"], info["rowlen"], info["time_off"], info["nrows"])
        vals = array.array("f")
        vals.frombytes(le)
        if sys.byteorder != "little":
            vals.byteswap()
        exptime = float(info["ev"]["EXPTIME"])
        st = C.lattice_stats(vals, exptime)
        if struct.pack(">f", vals[0]).hex() != src["first_time_f32_hex"] or \
                struct.pack(">f", vals[-1]).hex() != src["last_time_f32_hex"]:
            raise SystemExit(f"{fn}: first/last TIME differ from sources.tsv pins")
        rel = Path("samples") / DATASET_ID / SERIES_ID / (fn.replace(".fits", "") + ".f32le.bin")
        (data / rel).write_bytes(le)
        total_bytes += len(le)
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": str(rel),
            "numeric_kind": "float", "bit_width": 32, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(le), "value_count": len(vals),
            "min": vals[0], "max": vals[-1],
            "source_file": fn, "rootname": info["ev"].get("ROOTNAME", "").strip(), "proposal_id": src["proposal_id"],
            "year": int(src["year"]), "date_obs": src["date_obs"], "opt_elem": src["opt_elem"],
            "cenwave": src["cenwave"], "exptime_s": exptime, "distinct_ticks": st["distinct_ticks"],
            "mean_events_per_tick": st["mean_events_per_tick"], "source_sha256": sha,
            "sample_sha256": hashlib.sha256(le).hexdigest(),
        }
        rows.append(row)
        stats.append({k: row[k] for k in ("source_file", "value_count", "exptime_s", "distinct_ticks",
                                          "mean_events_per_tick", "min", "max")} |
                     {"max_lattice_dev_ulp": st["max_lattice_dev_ulp"]})
        print(f"sample {fn} events={len(vals)} ticks={st['distinct_ticks']} "
              f"ev_per_tick={st['mean_events_per_tick']} last={vals[-1]} exptime={exptime}")
    with open(idx_dir / "samples.jsonl", "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    (filt_dir / "ingest_stats.json").write_text(json.dumps(
        {"samples": len(rows), "total_bytes": total_bytes, "values": total_bytes // 4, "files": stats}, indent=1))
    print(f"built samples={len(rows)} bytes={total_bytes} values={total_bytes // 4}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except C.RawtagError as exc:
        print(f"build failed: {exc}", file=sys.stderr)
        sys.exit(3)
