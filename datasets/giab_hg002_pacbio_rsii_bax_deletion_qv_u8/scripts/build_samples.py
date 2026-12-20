#!/usr/bin/env python3
"""Build one little-endian uint8 sample per selected ZMW polymerase read and
per QV series (DeletionQV -> deletion_qv_u8, MergeQV -> merge_qv_u8).

Local only: re-walks the cached bax.h5 byte ranges of each pinned run,
re-derives the run checks, ZMW selection and chunk lists (must match
plan.json and the sources.tsv pins), inflates the QV chunks and slices each
selected ZMW at its cumulative-NumEvent offset. Values are copied unchanged.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bax_plan as P  # noqa: E402
import h5range as H  # noqa: E402

DATASET_ID = "giab_hg002_pacbio_rsii_bax_deletion_qv_u8"
PIN_COLUMNS = {
    "deletion_qv_u8": ("deletion_chunk_count", "deletion_chunk_bytes", "deletion_chunk_list_sha256"),
    "merge_qv_u8": ("merge_chunk_count", "merge_chunk_bytes", "merge_chunk_list_sha256"),
}


def load_sources(path):
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def pins_of(src):
    pins = {"selected_values": src["selected_values"], "last_selected_hole": src["last_selected_hole"],
            "n_holes": src["n_holes"], "qv_length": src["qv_length"]}
    for sid, cols in PIN_COLUMNS.items():
        for field, col in zip(("chunk_count", "chunk_bytes", "chunk_list_sha256"), cols):
            pins[f"{sid}.{field}"] = src[col]
    return pins


def build_run(data_root: Path, src, out_root: Path, rows, stats):
    run = src["run_accession"]
    base = data_root / "downloads" / DATASET_ID / run
    size = int(src["size_bytes"])
    plan_json = json.loads((base / "plan.json").read_text())
    result = P.plan(base / "ranges", size, decode=False, movie=src["movie"])
    P.pin_check(result, pins_of(src))
    if result["selected"] != plan_json["selected"] or result["series"] != plan_json["series"]:
        raise SystemExit(f"{run}: selection/chunk lists differ from plan.json")

    f = H.H5File(H.RangeStore(base / "ranges", size))
    for sid, path in P.QV_FIELDS.items():
        ds = f.dataset(path)
        cl = ds.chunk_dims[0]
        chunks = {c[0] // cl: c for c in P.needed_chunks(f, ds, result["selected"])}
        cache = {}
        hist = collections.Counter()
        out_dir = out_root / sid
        for pick in result["selected"]:
            start, n = pick["offset"], pick["num_event"]
            buf = bytearray()
            pos = start
            while pos < start + n:
                k = pos // cl
                if k not in cache:
                    cache.clear()
                    _o, addr, sz, fm = chunks[k]
                    cache[k] = f.decode_chunk(ds, addr, sz, fm)
                lo = pos - k * cl
                hi = min(cl, start + n - k * cl)
                buf += cache[k][lo:hi]
                pos = k * cl + hi
            if len(buf) != n:
                raise SystemExit(f"{run} hole {pick['hole_number']} {sid}: sliced {len(buf)} bytes, want {n}")
            counts = collections.Counter(buf)
            if len(counts) < 2:
                raise SystemExit(f"{run} hole {pick['hole_number']} {sid}: constant sample")
            hist.update(counts)
            name = f"{run}_hole{pick['hole_number']:05d}.bin"
            (out_dir / name).write_bytes(buf)
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": f"samples/{DATASET_ID}/{sid}/{name}",
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": n,
                "value_count": n,
                "run_accession": run,
                "movie": src["movie"],
                "hole_number": pick["hole_number"],
                "value_offset": start,
                "source_field": path,
                "min": min(counts),
                "max": max(counts),
                "sha256": hashlib.sha256(buf).hexdigest(),
            })
        stats.setdefault(sid, {})[run] = {
            "samples": len(result["selected"]),
            "values": result["selected_values"],
            "histogram": {str(k): hist[k] for k in sorted(hist)},
            "chunk_count": result["series"][sid]["chunk_count"],
            "chunk_list_sha256": result["series"][sid]["chunk_list_sha256"],
        }
        mode_v, mode_c = hist.most_common(1)[0]
        print(f"{run} {sid}: samples={len(result['selected'])} values={result['selected_values']} "
              f"mode={mode_v} ({mode_c / result['selected_values']:.4f}) range={min(hist)}-{max(hist)}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--sources", required=True)
    a = ap.parse_args()
    data_root = Path(a.data_root)
    out_root = data_root / "samples" / DATASET_ID
    if out_root.exists():
        shutil.rmtree(out_root)
    for sid in P.QV_FIELDS:
        (out_root / sid).mkdir(parents=True)
    rows, stats = [], {}
    for src in load_sources(a.sources):
        build_run(data_root, src, out_root, rows, stats)
    idx_dir = data_root / "index" / DATASET_ID
    idx_dir.mkdir(parents=True, exist_ok=True)
    with (idx_dir / "samples.jsonl").open("w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    filt = data_root / "filtered" / DATASET_ID
    filt.mkdir(parents=True, exist_ok=True)
    summary = {}
    for sid in P.QV_FIELDS:
        sr = [r for r in rows if r["series_id"] == sid]
        total = sum(r["value_count"] for r in sr)
        hist = collections.Counter()
        for run_stats in stats[sid].values():
            hist.update({int(k): v for k, v in run_stats["histogram"].items()})
        summary[sid] = {
            "sample_count": len(sr),
            "total_values": total,
            "total_size_bytes": total,
            "histogram": {str(k): hist[k] for k in sorted(hist)},
            "mode_share": hist.most_common(1)[0][1] / total,
            "runs": stats[sid],
        }
        print(f"built {sid}: samples={len(sr)} values={total} bytes={total} "
              f"mode={hist.most_common(1)[0][0]} share={summary[sid]['mode_share']:.4f}")
    (filt / "build_stats.json").write_text(json.dumps(summary, indent=1) + "\n")


if __name__ == "__main__":
    main()
