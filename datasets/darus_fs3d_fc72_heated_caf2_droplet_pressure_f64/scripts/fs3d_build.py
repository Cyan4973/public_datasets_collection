#!/usr/bin/env python3
"""Build the FS3D FC-72 / heated CaF2 pressure samples from the local whole files.

Local files only.  For every snapshot in files.tsv (pres0002, pres0004, ...,
pres0050): check the whole-file Dataverse MD5, walk the HDF5 metadata
(fs3d_h5, fail closed), cross-check the root attribute t with fs3d.xmf,
reassemble the chunked /funs float64 field into C order (256, 128, 128) =
(z wall-normal, y, x), assert the solid/fluid split (z cells 0..79 bitwise
+0.0, fluid block z = 80..255 nonzero, finite, inside the envelope) and write
the fluid block bit for bit as one sample.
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

DATASET_ID = "darus_fs3d_fc72_heated_caf2_droplet_pressure_f64"
SERIES_ID = "fs3d_fc72_caf2_fluid_pressure_f64"
SNAPSHOTS = list(range(2, 51, 2))
SOLID = fs3d_h5.SOLID_LAYERS
D0, D1, D2 = fs3d_h5.EXPECTED_DIMS
MIN_DISTINCT = 100000


def load_rows(path: Path) -> list[dict]:
    rows = list(csv.DictReader(open(path, encoding="utf-8"), delimiter="\t"))
    if [int(r["snapshot"]) for r in rows] != SNAPSHOTS:
        raise SystemExit("FATAL: files.tsv must list snapshots 2, 4, ..., 50 in order")
    for r in rows:
        if r["filename"] != f"pres{int(r['snapshot']):04d}.hdf" or int(r["size_bytes"]) != fs3d_h5.EXPECTED_FILE_SIZE:
            raise SystemExit(f"FATAL: unexpected files.tsv row {r}")
    return rows


def xdmf_times(path: Path) -> dict[str, float]:
    text = path.read_text(encoding="ascii")
    grids = re.findall(r'<Grid Name="T\s+(\d+)\s*" GridType="Uniform">\s*<Time TimeType="Single" Value="\s*([0-9.E+-]+)\s*"/>'
                       r'(?:(?!</Grid>).)*?<Attribute Name="pressure\[g/cm s\^2\]" AttributeType="Scalar" Center="Cell">\s*'
                       r'<DataItem Dimensions="\s*256\s+128\s+128\s*" NumberType="Float" Precision="8" Format="HDF">\s*'
                       r'(pres\d{4}\.hdf):/funs', text, re.S)
    if [int(g[0]) for g in grids] != list(range(51)) or text.count('GridType="Uniform"') != 51:
        raise SystemExit(f"FATAL: fs3d.xmf pressure grids are not T0..T50 in order ({len(grids)} found)")
    for i, _t, f in grids:
        if f != f"pres{int(i):04d}.hdf":
            raise SystemExit(f"FATAL: fs3d.xmf grid T{i} points to {f}")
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
        if xt.get(r["filename"]) != float(r["xdmf_time_s"]):
            raise SystemExit(f"FATAL: fs3d.xmf time {xt.get(r['filename'])} for {r['filename']} != files.tsv {r['xdmf_time_s']}")

    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = root / "index" / DATASET_ID
    flt_dir = root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()

    nvals = (D0 - SOLID) * D1 * D2
    plane_bytes = D1 * D2 * 8
    index, summary_rows = [], []
    prev_t = -1.0
    for r in rows:
        name, stem = r["filename"], r["filename"][:-4]
        path = dl / name
        try:
            blob = path.read_bytes()
            if hashlib.md5(blob).hexdigest() != r["md5"]:
                raise fs3d_h5.H5Error("MD5 differs from the pinned Dataverse MD5")
            info = fs3d_h5.read_header([(0, blob)], len(blob))
            fs3d_h5.check_expected(info)
            t = info["root_attrs"]["t"]
            if not fs3d_h5.times_agree(t, float(r["xdmf_time_s"])):
                raise fs3d_h5.H5Error(f"attribute t={t!r} != fs3d.xmf {r['xdmf_time_s']}")
            field = fs3d_h5.c_order_field(info, blob)
            split = fs3d_h5.check_split(field)
        except (fs3d_h5.H5Error, OSError) as exc:
            raise SystemExit(f"FATAL: {name}: {exc}")
        if not t > prev_t:
            raise SystemExit(f"FATAL: {name}: time {t} not increasing")
        prev_t = t
        raw = field[SOLID * plane_bytes:]
        del field, blob
        if len(raw) != nvals * 8:
            raise SystemExit(f"FATAL: {name}: fluid block has {len(raw)} bytes")
        vals = array.array("d")
        vals.frombytes(raw)
        if sys.byteorder != "little":
            vals.byteswap()
        vmin, vmax = min(vals), max(vals)
        mean = math.fsum(vals) / nvals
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
        neg = sum(1 for x in vals if x < 0.0)
        f32_exact = sum(1 for x in vals[::97] if array.array("f", [x])[0] == x)
        out = out_dir / f"{stem}_fluid_z080-255.f64le.bin"
        out.write_bytes(raw)
        rec = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(root)),
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(raw), "value_count": nvals,
            "shape": [D0 - SOLID, D1, D2], "axes": ["z_wall_normal_cells_80_255", "y", "x"],
            "axis0_range": [SOLID, D0],
            "snapshot": int(r["snapshot"]), "time_s": t, "nr_cycle": info["root_attrs"]["nr_cycle"],
            "xdmf_time_s": float(r["xdmf_time_s"]),
            "source_file": name, "source_file_id": int(r["file_id"]), "source_file_md5": r["md5"],
            "chunk_addresses": info["chunks"],
            "sha256": hashlib.sha256(raw).hexdigest(),
            "min": vmin, "max": vmax, "mean": mean, "negative_count": neg,
            "fluid_zero_count": split["fluid_zero_count"],
            "distinct_values": distinct, "top_value_count": top,
            "float32_exact_share_stride97": f32_exact / len(vals[::97]),
        }
        index.append(rec)
        summary_rows.append({k: rec[k] for k in ("source_file", "time_s", "min", "max", "mean", "negative_count",
                                                 "distinct_values", "top_value_count")})
        print(f"built {out.name} t={t:.6e}s min={vmin:.6g} max={vmax:.6g} mean={mean:.6g} distinct={distinct} "
              f"top_share={top / nvals:.6f} f32_exact~{f32_exact / len(vals[::97]):.4f}", flush=True)

    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for rec in index:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in index)
    summary = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_count": len(index),
               "total_size_bytes": total, "total_values": len(index) * nvals,
               "axis0_range": [SOLID, D0], "solid_layers_excluded": SOLID, "samples": summary_rows}
    (flt_dir / "build_summary.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(f"build summary samples={len(index)} bytes={total} values={len(index) * nvals}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
