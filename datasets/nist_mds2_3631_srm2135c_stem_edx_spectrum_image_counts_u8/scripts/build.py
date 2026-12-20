#!/usr/bin/env python3
"""Build nist_mds2_3631_srm2135c_stem_edx_spectrum_image_counts_u8 from local files only.

Reads the pinned zip (stdlib zipfile; CRC-32 checked on read), decodes the
selected EDX_SI_<k>.hdf5 members with edx_h5 (pure stdlib), narrows the native
uint16 counts losslessly to uint8 (fatal if any count > 255), and writes one
raw [162, 128, 4000] C-order uint8 sample per tilt, plus the sample index and
filtered/<id>/build_stats.json.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import edx_common as C  # noqa: E402


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    root = Path(args.data_dir)
    zpath = root / "downloads" / C.DATASET_ID / C.ZIP_NAME
    if not zpath.is_file() or zpath.stat().st_size != C.ZIP_SIZE:
        raise SystemExit(f"FATAL: {zpath} missing or not {C.ZIP_SIZE} bytes; run download.sh")
    if sha256_file(zpath) != C.ZIP_SHA256:
        raise SystemExit(f"FATAL: {zpath} sha256 mismatch")
    out_dir = root / "samples" / C.DATASET_ID / C.SERIES_ID
    idx_dir = root / "index" / C.DATASET_ID
    filt_dir = root / "filtered" / C.DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.iterdir():
        stale.unlink()

    rows = []
    per_cube = []
    with zipfile.ZipFile(zpath) as zf:
        names = sorted(zf.namelist())
        want = sorted(C.member_name(k) for k in C.ALL_TILT_INDICES)
        if names != want:
            raise SystemExit(f"FATAL: zip members {names} != expected {want}")
        for k in C.SELECTED_TILT_INDICES:
            buf = zf.read(C.member_name(k))  # raises BadZipFile on CRC mismatch
            u8, st = C.decode_cube(buf, k)
            if len(u8) != C.VALUES:
                raise SystemExit(f"FATAL: {C.member_name(k)} decoded {len(u8)} values")
            name = C.sample_name(k)
            tmp = out_dir / (name + ".tmp")
            tmp.write_bytes(u8)
            os.replace(tmp, out_dir / name)
            rel = f"samples/{C.DATASET_ID}/{C.SERIES_ID}/{name}"
            row = {
                "dataset_id": C.DATASET_ID,
                "series_id": C.SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": len(u8),
                "value_count": len(u8),
                "shape": list(C.SHAPE),
                "axes": ["scan_row_y", "scan_column_x", "energy_channel_10eV"],
                "tilt_index": k,
                "tilt_deg": C.tilt_deg(k),
                "source_member": C.member_name(k),
                "min": st["min"],
                "max": st["max"],
                "count_sum": st["count_sum"],
                "distinct_values": st["distinct_values"],
                "zero_fraction": st["zero_fraction"],
                "sha256": st["sha256"],
            }
            rows.append(row)
            per_cube.append(st)
            print(f"{name}: tilt={C.tilt_deg(k):+d} max={st['max']} sum={st['count_sum']} "
                  f"distinct={st['distinct_values']} zero_frac={st['zero_fraction']} "
                  f"CrKa={st['cr_ka_count_fraction']} NiKa={st['ni_ka_count_fraction']} "
                  f"pad_elems={st['edge_padding_elements']} pad_sum={st['edge_padding_sum']}", flush=True)

    with (idx_dir / "samples.jsonl").open("w") as f:
        for row in rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in rows)
    summary = {
        "dataset_id": C.DATASET_ID,
        "zip_sha256": C.ZIP_SHA256,
        "selected_tilt_indices": C.SELECTED_TILT_INDICES,
        "sample_count": len(rows),
        "total_size_bytes": total,
        "global_max": max(r["max"] for r in rows),
        "global_zero_fraction": round(sum(r["zero_fraction"] for r in rows) / len(rows), 6),
        "cubes": per_cube,
    }
    (filt_dir / "build_stats.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(f"samples={len(rows)} total_bytes={total} global_max={summary['global_max']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
