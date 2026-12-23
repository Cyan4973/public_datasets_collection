#!/usr/bin/env python3
"""Build one little-endian float64 sample per RIPL-4 bskg3-comb zXXX.tab isotopic-chain file.

Sample = the 50 RHO(J) columns of every data row in native file order
[nucleus (ascending A)][parity (+ then -)][energy row (60, 0.25..200 MeV)][J (50)].
NCUMUL/RHOOBS/RHOTOT, U and T are parsed and validated but not emitted.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ripl_common as rc  # noqa: E402


def git_blob_sha1(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True, type=Path)
    args = ap.parse_args()
    root = args.data_root
    recipe = Path(__file__).resolve().parent.parent
    files = rc.load_files(recipe)
    dl = root / "downloads" / rc.DATASET_ID
    sample_dir = root / "samples" / rc.DATASET_ID / rc.SERIES_ID
    index_dir = root / "index" / rc.DATASET_ID
    filtered_dir = root / "filtered" / rc.DATASET_ID
    for d in (sample_dir, index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
    for stale in sample_dir.glob("*"):
        stale.unlink()

    rows = []
    tot = {"nuclei": 0, "values": 0, "bytes": 0, "zero": 0, "above": 0}
    gmax = 0.0
    for f in files:
        path = dl / f["name"]
        data = path.read_bytes()
        if len(data) != f["size"]:
            raise SystemExit(f"{f['name']}: size {len(data)} != pinned {f['size']}")
        if git_blob_sha1(data) != f["git_blob_sha1"]:
            raise SystemExit(f"{f['name']}: git blob SHA-1 differs from commit {rc.COMMIT}")
        src_sha = hashlib.sha256(data).hexdigest()
        if f["sha256"] and src_sha != f["sha256"]:
            raise SystemExit(f"{f['name']}: SHA-256 differs from pin")
        try:
            vals, masses, st = rc.parse_tab(data, f["z"])
        except rc.ParseError as exc:
            raise SystemExit(f"{f['name']}: {exc}") from None
        if st["negative_count"] or st["zero_count"] == len(vals) or st["min"] == st["max"]:
            raise SystemExit(f"{f['name']}: degenerate or negative values")
        if sys.byteorder != "little":
            vals.byteswap()
        blob = vals.tobytes()
        if sys.byteorder != "little":
            vals.byteswap()
        name = f"z{f['z']:03d}.bin"
        (sample_dir / name).write_bytes(blob)
        rows.append({
            "dataset_id": rc.DATASET_ID, "series_id": rc.SERIES_ID,
            "sample_path": f"samples/{rc.DATASET_ID}/{rc.SERIES_ID}/{name}",
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(blob), "value_count": len(vals),
            "z": f["z"], "source_file": f"{rc.TAB_DIR}/{f['name']}", "source_commit": rc.COMMIT,
            "source_sha256": src_sha, "n_nuclei": len(masses), "mass_numbers": masses,
            "sample_shape": [len(masses), 2, rc.N_ENERGIES, rc.N_SPINS],
            "sample_axes": ["nucleus", "parity", "energy", "spin"],
            "zero_count": st["zero_count"], "above_f32_max_count": st["above_f32_max_count"],
            "min": st["min"], "max": st["max"], "min_nonzero": st["min_nonzero"],
            "sha256": hashlib.sha256(blob).hexdigest(),
        })
        tot["nuclei"] += len(masses)
        tot["values"] += len(vals)
        tot["bytes"] += len(blob)
        tot["zero"] += st["zero_count"]
        tot["above"] += st["above_f32_max_count"]
        gmax = max(gmax, st["max"])
        print(f"built {name} A={masses[0]}..{masses[-1]} nuclei={len(masses)} values={len(vals)} "
              f"zero={st['zero_count'] / len(vals):.3f} >f32max={st['above_f32_max_count'] / len(vals):.3f} "
              f"max={st['max']:.3g} sha256={src_sha}")
    if (tot["nuclei"], tot["values"], tot["bytes"]) != (rc.EXPECTED_NUCLEI, rc.EXPECTED_VALUES, rc.EXPECTED_BYTES):
        raise SystemExit(f"totals {tot} differ from expected {rc.EXPECTED_NUCLEI} nuclei / {rc.EXPECTED_BYTES} bytes")
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    values = sorted(r["value_count"] for r in rows)
    summary = {
        "samples": len(rows), **tot, "zero_share": tot["zero"] / tot["values"],
        "above_f32_max_share": tot["above"] / tot["values"], "max": gmax,
        "median_values": values[len(values) // 2], "min_values": values[0], "max_values": values[-1],
        "source_sha256": {r["source_file"].rsplit("/", 1)[1]: r["source_sha256"] for r in rows},
    }
    (filtered_dir / "build_summary.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print("build ok: " + json.dumps({k: v for k, v in summary.items() if k != "source_sha256"}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
