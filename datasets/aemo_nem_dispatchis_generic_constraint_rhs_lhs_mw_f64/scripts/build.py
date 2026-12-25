"""Build RHS / LHS float64 samples from the downloaded DispatchIS day archives.

One sample per trading-day archive per series: every kept (INTERVENTION = 0)
DISPATCH.CONSTRAINT row of the day's 5-minute reports, interval time order,
then published constraint order. Little-endian IEEE-754 float64.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dispatchis  # noqa: E402

DATASET_ID = "aemo_nem_dispatchis_generic_constraint_rhs_lhs_mw_f64"
SERIES = (("rhs_mw_f64", "rhs"), ("lhs_mw_f64", "lhs"))


def read_days(recipe_dir: Path) -> list[tuple[str, int]]:
    out = []
    for line in (recipe_dir / "scripts" / "days.tsv").read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        day, size = line.split("\t")
        out.append((day, int(size)))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    recipe_dir = Path(args.recipe_dir)
    root = Path(args.data_root)
    downloads = root / "downloads" / DATASET_ID
    samples = root / "samples" / DATASET_ID
    index_dir = root / "index" / DATASET_ID
    filtered = root / "filtered" / DATASET_ID
    days = read_days(recipe_dir)

    missing = [d for d, size in days
               if not (downloads / f"PUBLIC_DISPATCHIS_{d}.zip").is_file()
               or (downloads / f"PUBLIC_DISPATCHIS_{d}.zip").stat().st_size != size]
    if missing:
        print(f"FATAL: {len(missing)} pinned day archive(s) missing or wrong size: {missing[:5]} (run download.sh)", file=sys.stderr)
        return 1

    if samples.exists():
        shutil.rmtree(samples)
    for series_id, _ in SERIES:
        (samples / series_id).mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered.mkdir(parents=True, exist_ok=True)

    rows_out = []
    day_stats = []
    for day, _size in days:
        decoded = dispatchis.decode_day(str(downloads / f"PUBLIC_DISPATCHIS_{day}.zip"), day)
        stats = dispatchis.day_stats(decoded)
        rhs, lhs = dispatchis.flatten(decoded)
        day_stats.append(stats)
        for series_id, key in SERIES:
            values = rhs if key == "rhs" else lhs
            blob = struct.pack(f"<{len(values)}d", *values)
            rel = f"samples/{DATASET_ID}/{series_id}/{day}.bin"
            (root / rel).write_bytes(blob)
            stored = struct.unpack(f"<{len(values)}d", blob)
            rows_out.append({
                "dataset_id": DATASET_ID,
                "series_id": series_id,
                "sample_path": rel,
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(blob),
                "value_count": len(values),
                "trading_day": day,
                "interval_reports": stats["interval_reports"],
                "min": min(stored),
                "max": max(stored),
                "distinct_values": len(set(stored)),
            })
        print(f"day {day} intervals={stats['interval_reports']} rows={stats['rows']} "
              f"per_interval={stats['rows_per_interval_min']}..{stats['rows_per_interval_max']} "
              f"intervention_dropped={stats['intervention_rows_dropped']}", flush=True)

    rows_out.sort(key=lambda r: (r["series_id"] != "rhs_mw_f64", r["trading_day"]))
    tmp = index_dir / "samples.jsonl.tmp"
    with tmp.open("w") as fh:
        for row in rows_out:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, index_dir / "samples.jsonl")

    summary = {"days": day_stats}
    for series_id, _ in SERIES:
        sel = [r for r in rows_out if r["series_id"] == series_id]
        summary[series_id] = {
            "sample_count": len(sel),
            "total_size_bytes": sum(r["sample_size_bytes"] for r in sel),
            "total_values": sum(r["value_count"] for r in sel),
        }
    summary["days_with_missing_intervals"] = [s["day"] for s in day_stats if s["missing_intervals"]]
    summary["intervention_rows_dropped"] = sum(s["intervention_rows_dropped"] for s in day_stats)
    (filtered / "ingest_stats.json").write_text(json.dumps(summary, indent=1))
    for series_id, _ in SERIES:
        print(f"series {series_id} " + json.dumps(summary[series_id]))
    print(f"days_with_missing_intervals={summary['days_with_missing_intervals']} "
          f"intervention_rows_dropped={summary['intervention_rows_dropped']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
