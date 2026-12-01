#!/usr/bin/env python3
"""Build float64 samples from the commaSteeringControl AUDI_A3_3RD_GEN archive.

One CSV member = one 60 s openpilot segment = one sample per series:

  lateral_accel_m_s2_f64  channel-major [latAccelSteeringAngle | latAccelDesired
                          | latAccelLocalizer], 3 x rows values, m/s^2
  steer_command_f64       channel-major [steer | steerFiltered], 2 x rows
                          values, dimensionless normalized torque in [-1, 1]

Cells are Python float repr strings; float() recovers the published double
exactly and struct '<d' writes it unchanged (including -0.0). Nothing is
interpolated, resampled, filled, or rescaled locally.

Segment policy (shared with verify_samples.py): a segment is kept only if
  * it has at least MIN_ROWS data rows and every row has 13 cells,
  * every primary cell parses as a finite float,
  * neither series' sample is constant.
Otherwise the whole segment is dropped from both series and logged.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
import re
import struct
import sys
import zipfile
from pathlib import Path

DATASET_ID = "hf_comma_steering_control_audi_a3_lateral_dynamics_f64"
HEADER = ["vEgo", "aEgo", "steeringAngleDeg", "steeringPressed", "steer", "steerFiltered",
          "latActive", "roll", "t", "latAccelSteeringAngle", "latAccelDesired",
          "latAccelLocalizer", "epsFwVersion"]
SERIES = {
    "lateral_accel_m_s2_f64": ["latAccelSteeringAngle", "latAccelDesired", "latAccelLocalizer"],
    "steer_command_f64": ["steer", "steerFiltered"],
}
MIN_ROWS = 500
NAME_RE = re.compile(r"AUDI_A3_3RD_GEN/(\d{5})\.csv")


def parse_segment(text: str) -> tuple[dict[str, list[float]] | None, str, int]:
    """Return (series -> channel-major values, drop reason or '', row count)."""
    rows = list(csv.reader(io.StringIO(text)))
    if not rows or rows[0] != HEADER:
        raise SystemExit(f"unexpected CSV header: {rows[:1]}")
    body = rows[1:]
    if len(body) < MIN_ROWS:
        return None, f"short:{len(body)}", len(body)
    columns = {name: HEADER.index(name) for cols in SERIES.values() for name in cols}
    values: dict[str, list[float]] = {name: [] for name in columns}
    for number, row in enumerate(body, 2):
        if len(row) != len(HEADER):
            return None, f"ragged_row:{number}", len(body)
        for name, col in columns.items():
            cell = row[col].strip()
            if cell == "":
                return None, f"empty:{name}:{number}", len(body)
            try:
                value = float(cell)
            except ValueError:
                return None, f"unparseable:{name}:{number}", len(body)
            if not math.isfinite(value):
                return None, f"nonfinite:{name}:{number}", len(body)
            values[name].append(value)
    out: dict[str, list[float]] = {}
    for sid, cols in SERIES.items():
        flat = [v for name in cols for v in values[name]]
        packed = struct.pack(f"<{len(flat)}d", *flat)
        if len(set(packed[i:i + 8] for i in range(0, len(packed), 8))) < 2:
            return None, f"constant:{sid}", len(body)
        out[sid] = flat
    return out, "", len(body)


def build(args: argparse.Namespace) -> None:
    data_root = Path(args.data_root).resolve()
    samples_dir = Path(args.samples_dir)
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    for sid in SERIES:
        target = samples_dir / sid
        if target.exists():
            for old in target.glob("*.bin"):
                old.unlink()
        target.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    kept: list[str] = []
    dropped: dict[str, str] = {}
    row_counts: dict[int, int] = {}
    index_rows: list[dict] = []
    with zipfile.ZipFile(args.archive) as archive:
        infos = sorted(archive.infolist(), key=lambda info: info.filename)
        if len(infos) != args.expected_members:
            raise SystemExit(f"archive has {len(infos)} members, expected {args.expected_members}")
        for info in infos:
            match = NAME_RE.fullmatch(info.filename)
            if not match:
                raise SystemExit(f"unexpected member {info.filename!r}")
            segment = match.group(1)
            text = archive.read(info).decode("utf-8")
            series, reason, nrows = parse_segment(text)
            row_counts[nrows] = row_counts.get(nrows, 0) + 1
            if series is None:
                dropped[segment] = reason
                print(f"drop segment={segment} reason={reason}")
                continue
            kept.append(segment)
            for sid, flat in series.items():
                payload = struct.pack(f"<{len(flat)}d", *flat)
                path = samples_dir / sid / f"{segment}.bin"
                path.write_bytes(payload)
                index_rows.append({
                    "dataset_id": DATASET_ID,
                    "series_id": sid,
                    "sample_path": path.resolve().relative_to(data_root).as_posix(),
                    "numeric_kind": "float",
                    "bit_width": 64,
                    "float_format": "ieee754",
                    "endianness": "little",
                    "element_size_bytes": 8,
                    "sample_size_bytes": len(payload),
                    "value_count": len(flat),
                    "segment": segment,
                    "source_member": info.filename,
                    "row_count": nrows,
                    "channels": SERIES[sid],
                    "min": min(flat),
                    "max": max(flat),
                })
    with index_path.open("w", encoding="utf-8") as handle:
        for row in index_rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    totals = {}
    for sid in SERIES:
        rows = [r for r in index_rows if r["series_id"] == sid]
        totals[sid] = {
            "sample_count": len(rows),
            "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
            "value_count": sum(r["value_count"] for r in rows),
        }
    stats = {
        "dataset_id": DATASET_ID,
        "members": args.expected_members,
        "kept_segments": len(kept),
        "dropped_segments": dropped,
        "row_count_histogram": {str(k): v for k, v in sorted(row_counts.items())},
        "min_rows": MIN_ROWS,
        "series": totals,
    }
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"kept": len(kept), "dropped": len(dropped), "series": totals}, sort_keys=True))
    if not kept:
        raise SystemExit("no segments kept")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True)
    parser.add_argument("--samples-dir", required=True)
    parser.add_argument("--index", required=True)
    parser.add_argument("--stats", required=True)
    parser.add_argument("--data-root", required=True)
    parser.add_argument("--expected-members", type=int, default=3500)
    build(parser.parse_args())


if __name__ == "__main__":
    sys.exit(main())
