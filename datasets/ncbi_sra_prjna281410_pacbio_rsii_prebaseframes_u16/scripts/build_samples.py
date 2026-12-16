#!/usr/bin/env python3
"""Build one little-endian uint16 sample per selected ZMW polymerase read.

Local only: re-walks the cached bax.h5 byte ranges of each pinned run,
re-derives the ZMW selection and chunk list (must match plan.json and the
sources.tsv pins), inflates the PreBaseFrames chunks and slices each
selected ZMW at its cumulative-NumEvent offset.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bax_plan as P  # noqa: E402
import h5range as H  # noqa: E402

DATASET_ID = "ncbi_sra_prjna281410_pacbio_rsii_prebaseframes_u16"
SERIES_ID = "prebaseframes_u16"


def load_sources(path):
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def build_run(data_root: Path, src, out_dir: Path, rows, stats):
    run = src["run_accession"]
    base = data_root / "downloads" / DATASET_ID / run
    size = int(src["size_bytes"])
    plan_json = json.loads((base / "plan.json").read_text())
    result = P.plan(base / "ranges", size, decode=False)
    for key in ("chunk_list_sha256", "selected_values", "chunk_count"):
        if str(result[key]) != str(src[key]) or str(plan_json[key]) != str(src[key]):
            raise SystemExit(f"{run}: {key} drift build={result[key]} plan={plan_json[key]} pin={src[key]}")
    if result["selected"] != plan_json["selected"]:
        raise SystemExit(f"{run}: selection differs from plan.json")

    f = H.H5File(H.RangeStore(base / "ranges", size))
    pbf = f.dataset(P.P_PBF)
    cl = pbf.chunk_dims[0]
    chunks = {c[0] // cl: c for c in P.needed_chunks(f, pbf, result["selected"])}
    cache_key, cache_val = None, None

    def chunk(k):
        nonlocal cache_key, cache_val
        if k != cache_key:
            _o, addr, sz, fm = chunks[k]
            cache_key, cache_val = k, f.decode_chunk(pbf, addr, sz, fm)
        return cache_val

    hist_zero = 0
    hist_sat = 0
    vmin, vmax = 65535, 0
    for pick in result["selected"]:
        start, n = pick["offset"], pick["num_event"]
        buf = bytearray()
        pos = start
        while pos < start + n:
            k = pos // cl
            lo = pos - k * cl
            hi = min(cl, start + n - k * cl)
            buf += chunk(k)[2 * lo: 2 * hi]
            pos = k * cl + hi
        if len(buf) != 2 * n:
            raise SystemExit(f"{run} hole {pick['hole_number']}: sliced {len(buf)} bytes, want {2 * n}")
        vals = struct.unpack(f"<{n}H", buf)
        smin, smax = min(vals), max(vals)
        if smin == smax:
            raise SystemExit(f"{run} hole {pick['hole_number']}: constant sample")
        vmin, vmax = min(vmin, smin), max(vmax, smax)
        hist_zero += vals.count(0)
        hist_sat += vals.count(65535)
        name = f"{run}_hole{pick['hole_number']:05d}.bin"
        (out_dir / name).write_bytes(buf)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": 2 * n,
            "value_count": n,
            "run_accession": run,
            "hole_number": pick["hole_number"],
            "value_offset": start,
            "min": smin,
            "max": smax,
            "sha256": hashlib.sha256(buf).hexdigest(),
        })
    stats[run] = {
        "samples": len(result["selected"]),
        "values": result["selected_values"],
        "zero_values": hist_zero,
        "saturated_65535": hist_sat,
        "min": vmin,
        "max": vmax,
        "last_hole": result["selected"][-1]["hole_number"],
        "chunk_count": result["chunk_count"],
        "chunk_list_sha256": result["chunk_list_sha256"],
    }
    print(f"{run}: samples={len(result['selected'])} values={result['selected_values']} "
          f"zeros={hist_zero / result['selected_values']:.4f} sat={hist_sat} max={vmax}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--sources", required=True)
    a = ap.parse_args()
    data_root = Path(a.data_root)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    rows, stats = [], {}
    for src in load_sources(a.sources):
        build_run(data_root, src, out_dir, rows, stats)
    idx_dir = data_root / "index" / DATASET_ID
    idx_dir.mkdir(parents=True, exist_ok=True)
    with (idx_dir / "samples.jsonl").open("w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    filt = data_root / "filtered" / DATASET_ID
    filt.mkdir(parents=True, exist_ok=True)
    total_vals = sum(r["value_count"] for r in rows)
    summary = {
        "sample_count": len(rows),
        "total_values": total_vals,
        "total_size_bytes": 2 * total_vals,
        "zero_fraction": sum(s["zero_values"] for s in stats.values()) / total_vals,
        "runs": stats,
    }
    (filt / "build_stats.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(f"built samples={len(rows)} values={total_vals} bytes={2 * total_vals} "
          f"zero_fraction={summary['zero_fraction']:.4f}")


if __name__ == "__main__":
    main()
