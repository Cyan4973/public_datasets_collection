#!/usr/bin/env python3
"""Semantic check of the downloaded milling run files (HDF5 metadata only).

For every row of runs.tsv: the file parses as HDF5, its /labels (machine, tool,
run, wear) equal the pinned labels, /signals_sensor holds exactly
force_sensor_x/_y/_z and time_sensor, and each force dataset is a chunked,
deflate-filtered IEEE float32 array of shape (1, n) with the same n for all
three axes and the time axis, 100,000 <= n <= 130,000.
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mill_h5  # noqa: E402

AXES = ("force_sensor_x", "force_sensor_y", "force_sensor_z")
SENSOR_MEMBERS = {*AXES, "time_sensor"}


def check_file(path: Path, row: dict) -> int:
    f = mill_h5.H5File(path.read_bytes())
    for label in ("machine", "tool", "run", "wear"):
        got = f.read_int_scalar(f"/labels/{label}")
        if got != int(row[label]):
            raise mill_h5.H5Error(f"{path.name}: /labels/{label}={got} != {row[label]}")
    members = f.links(f.resolve("/signals_sensor"))
    if set(members) != SENSOR_MEMBERS:
        raise mill_h5.H5Error(f"{path.name}: /signals_sensor members {sorted(members)}")
    lengths = set()
    for name in sorted(SENSOR_MEMBERS):
        info = f.dataset(members[name])
        if info["element_size"] != 4 or info["layout_class"] != 2:
            raise mill_h5.H5Error(f"{path.name}:{name} is not chunked float32")
        if [fid for fid, _fl, _v in info["filters"]] != [mill_h5.FILTER_DEFLATE]:
            raise mill_h5.H5Error(f"{path.name}:{name} filters {info['filters']}")
        shape = info["shape"]
        if len(shape) != 2 or shape[0] != 1:
            raise mill_h5.H5Error(f"{path.name}:{name} shape {shape}")
        lengths.add(shape[1])
    if len(lengths) != 1:
        raise mill_h5.H5Error(f"{path.name}: inconsistent sensor lengths {sorted(lengths)}")
    n = lengths.pop()
    if not 100_000 <= n <= 130_000:
        raise mill_h5.H5Error(f"{path.name}: implausible length {n}")
    return n


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", required=True)
    ap.add_argument("--download-dir", required=True)
    args = ap.parse_args()
    with open(args.runs, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    lengths = []
    for row in rows:
        lengths.append(check_file(Path(args.download_dir) / "runs" / row["filename"], row))
    print(f"hdf5 validation ok files={len(rows)} run_length_min={min(lengths)} "
          f"run_length_max={max(lengths)} total_values_per_axis={sum(lengths)}")


if __name__ == "__main__":
    main()
