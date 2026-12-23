#!/usr/bin/env python3
"""Print the realized-output figures quoted in README.md and manifest.toml.

Reads only the build products: index/<id>/samples.jsonl and
filtered/<id>/ingest_stats.json under the data root. Every "realized" number in
the recipe docs is copied from this output (not from author probes).
Usage: python3 -I scripts/realized_stats.py --data-root .data
"""
from __future__ import annotations

import argparse
import json
import os
import statistics

DATASET_ID = "aemo_nem_next_day_offer_sparse_maxavail_mw_u16"


def rng(xs):
    return f"{min(xs):,}-{max(xs):,} (median {statistics.median(xs):,})"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", default=".data")
    args = ap.parse_args()
    with open(os.path.join(args.data_root, "index", DATASET_ID, "samples.jsonl")) as fh:
        idx = [json.loads(line) for line in fh if line.strip()]
    with open(os.path.join(args.data_root, "filtered", DATASET_ID, "ingest_stats.json")) as fh:
        stats = json.load(fh)
    files = stats["files"]
    print(f"samples={len(idx)} values={sum(r['value_count'] for r in idx):,} "
          f"bytes={sum(r['sample_size_bytes'] for r in idx):,}")
    print(f"trading_dates={idx[0]['trading_date']}..{idx[-1]['trading_date']}")
    print("values_per_sample", rng([r["value_count"] for r in idx]))
    print("min_per_sample", rng([r["min"] for r in idx]))
    print("max_per_sample", rng([r["max"] for r in idx]))
    print("distinct_per_sample", rng([r["distinct_values"] for r in idx]))
    share = [100.0 * f["load_rows"] / f["sparse_rows"] for f in files]
    print(f"load_share_pct {min(share):.1f}-{max(share):.1f} (mean {statistics.mean(share):.1f})")
    print("sparse_rows", rng([f["sparse_rows"] for f in files]))
    print(f"csv_size_MB {min(f['csv_size'] for f in files) / 1e6:.1f}-"
          f"{max(f['csv_size'] for f in files) / 1e6:.1f}")
    if all("gen_duids" in f for f in files):
        print("gen_duids", rng([f["gen_duids"] for f in files]))
        print("load_duids", rng([f["load_duids"] for f in files]))
    print(f"load_rows_dropped_total={stats['load_rows_dropped']:,}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
