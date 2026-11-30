#!/usr/bin/env python3
"""Build and verify the DDACS OP10 blank shell-stress float64 samples.

build:
  for every row of selection.tsv (sorted by simulation index) decode
  ``/OP10/blank/element_shell_stress`` from ``downloads/<id>/h5/<index>.h5``,
  require shape (4, 11025, 3, 6) and little-endian IEEE binary64, require the
  t=0 (undeformed initial state) block to be exactly zero, require every
  remaining value to be finite, and write timesteps 1..3 (C order, shape
  3 x 11025 x 3 x 6) unchanged as one raw little-endian float64 sample.

verify:
  re-decodes each source file and byte-compares the stored sample, checks the
  index rows (paths, sizes, counts, sha256, stored-dtype min/max), rejects
  constant or near-constant samples, and cross-checks the springback state
  (t=3) against the separately stored and separately chunked
  ``/OP10/blank/element_shell_stress_all_ipt`` dataset: the 3 output layers
  must equal integration points 4, 1 and 7 (0-based 3, 0, 6) bit-for-bit.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import struct
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ddacs_h5  # noqa: E402

DATASET_ID = "darus_ddacs_dp600_deep_drawing_blank_shell_stress_f64"
SERIES_ID = "ddacs_op10_blank_element_shell_stress_f64"
NATURAL_RECORD_KIND = "one_ddacs_deep_drawing_simulation_op10_blank_stress_history"
SOURCE_PATH = "/OP10/blank/element_shell_stress"
ALL_IPT_PATH = "/OP10/blank/element_shell_stress_all_ipt"
SOURCE_SHAPE = (4, 11025, 3, 6)
OUT_SHAPE = (3, 11025, 3, 6)
ELEMENTS, LAYERS, COMPONENTS = 11025, 3, 6
PER_STEP = ELEMENTS * LAYERS * COMPONENTS
VALUES = 3 * PER_STEP
LAYER_TO_IPT = (3, 0, 6)  # verified on the preview and corner members
MIN_DISTINCT = 100_000
PARAM_COLUMNS = ["geometry", "curvature_radius", "bottom_radius", "wall_angle", "material_scaling_factor",
                 "sheet_metal_thickness", "friction_coefficient", "blankholder_force", "split"]


def load_selection(path: Path) -> list[dict]:
    rows = list(csv.DictReader(open(path, encoding="utf-8"), delimiter="\t"))
    rows.sort(key=lambda r: int(r["index"]))
    if len(rows) != 96 or len({r["index"] for r in rows}) != 96:
        raise SystemExit(f"selection must list 96 distinct simulations, found {len(rows)}")
    return rows


def decode_sample(h5_path: Path) -> tuple[bytes, bytes]:
    """Return (full source bytes, emitted t=1..3 bytes)."""
    buf = h5_path.read_bytes()
    ds, raw, nchunks = ddacs_h5.decode_path(buf, SOURCE_PATH)
    if ds.shape != SOURCE_SHAPE or ds.element_size != 8:
        raise SystemExit(f"{h5_path.name}: shape {ds.shape} / element size {ds.element_size} unexpected")
    if len(raw) != 4 * PER_STEP * 8:
        raise SystemExit(f"{h5_path.name}: decoded size {len(raw)}")
    t0 = array("d")
    t0.frombytes(raw[: PER_STEP * 8])
    if any(x != 0.0 for x in t0):
        raise SystemExit(f"{h5_path.name}: t=0 block is not all zero; drop policy would lose data")
    return raw, raw[PER_STEP * 8 :]


def stats(payload: bytes) -> dict:
    vals = array("d")
    vals.frombytes(payload)
    if len(vals) != VALUES:
        raise SystemExit("unexpected value count")
    bad = sum(1 for x in vals if not math.isfinite(x))
    if bad:
        raise SystemExit(f"{bad} non-finite values")
    step_distinct = [len(set(vals[t * PER_STEP : (t + 1) * PER_STEP])) for t in range(3)]
    zeros = sum(1 for x in vals if x == 0.0)
    return {
        "min": min(vals),
        "max": max(vals),
        "zero_fraction": zeros / len(vals),
        "distinct_per_timestep": step_distinct,
    }


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build(args) -> int:
    rows = load_selection(Path(args.selection))
    data_root = Path(args.data_root)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    keep = set()
    lines = []
    total_bytes = 0
    gmin, gmax = math.inf, -math.inf
    for n, row in enumerate(rows, 1):
        h5 = data_root / "downloads" / DATASET_ID / "h5" / row["member"]
        _full, payload = decode_sample(h5)
        st = stats(payload)
        if min(st["distinct_per_timestep"]) < MIN_DISTINCT:
            raise SystemExit(f"{row['member']}: degenerate timestep {st['distinct_per_timestep']}")
        name = f"ddacs_{int(row['index']):06d}.f64le.bin"
        target = out_dir / name
        tmp = target.with_name(name + ".part")
        tmp.write_bytes(payload)
        tmp.replace(target)
        keep.add(name)
        rec = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "role": "primary",
            "sample_path": str(target.relative_to(data_root)),
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": VALUES,
            "shape": list(OUT_SHAPE),
            "axes": ["timestep(1=intermediate_forming,2=end_of_stroke,3=after_springback)", "element", "layer", "component"],
            "natural_record_kind": NATURAL_RECORD_KIND,
            "source_member": row["member"],
            "source_zip": row["zip_name"],
            "source_zip_file_id": int(row["zip_file_id"]),
            "source_member_crc32": row["crc32"],
            "source_field": SOURCE_PATH,
            "simulation_index": int(row["index"]),
            "parameters": {c: row[c] for c in PARAM_COLUMNS},
            "sample_sha256": sha256(payload),
            "min": st["min"],
            "max": st["max"],
            "zero_fraction": st["zero_fraction"],
            "distinct_per_timestep": st["distinct_per_timestep"],
        }
        lines.append(json.dumps(rec, sort_keys=True, separators=(",", ":")))
        total_bytes += len(payload)
        gmin, gmax = min(gmin, st["min"]), max(gmax, st["max"])
        print(f"[{n}/{len(rows)}] {name} {row['geometry']} min={st['min']:.4f} max={st['max']:.4f} "
              f"zero_frac={st['zero_fraction']:.5f} distinct={st['distinct_per_timestep']}", flush=True)
    for stale in out_dir.iterdir():
        if stale.name not in keep:
            stale.unlink()
    tmp = index_path.with_name(index_path.name + ".part")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    tmp.replace(index_path)
    summary = {"samples": len(lines), "total_size_bytes": total_bytes, "values": VALUES * len(lines),
               "min": gmin, "max": gmax}
    filt = data_root / "filtered" / DATASET_ID
    filt.mkdir(parents=True, exist_ok=True)
    (filt / "build_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print("build_summary " + json.dumps(summary))
    return 0


def verify(args) -> int:
    rows = load_selection(Path(args.selection))
    data_root = Path(args.data_root)
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    recs = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(recs) != len(rows):
        raise SystemExit(f"index has {len(recs)} rows, selection {len(rows)}")
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in out_dir.iterdir())
    if len(on_disk) != len(rows):
        raise SystemExit(f"{len(on_disk)} files in {out_dir}, expected {len(rows)}")
    seen_sha = set()
    total = 0
    for n, (row, rec) in enumerate(zip(rows, recs), 1):
        name = f"ddacs_{int(row['index']):06d}.f64le.bin"
        expect_path = f"samples/{DATASET_ID}/{SERIES_ID}/{name}"
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": expect_path,
            "numeric_kind": "float", "bit_width": 64, "endianness": "little", "element_size_bytes": 8,
            "value_count": VALUES, "sample_size_bytes": VALUES * 8, "role": "primary",
            "source_member": row["member"], "simulation_index": int(row["index"]),
        }
        for key, want in checks.items():
            if rec.get(key) != want:
                raise SystemExit(f"index row {n}: {key}={rec.get(key)!r}, expected {want!r}")
        stored = (data_root / expect_path).read_bytes()
        if len(stored) != VALUES * 8 or sha256(stored) != rec["sample_sha256"]:
            raise SystemExit(f"{name}: size or sha256 mismatch with index")
        if rec["sample_sha256"] in seen_sha:
            raise SystemExit(f"{name}: duplicate sample content")
        seen_sha.add(rec["sample_sha256"])
        h5 = data_root / "downloads" / DATASET_ID / "h5" / row["member"]
        buf = h5.read_bytes()
        full, payload = decode_sample(h5)
        if payload != stored:
            raise SystemExit(f"{name}: stored sample differs from re-decoded source")
        st = stats(stored)
        if st["min"] != rec["min"] or st["max"] != rec["max"]:
            raise SystemExit(f"{name}: min/max mismatch with index")
        if st["min"] >= st["max"] or min(st["distinct_per_timestep"]) < MIN_DISTINCT or st["zero_fraction"] > 0.05:
            raise SystemExit(f"{name}: degenerate sample {st}")
        # Independent cross-check of the springback state against a different dataset.
        ds2, raw2, _ = ddacs_h5.decode_path(buf, ALL_IPT_PATH)
        if ds2.shape != (ELEMENTS, 7, COMPONENTS):
            raise SystemExit(f"{name}: all_ipt shape {ds2.shape}")
        ipt = array("Q")
        ipt.frombytes(raw2)
        out = array("Q")
        out.frombytes(stored[2 * PER_STEP * 8 :])
        for layer, ip in enumerate(LAYER_TO_IPT):
            for c in range(COMPONENTS):
                a = out[layer * COMPONENTS + c :: LAYERS * COMPONENTS]
                b = ipt[ip * COMPONENTS + c :: 7 * COMPONENTS]
                if a != b:
                    raise SystemExit(f"{name}: springback layer {layer} comp {c} != all_ipt point {ip}")
        total += len(stored)
        print(f"[{n}/{len(rows)}] ok {name} (re-decode byte-equal, springback == all_ipt[3,0,6])", flush=True)
    print(f"verify_ok samples={len(rows)} total_size_bytes={total} values={VALUES * len(rows)}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["build", "verify"])
    ap.add_argument("--selection", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    return build(args) if args.command == "build" else verify(args)


if __name__ == "__main__":
    sys.exit(main())
