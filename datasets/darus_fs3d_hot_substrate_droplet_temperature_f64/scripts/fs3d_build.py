#!/usr/bin/env python3
"""Build the FS3D hot-substrate temperature samples from the local byte ranges.

Local files only.  For every snapshot in files.tsv (temp0001..temp0010): walk
the HDF5 metadata from the downloaded head/tail ranges (fs3d_h5, fail closed),
cross-check the root attribute t with fs3d.xmf when the snapshot is listed
there, derive the four chunk byte ranges of the axis-0 window [184, 200) from
the chunked layout + chunk B-tree, re-interleave them into C order
(16, 512, 512) and write the float64 values bit for bit as one sample.
Writes samples/<id>/<series>/, index/<id>/samples.jsonl and
filtered/<id>/build_summary.json.
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import math
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fs3d_h5  # noqa: E402

DATASET_ID = "darus_fs3d_hot_substrate_droplet_temperature_f64"
SERIES_ID = "fs3d_hot_substrate_interface_temperature_f64"
LO, HI = 184, 200          # axis-0 (wall-normal) window: 8 solid + 8 fluid cell layers
INTERFACE = 192            # first fluid cell layer (t = 0: i < 192 at 333.15 K, i >= 192 at 293.15 K)
T_MIN, T_MAX = 283.15, 343.15
MIN_DISTINCT = 10000


def load_rows(path: Path) -> list[dict]:
    rows = list(csv.DictReader(open(path, encoding="utf-8"), delimiter="\t"))
    if [int(r["snapshot"]) for r in rows] != list(range(1, 11)):
        raise SystemExit("FATAL: files.tsv must list snapshots 1..10 in order")
    for r in rows:
        if r["filename"] != f"temp{int(r['snapshot']):04d}.hdf" or int(r["size_bytes"]) != fs3d_h5.EXPECTED_FILE_SIZE:
            raise SystemExit(f"FATAL: unexpected files.tsv row {r}")
    return rows


def xdmf_times(path: Path) -> dict[str, float]:
    text = path.read_text(encoding="ascii")
    grids = re.findall(r'<Grid Name="T\s+(\d+) " GridType="Uniform">\s*<Time TimeType="Single" Value="\s*([0-9.E+-]+)\s*"/>'
                       r'.*?<Attribute Name="temperature\[K\]" AttributeType="Scalar" Center="Cell">\s*'
                       r'<DataItem Dimensions="\s*512\s+512\s+512\s*" NumberType="Float" Precision="8" Format="HDF">\s*'
                       r'(temp\d{4}\.hdf):/funs', text, re.S)
    if [int(g[0]) for g in grids] != list(range(len(grids))) or text.count('GridType="Uniform"') != len(grids):
        raise SystemExit("FATAL: fs3d.xmf temperature grids are not T0..Tn in order")
    return {f: float(t) for _i, t, f in grids}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    recipe, root = Path(a.recipe), Path(a.data_root)
    dl = root / "downloads" / DATASET_ID
    rows = load_rows(recipe / "files.tsv")
    xt = xdmf_times(dl / "fs3d.xmf")
    for r in rows:
        want = xt.get(r["filename"])
        pinned = None if r["xdmf_time_s"] == "-" else float(r["xdmf_time_s"])
        if want != pinned:
            raise SystemExit(f"FATAL: fs3d.xmf time {want} for {r['filename']} != files.tsv {r['xdmf_time_s']}")

    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = root / "index" / DATASET_ID
    flt_dir = root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()

    nvals = (HI - LO) * 512 * 512
    index, summary_rows = [], []
    prev_t = -1.0
    for r in rows:
        name, stem = r["filename"], r["filename"][:-4]
        try:
            info = fs3d_h5.read_head_tail(str(dl / f"{stem}.head.bin"), str(dl / f"{stem}.tail.bin"))
            t = info["root_attrs"]["t"]
            if r["xdmf_time_s"] != "-" and not fs3d_h5.times_agree(t, float(r["xdmf_time_s"])):
                raise fs3d_h5.H5Error(f"attribute t={t!r} != fs3d.xmf {r['xdmf_time_s']}")
            ranges = fs3d_h5.window_ranges(info, LO, HI)
        except fs3d_h5.H5Error as exc:
            raise SystemExit(f"FATAL: {name}: {exc}")
        if not t > prev_t:
            raise SystemExit(f"FATAL: {name}: time {t} not increasing")
        prev_t = t
        pieces = []
        for _key, start, length in ranges:
            pb = (dl / f"{stem}.r{start}_{length}.bin").read_bytes()
            if len(pb) != length:
                raise SystemExit(f"FATAL: {name}: piece r{start}_{length} has {len(pb)} bytes")
            pieces.append(pb)
        raw = fs3d_h5.assemble(info, LO, HI, pieces)
        if len(raw) != nvals * 8:
            raise SystemExit(f"FATAL: {name}: assembled {len(raw)} bytes")
        vals = array.array("d")
        vals.frombytes(raw)
        if sys.byteorder != "little":
            vals.byteswap()
        if not all(math.isfinite(x) for x in vals):
            raise SystemExit(f"FATAL: {name}: non-finite value")
        vmin, vmax = min(vals), max(vals)
        if not (T_MIN <= vmin and vmax <= T_MAX):
            raise SystemExit(f"FATAL: {name}: values [{vmin}, {vmax}] outside [{T_MIN}, {T_MAX}] K")
        half = (INTERFACE - LO) * 512 * 512
        solid_mean = math.fsum(vals[:half]) / half
        fluid_mean = math.fsum(vals[half:]) / (nvals - half)
        keys = array.array("Q")
        keys.frombytes(raw)
        keys = sorted(keys)
        distinct, top, run = 0, 0, 0
        last = None
        for k in keys:
            if k == last:
                run += 1
            else:
                distinct += 1
                run = 1
                last = k
            if run > top:
                top = run
        del keys
        if distinct < MIN_DISTINCT or top >= 0.8 * nvals:
            raise SystemExit(f"FATAL: {name}: degenerate sample (distinct={distinct}, top={top})")
        f32_exact = sum(1 for x in vals[::97] if array.array("f", [x])[0] == x)
        out = out_dir / f"{stem}_i{LO}-{HI - 1}.f64le.bin"
        out.write_bytes(raw)
        rec = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(root)),
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(raw), "value_count": nvals,
            "shape": [HI - LO, 512, 512], "axes": ["i_wall_normal", "j", "k"], "axis0_window": [LO, HI],
            "snapshot": int(r["snapshot"]), "time_s": t, "nr_cycle": info["root_attrs"]["nr_cycle"],
            "xdmf_time_s": None if r["xdmf_time_s"] == "-" else float(r["xdmf_time_s"]),
            "source_file": name, "source_file_id": int(r["file_id"]), "source_file_md5": r["md5"],
            "source_byte_ranges": [[s, n] for _k, s, n in ranges],
            "chunk_addresses": info["chunks"],
            "sha256": hashlib.sha256(raw).hexdigest(),
            "min": vmin, "max": vmax, "solid_layers_mean": solid_mean, "fluid_layers_mean": fluid_mean,
            "distinct_values": distinct, "top_value_count": top,
            "float32_exact_share_stride97": f32_exact / len(vals[::97]),
        }
        index.append(rec)
        summary_rows.append({k: rec[k] for k in ("source_file", "time_s", "min", "max", "solid_layers_mean",
                                                 "fluid_layers_mean", "distinct_values", "top_value_count")})
        print(f"built {out.name} t={t:.6e}s min={vmin:.6f} max={vmax:.6f} distinct={distinct} "
              f"top_share={top / nvals:.4f} f32_exact~{f32_exact / len(vals[::97]):.4f}", flush=True)

    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for rec in index:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in index)
    summary = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_count": len(index),
               "total_size_bytes": total, "total_values": len(index) * nvals,
               "axis0_window": [LO, HI], "interface_layer": INTERFACE, "samples": summary_rows}
    (flt_dir / "build_summary.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(f"build summary samples={len(index)} bytes={total} values={len(index) * nvals}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
