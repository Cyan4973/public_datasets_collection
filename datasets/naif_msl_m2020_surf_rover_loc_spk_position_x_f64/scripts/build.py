#!/usr/bin/env python3
"""Build the rover position-X samples from the locally downloaded kernels.

For each of the 43 pinned kernels (sources.tsv): re-run the full validation of
download_check.validate_kernel (size, MD5/SHA-256 pins, DAF structure, rover
segment descriptors from segments.tsv, type-9 layout, monotonic epochs, epoch
directory, zero velocities, on-surface radius, shared boundary states), check
the SHA-256 recorded by download.sh, then write state word 1 (x, km) of every
rover state, rover segments in time order, as one little-endian float64
sample per kernel:

    samples/<id>/msl_rover_position_x_f64/<kernel stem>.bin    (26 samples)
    samples/<id>/m2020_rover_position_x_f64/<kernel stem>.bin  (17 samples)

No deduplication: repeated stop states and the boundary state shared by
abutting segments are kept as stored.
"""
from __future__ import annotations

import argparse
import json
import shutil
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import download_check as dc  # noqa: E402
import spk_rover as spk  # noqa: E402

DATASET_ID = "naif_msl_m2020_surf_rover_loc_spk_position_x_f64"
SERIES = {"msl": "msl_rover_position_x_f64", "m2020": "m2020_rover_position_x_f64"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True, type=Path)
    ap.add_argument("--data-dir", required=True, type=Path)
    args = ap.parse_args()
    data = args.data_dir.resolve()
    downloads = data / "downloads" / DATASET_ID
    samples_root = data / "samples" / DATASET_ID
    index_dir = data / "index" / DATASET_ID
    filtered = data / "filtered" / DATASET_ID

    sources = dc.load_tsv(args.recipe / "sources.tsv")
    segments = dc.load_tsv(args.recipe / "segments.tsv")
    checksum_file = downloads / "checksums.sha256"
    if not checksum_file.is_file():
        raise SystemExit(f"missing {checksum_file}; run download.sh first")
    recorded = {}
    for line in checksum_file.read_text().splitlines():
        digest, rel = line.split("  ", 1)
        recorded[rel] = digest
    if len(recorded) != len(sources):
        raise SystemExit(f"checksums.sha256 lists {len(recorded)} kernels, sources.tsv {len(sources)}")

    for series in SERIES.values():
        shutil.rmtree(samples_root / series, ignore_errors=True)
        (samples_root / series).mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered.mkdir(parents=True, exist_ok=True)

    index_rows = []
    stats = []
    for row in sources:
        name = row["file_name"]
        path = downloads / "kernels" / name
        if not path.is_file():
            raise SystemExit(f"missing kernel {path}")
        blob = path.read_bytes()
        try:
            facts = dc.validate_kernel(row, [r for r in segments if r["file_name"] == name], blob)
        except spk.SPKError as exc:
            raise SystemExit(f"BUILD FAILED: {exc}")
        if recorded.get(f"kernels/{name}") != facts["sha256"]:
            raise SystemExit(f"BUILD FAILED: {name} sha256 differs from the one recorded by download.sh")
        x_le = facts["x_le"]
        n = len(x_le) // 8
        xs = struct.unpack(f"<{n}d", x_le)
        distinct = len(set(xs))
        if distinct < 2:
            raise SystemExit(f"BUILD FAILED: {name} x is constant")
        changes = sum(1 for i in range(1, n) if xs[i] != xs[i - 1])
        series = SERIES[row["rover"]]
        out = samples_root / series / (name[: -len(".bsp")] + ".bin")
        out.write_bytes(x_le)
        index_rows.append(
            {
                "dataset_id": DATASET_ID,
                "series_id": series,
                "sample_path": str(out.relative_to(data)),
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(x_le),
                "value_count": n,
                "source_file": name,
                "source_sha256": facts["sha256"],
                "binary_format": row["binary_format"],
                "rover_segments": len(facts["segments"]),
                "min": min(xs),
                "max": max(xs),
            }
        )
        stats.append(
            {
                "file_name": name,
                "rover": row["rover"],
                "sol_start": row["sol_start"],
                "sol_end": row["sol_end"],
                "binary_format": row["binary_format"],
                "sha256": facts["sha256"],
                "rover_segments": len(facts["segments"]),
                "n": n,
                "distinct_x": distinct,
                "x_changes": changes,
                "x_min": min(xs),
                "x_max": max(xs),
                "et_first": facts["segments"][0][1]["epochs"][0],
                "et_last": facts["segments"][-1][1]["epochs"][-1],
            }
        )
        print(f"{series} {name} fmt={row['binary_format']} segs={len(facts['segments'])} n={n} distinct={distinct} x=[{min(xs):.6f},{max(xs):.6f}]")

    with (index_dir / "samples.jsonl").open("w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    (filtered / "kernel_stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    for rover, series in SERIES.items():
        rows = [r for r in index_rows if r["series_id"] == series]
        print(f"series {series}: samples={len(rows)} values={sum(r['value_count'] for r in rows)} bytes={sum(r['sample_size_bytes'] for r in rows)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
