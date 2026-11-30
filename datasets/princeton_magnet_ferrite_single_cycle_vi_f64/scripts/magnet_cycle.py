#!/usr/bin/env python3
"""Princeton MagNet Cycle.mat -> per-measurement float64 voltage/current samples.

Subcommands:
  check-file  structural validation of one downloaded Cycle.mat (download.sh)
  build       decode both files and write samples + index (build.sh)

The measurement policy shared with verify_samples.py lives in ``policy()``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import mmap
import os
import struct
import sys
from array import array
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import mat73  # noqa: E402

DATASET_ID = "princeton_magnet_ferrite_single_cycle_vi_f64"
POINTS = 1024
CHUNK_COLS = 7
SERIES = {
    "Voltage": "magnet_cycle_voltage_f64",
    "Current": "magnet_cycle_current_f64",
}
# (material, file name, expected measurement count) in emission order.
FILES = [
    ("3E6", "3E6_TX-22-14-6.4_Data1_Cycle.mat", 7013),
    ("N30", "N30_22.1X13.7X6.35_Data1_Cycle.mat", 14281),
]

if sys.byteorder != "little":
    raise SystemExit("this script assumes a little-endian host")


def open_mat(path: Path):
    fh = open(path, "rb")
    mm = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
    return fh, mm, mat73.MatFile(mm)


def check_dataset(m: mat73.MatFile, name: str, n_expected: int) -> mat73.Dataset:
    ds = m.dataset("Data/" + name)
    mat73.check_f64_le(ds)
    if ds.shape != (POINTS, n_expected):
        raise mat73.H5Error(f"{name}: shape {ds.shape} != {(POINTS, n_expected)}")
    if ds.attrs.get("MATLAB_class") != "double":
        raise mat73.H5Error(f"{name}: MATLAB_class {ds.attrs.get('MATLAB_class')!r} != 'double'")
    lay = ds.layout
    if lay["class"] != "chunked" or tuple(lay["chunk"]) != (POINTS, CHUNK_COLS) or lay["elem_size"] != 8:
        raise mat73.H5Error(f"{name}: unexpected layout {lay}")
    if [f[0] for f in (ds.filters or [])] != [1]:
        raise mat73.H5Error(f"{name}: filter pipeline {ds.filters} is not deflate-only")
    return ds


def chunk_list(m: mat73.MatFile, ds: mat73.Dataset, n: int):
    idx = m.chunk_index(ds)
    want = [(0, k) for k in range(0, n, CHUNK_COLS)]
    got = [c[0] for c in idx]
    if got != want:
        raise mat73.H5Error(f"{ds.name}: chunk offsets do not tile (0..{n}) in steps of {CHUNK_COLS}")
    bad = [c for c in idx if c[3] != 0]
    if bad:
        raise mat73.H5Error(f"{ds.name}: {len(bad)} chunks with non-zero filter mask, first {bad[0]}")
    return idx


def iter_measurements(path: Path, n: int):
    """Yield (column index, voltage bytes, current bytes) for every real column."""
    fh, mm, m = open_mat(path)
    try:
        dv = check_dataset(m, "Voltage", n)
        di = check_dataset(m, "Current", n)
        cv = chunk_list(m, dv, n)
        ci = chunk_list(m, di, n)
        for (ov, av, sv, kv), (oi, ai, si, ki) in zip(cv, ci):
            assert ov == oi
            rv = array("d")
            rv.frombytes(m.read_chunk(dv, av, sv, kv))
            ri = array("d")
            ri.frombytes(m.read_chunk(di, ai, si, ki))
            k0 = ov[1]
            for jj in range(CHUNK_COLS):
                j = k0 + jj
                if j >= n:
                    break  # edge-chunk padding columns beyond the dataset extent
                yield j, rv[jj::CHUNK_COLS].tobytes(), ri[jj::CHUNK_COLS].tobytes()
    finally:
        del m
        mm.close()
        fh.close()


def policy(buf: bytes):
    """Return None if the column is kept, else a drop reason (dedup handled by caller)."""
    vals = struct.unpack(f"<{POINTS}d", buf)
    if not all(math.isfinite(v) for v in vals):
        return "non_finite"
    if all(v == 0.0 for v in vals):
        return "all_zero"
    if min(vals) == max(vals):
        return "constant"
    return None


def tv_ratio(vals) -> float:
    rng = max(vals) - min(vals)
    return sum(abs(vals[i + 1] - vals[i]) for i in range(len(vals) - 1)) / rng


def stored_minmax(buf: bytes):
    vals = struct.unpack(f"<{POINTS}d", buf)
    return min(vals), max(vals)


# ---------------------------------------------------------------- commands
def cmd_check_file(args) -> None:
    path = Path(args.mat)
    n = args.records
    fh, mm, m = open_mat(path)
    try:
        hdr = m.header_text
        if not hdr.startswith(b"MATLAB 7.3 MAT-file"):
            raise mat73.H5Error(f"userblock is not a MATLAB 7.3 header: {hdr[:40]!r}")
        if m.userblock != 512:
            raise mat73.H5Error(f"userblock size {m.userblock} != 512")
        members = m.group_members(m.resolve("Data"))
        for key in ("Voltage", "Current", "Cycle_info", "Freq_info"):
            if key not in members:
                raise mat73.H5Error(f"/Data/{key} missing")
        for name in ("Voltage", "Current"):
            ds = check_dataset(m, name, n)
            idx = chunk_list(m, ds, n)
            for c in (idx[0], idx[-1]):
                raw = m.read_chunk(ds, c[1], c[2], c[3])
                a = array("d")
                a.frombytes(raw)
                col = a[0::CHUNK_COLS]
                if not all(math.isfinite(v) for v in col) or max(col) == min(col):
                    raise mat73.H5Error(f"{name}: degenerate first column in chunk {c[0]}")
                r = tv_ratio(col)
                if r > 10.0:
                    raise mat73.H5Error(f"{name}: chunk {c[0]} column 0 not smooth (TV/range {r:.1f}); orientation?")
            print(f"check_file=ok file={path.name} dataset=/Data/{name} shape={ds.shape} "
                  f"chunks={len(idx)} chunk={ds.layout['chunk']} filters=deflate-only")
    finally:
        del m
        mm.close()
        fh.close()


def cmd_build(args) -> None:
    data_root = Path(args.data_root)
    dl = data_root / "downloads" / DATASET_ID
    samples_root = data_root / "samples" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for d in (index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for sid in SERIES.values():
        (samples_root / sid).mkdir(parents=True, exist_ok=True)

    seen = {sid: set() for sid in SERIES.values()}
    rows = []
    stats = {"dataset_id": DATASET_ID, "materials": {}, "dropped": []}
    tv = {sid: [] for sid in SERIES.values()}
    for material, fname, n in FILES:
        path = dl / fname
        reasons = {}
        kept = 0
        absmax = {sid: [] for sid in SERIES.values()}
        for j, vbuf, ibuf in iter_measurements(path, n):
            bufs = {SERIES["Voltage"]: vbuf, SERIES["Current"]: ibuf}
            why = {}
            for sid, b in bufs.items():
                r = policy(b)
                if r is None:
                    h = hashlib.sha256(b).hexdigest()
                    if h in seen[sid]:
                        r = "duplicate"
                if r is not None:
                    why[sid] = r
            if why:
                for sid, r in why.items():
                    reasons[f"{sid}:{r}"] = reasons.get(f"{sid}:{r}", 0) + 1
                stats["dropped"].append({"material": material, "measurement_index": j, "reasons": why})
                continue
            kept += 1
            for sid, b in bufs.items():
                h = hashlib.sha256(b).hexdigest()
                seen[sid].add(h)
                rel = f"samples/{DATASET_ID}/{sid}/{material}_m{j:05d}.bin"
                out = data_root / rel
                tmp = out.with_suffix(".bin.tmp")
                tmp.write_bytes(b)
                os.replace(tmp, out)
                lo, hi = stored_minmax(b)
                absmax[sid].append(max(abs(lo), abs(hi)))
                if j % 50 == 0:
                    tv[sid].append(tv_ratio(struct.unpack(f"<{POINTS}d", b)))
                rows.append({
                    "dataset_id": DATASET_ID,
                    "series_id": sid,
                    "sample_path": rel,
                    "numeric_kind": "float",
                    "bit_width": 64,
                    "float_format": "ieee754",
                    "endianness": "little",
                    "element_size_bytes": 8,
                    "sample_size_bytes": len(b),
                    "value_count": POINTS,
                    "material": material,
                    "source_file": fname,
                    "source_dataset": "/Data/" + ("Voltage" if sid == SERIES["Voltage"] else "Current"),
                    "measurement_index": j,
                    "min": lo,
                    "max": hi,
                    "sha256": h,
                })
        med = {}
        for sid, xs in absmax.items():
            xs.sort()
            med[sid] = xs[len(xs) // 2] if xs else None
        stats["materials"][material] = {
            "source_file": fname, "measurements": n, "kept": kept,
            "dropped": n - kept, "drop_reasons": reasons, "median_abs_peak": med,
        }
        print(f"material={material} measurements={n} kept={kept} dropped={n - kept} reasons={reasons} "
              f"median_abs_peak={med}")
    for sid, xs in tv.items():
        xs.sort()
        m = xs[len(xs) // 2]
        print(f"series={sid} median_tv_over_range={m:.3f} (n={len(xs)})")
        if m > 10.0:
            raise SystemExit(f"FATAL: {sid} columns are not smooth cycles; orientation wrong?")
        stats.setdefault("median_tv_over_range", {})[sid] = m

    # Remove stale sample files from earlier builds.
    keep = {r["sample_path"] for r in rows}
    for sid in SERIES.values():
        for p in (samples_root / sid).iterdir():
            rel = f"samples/{DATASET_ID}/{sid}/{p.name}"
            if rel not in keep:
                p.unlink()

    rows.sort(key=lambda r: (r["series_id"], r["sample_path"]))
    tmp = index_dir / "samples.jsonl.tmp"
    with open(tmp, "w", encoding="utf-8") as fo:
        for r in rows:
            fo.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(tmp, index_dir / "samples.jsonl")
    per = {}
    for r in rows:
        c = per.setdefault(r["series_id"], [0, 0, 0])
        c[0] += 1
        c[1] += r["sample_size_bytes"]
        c[2] += r["value_count"]
    stats["series"] = {sid: {"sample_count": c[0], "total_size_bytes": c[1], "value_count": c[2]}
                       for sid, c in per.items()}
    (filt_dir / "build_stats.json").write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    for sid, c in sorted(per.items()):
        print(f"series={sid} sample_count={c[0]} total_size_bytes={c[1]} value_count={c[2]}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("check-file")
    a.add_argument("--mat", required=True)
    a.add_argument("--records", type=int, required=True)
    b = sub.add_parser("build")
    b.add_argument("--data-root", required=True)
    args = ap.parse_args()
    {"check-file": cmd_check_file, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
