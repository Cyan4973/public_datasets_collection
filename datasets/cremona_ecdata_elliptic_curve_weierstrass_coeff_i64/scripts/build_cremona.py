#!/usr/bin/env python3
"""Build int64 a6 / a4 samples from the local Cremona allcurves tables.

One sample per allcurves.N0-N1 file per series, rows kept in file order.
Rows whose a4 or a6 falls outside [-2^63, 2^63) are dropped from BOTH series
(never clamped or wrapped) so the two series stay row-aligned; every dropped
row is recorded in the build stats.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

DATASET_ID = "cremona_ecdata_elliptic_curve_weierstrass_coeff_i64"
SERIES = (("a6_i64", 4), ("a4_i64", 3))  # series id, index in [a1,a2,a3,a4,a6]
I64_MIN = -(1 << 63)
I64_MAX = (1 << 63) - 1


def load_resources(path: Path) -> list[tuple[str, int, int]]:
    rows = []
    for line in path.read_text(encoding="ascii").splitlines():
        if not line or line.startswith("#"):
            continue
        fields = line.split("\t")
        rows.append((fields[0], int(fields[1]), int(fields[2])))
    return rows


def parse_table(path: Path):
    """Yield (conductor, class, number, [a1..a6]) for each row of one table."""
    with path.open("r", encoding="ascii") as fh:
        for lineno, line in enumerate(fh, 1):
            parts = line.split()
            if len(parts) != 6:
                raise SystemExit(f"{path.name}:{lineno}: expected 6 fields, got {len(parts)}")
            coeff_text = parts[3]
            if not (coeff_text.startswith("[") and coeff_text.endswith("]")):
                raise SystemExit(f"{path.name}:{lineno}: bad coefficient field {coeff_text!r}")
            coeffs = [int(tok) for tok in coeff_text[1:-1].split(",")]
            if len(coeffs) != 5:
                raise SystemExit(f"{path.name}:{lineno}: expected 5 coefficients")
            yield int(parts[0]), parts[1], int(parts[2]), coeffs


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--resources", type=Path, required=True)
    parser.add_argument("--download-dir", type=Path, required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    args = parser.parse_args()

    data_root = args.data_root
    samples_root = data_root / "samples" / DATASET_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "build_stats.json"
    for sid, _ in SERIES:
        out_dir = samples_root / sid
        out_dir.mkdir(parents=True, exist_ok=True)
        for stale in out_dir.glob("*.bin"):
            stale.unlink()
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    resources = load_resources(args.resources)
    index_rows: list[dict] = []
    stats = {"dataset_id": DATASET_ID, "files": [], "rows_total": 0, "rows_kept": 0, "rows_dropped_overflow": 0}
    totals = {sid: {"samples": 0, "bytes": 0, "values": 0} for sid, _ in SERIES}
    for name, n0, n1 in resources:
        columns: dict[str, list[int]] = {sid: [] for sid, _ in SERIES}
        dropped: list[dict] = []
        rows = 0
        for conductor, iso_class, number, coeffs in parse_table(args.download_dir / name):
            if not (n0 <= conductor <= n1):
                raise SystemExit(f"{name}: conductor {conductor} outside [{n0},{n1}]")
            rows += 1
            over = [sid for sid, pos in SERIES if not (I64_MIN <= coeffs[pos] <= I64_MAX)]
            if over:
                dropped.append({"label": f"{conductor}{iso_class}{number}", "overflow_series": over})
                continue
            for sid, pos in SERIES:
                columns[sid].append(coeffs[pos])
        kept = rows - len(dropped)
        stem = name  # e.g. allcurves.00000-09999
        for sid, _ in SERIES:
            values = columns[sid]
            payload = struct.pack(f"<{len(values)}q", *values)
            rel = Path("samples") / DATASET_ID / sid / f"{stem}.bin"
            (data_root / rel).write_bytes(payload)
            index_rows.append(
                {
                    "dataset_id": DATASET_ID,
                    "series_id": sid,
                    "sample_path": rel.as_posix(),
                    "numeric_kind": "int",
                    "bit_width": 64,
                    "endianness": "little",
                    "element_size_bytes": 8,
                    "sample_size_bytes": len(payload),
                    "value_count": len(values),
                    "source_file": f"allcurves/{name}",
                    "conductor_range": [n0, n1],
                    "rows_in_source": rows,
                    "rows_dropped_overflow": len(dropped),
                    "min": min(values),
                    "max": max(values),
                    "sha256": hashlib.sha256(payload).hexdigest(),
                }
            )
            totals[sid]["samples"] += 1
            totals[sid]["bytes"] += len(payload)
            totals[sid]["values"] += len(values)
        stats["files"].append({"file": name, "rows": rows, "kept": kept, "dropped_overflow": len(dropped), "dropped": dropped})
        stats["rows_total"] += rows
        stats["rows_kept"] += kept
        stats["rows_dropped_overflow"] += len(dropped)
        print(f"built {name} rows={rows} kept={kept} dropped_overflow={len(dropped)}")
    stats["series_totals"] = totals
    with index_path.open("w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats_path.write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(
        f"build_ok rows_total={stats['rows_total']} rows_kept={stats['rows_kept']} "
        f"rows_dropped_overflow={stats['rows_dropped_overflow']} totals={json.dumps(totals)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
