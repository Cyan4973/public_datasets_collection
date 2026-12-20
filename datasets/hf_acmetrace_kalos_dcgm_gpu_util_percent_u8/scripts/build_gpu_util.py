#!/usr/bin/env python3
"""Build uint8 DCGM GPU-utilization segments from the AcmeTrace Kalos GPU_UTIL.csv.

The CSV is wide: row 0 is ``Time,<node-ip>-<gpu>,...`` (2,344 GPU columns),
each further row is one 15-s Prometheus scrape timestamp. A cell is either
blank (GPU not reporting) or an integer-valued percent printed as ``NN.0``.

Policy (mirrored independently by verify_gpu_util.py):
* each GPU column is split into contiguous runs of non-blank cells; a run
  also ends whenever the timestamp step between consecutive rows is not
  exactly 15 s (whole-row outages in the trace);
* a run is kept as one sample when it has >= --min-segment values, is not
  constant, and its bytes are not identical to an earlier kept run (scan
  order: run close order, which is deterministic); everything else is listed
  in filtered/<id>/dropped_segments.tsv;
* every non-blank cell must parse as a finite float that is integer-valued
  and in 0..100; anything else is fatal (no rounding, no clamping).

Streaming with csv.reader; memory is bounded by one array('B') per column.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import re
import shutil
import sys
from array import array
from datetime import datetime
from pathlib import Path

SERIES_ID = "gpu_util_percent_u8"
HEADER_RE = re.compile(r"172\.31\.\d{1,3}\.\d{1,3}-([0-7])")


def fatal(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset-id", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--source", required=True)
    ap.add_argument("--expect-columns", type=int, required=True)
    ap.add_argument("--step-seconds", type=int, required=True)
    ap.add_argument("--min-segment", type=int, required=True)
    args = ap.parse_args()

    data_root = Path(args.data_root)
    ds = args.dataset_id
    out_dir = data_root / "samples" / ds / SERIES_ID
    index_dir = data_root / "index" / ds
    filt_dir = data_root / "filtered" / ds
    for d in (out_dir, index_dir, filt_dir):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True)

    lut = {f"{v}.0": v for v in range(101)}
    odd_spellings: dict[str, int] = {}

    def parse_odd(tok: str, row_no: int, col: int) -> int:
        try:
            f = float(tok)
        except ValueError:
            fatal(f"row {row_no} column {col}: non-numeric cell {tok!r}")
        if not math.isfinite(f) or f != int(f) or not 0 <= f <= 100:
            fatal(f"row {row_no} column {col}: value {tok!r} not an integer percent in 0..100")
        odd_spellings[tok] = odd_spellings.get(tok, 0) + 1
        return int(f)

    ncols = args.expect_columns
    step = args.step_seconds
    min_seg = args.min_segment

    runs: list[array | None] = [None] * ncols
    run_start: list[int] = [0] * ncols
    run_start_ts: list[str] = [""] * ncols
    seen_payload: dict[str, str] = {}
    index_rows: list[dict] = []
    dropped: list[tuple] = []
    kept_hist = [0] * 101
    all_hist = [0] * 101
    stats = {
        "rows": 0,
        "blank_cells": 0,
        "filled_cells": 0,
        "time_gaps": [],
        "step_histogram": {},
        "dropped_short_segments": 0,
        "dropped_short_values": 0,
        "dropped_constant_segments": 0,
        "dropped_constant_values": 0,
        "dropped_duplicate_segments": 0,
        "dropped_duplicate_values": 0,
        "end_reasons_kept": {"blank": 0, "time_gap": 0, "eof": 0},
    }

    cur_row = 0
    cur_ts = ""
    prev_ts = ""

    def close(j: int, reason: str) -> None:
        r = runs[j]
        runs[j] = None
        n = len(r)
        payload = r.tobytes()
        counts = [payload.count(bytes((v,))) for v in range(101)]
        if sum(counts) != n:
            fatal("internal histogram mismatch")
        for v in range(101):
            all_hist[v] += counts[v]
        col = j + 1
        start = run_start[j]
        end = start + n - 1
        end_ts = prev_ts  # timestamp of the run's last row
        distinct = sum(1 for c in counts if c)
        if n < min_seg:
            stats["dropped_short_segments"] += 1
            stats["dropped_short_values"] += n
            dropped.append((col, start, n, "short", ""))
            return
        if distinct == 1:
            stats["dropped_constant_segments"] += 1
            stats["dropped_constant_values"] += n
            dropped.append((col, start, n, "constant", str(payload[0])))
            return
        digest = hashlib.sha256(payload).hexdigest()
        name = f"c{col:04d}_r{start:06d}.u8"
        if digest in seen_payload:
            stats["dropped_duplicate_segments"] += 1
            stats["dropped_duplicate_values"] += n
            dropped.append((col, start, n, "duplicate", seen_payload[digest]))
            return
        seen_payload[digest] = name
        (out_dir / name).write_bytes(payload)
        for v in range(101):
            kept_hist[v] += counts[v]
        mode_v = max(range(101), key=lambda v: (counts[v], -v))
        stats["end_reasons_kept"][reason] += 1
        index_rows.append({
            "dataset_id": ds,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{ds}/{SERIES_ID}/{name}",
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": n,
            "value_count": n,
            "source_column": col,
            "gpu_index": gpu_index[j],
            "start_row": start,
            "end_row": end,
            "start_time": run_start_ts[j],
            "end_time": end_ts,
            "end_reason": reason,
            "min": min(v for v in range(101) if counts[v]),
            "max": max(v for v in range(101) if counts[v]),
            "distinct_values": distinct,
            "zero_count": counts[0],
            "hundred_count": counts[100],
            "mode_value": mode_v,
            "mode_count": counts[mode_v],
            "sha256": digest,
        })

    with open(args.source, "r", encoding="ascii", newline="") as fh:
        reader = csv.reader(fh)
        header = next(reader)
        if len(header) != ncols + 1 or header[0] != "Time":
            fatal(f"header has {len(header)} fields, first {header[0]!r}")
        if len(set(header)) != len(header):
            fatal("duplicate header names")
        gpu_index = []
        for h in header[1:]:
            m = HEADER_RE.fullmatch(h)
            if not m:
                fatal(f"unexpected column name {h!r}")
            gpu_index.append(int(m.group(1)))
        prev_dt = None
        first_ts = ""
        for row in reader:
            cur_row += 1
            if len(row) != ncols + 1:
                fatal(f"row {cur_row} has {len(row)} fields")
            cur_ts = row[0]
            try:
                dt = datetime.fromisoformat(cur_ts)
            except ValueError:
                fatal(f"row {cur_row}: bad timestamp {cur_ts!r}")
            if dt.utcoffset() is None:
                fatal(f"row {cur_row}: timestamp without offset {cur_ts!r}")
            if prev_dt is not None:
                delta = (dt - prev_dt).total_seconds()
                if delta <= 0:
                    fatal(f"row {cur_row}: non-increasing timestamp {cur_ts!r}")
                key = str(int(delta)) if delta == int(delta) else str(delta)
                stats["step_histogram"][key] = stats["step_histogram"].get(key, 0) + 1
                if delta != step:
                    stats["time_gaps"].append({"row": cur_row, "from": prev_ts, "to": cur_ts, "seconds": delta})
                    for j in range(ncols):
                        if runs[j] is not None:
                            close(j, "time_gap")
            if prev_dt is None:
                first_ts = cur_ts
            prev_dt = dt
            blanks = 0
            for j, x in enumerate(row[1:]):
                if x:
                    v = lut.get(x)
                    if v is None:
                        v = parse_odd(x, cur_row, j + 1)
                    r = runs[j]
                    if r is None:
                        r = runs[j] = array("B")
                        run_start[j] = cur_row
                        run_start_ts[j] = cur_ts
                    r.append(v)
                else:
                    blanks += 1
                    if runs[j] is not None:
                        close(j, "blank")
            stats["blank_cells"] += blanks
            stats["filled_cells"] += ncols - blanks
            prev_ts = cur_ts
            if cur_row % 10000 == 0:
                print(f"  rows={cur_row} ts={cur_ts} kept_samples={len(index_rows)}", flush=True)
        for j in range(ncols):
            if runs[j] is not None:
                close(j, "eof")

    stats["rows"] = cur_row
    stats["first_time"] = first_ts
    stats["last_time"] = prev_ts
    if sum(all_hist) != stats["filled_cells"]:
        fatal("filled-cell total mismatch")

    index_rows.sort(key=lambda r: (r["source_column"], r["start_row"]))
    dropped.sort()
    with open(index_dir / "samples.jsonl", "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with open(filt_dir / "dropped_segments.tsv", "w") as fh:
        fh.write("source_column\tstart_row\tlength\treason\tdetail\n")
        for d in dropped:
            fh.write("\t".join(str(x) for x in d) + "\n")

    kept_values = sum(kept_hist)
    cols_kept = len({r["source_column"] for r in index_rows})
    sizes = sorted(r["value_count"] for r in index_rows)
    stats.update({
        "header_columns": ncols,
        "odd_spellings": odd_spellings,
        "kept_samples": len(index_rows),
        "kept_values": kept_values,
        "columns_with_kept_samples": cols_kept,
        "columns_without_kept_samples": ncols - cols_kept,
        "median_sample_values": sizes[len(sizes) // 2] if sizes else 0,
        "min_sample_values": sizes[0] if sizes else 0,
        "max_sample_values": sizes[-1] if sizes else 0,
        "kept_value_histogram": kept_hist,
        "all_value_histogram": all_hist,
        "kept_share_0": kept_hist[0] / kept_values if kept_values else 0,
        "kept_share_100": kept_hist[100] / kept_values if kept_values else 0,
        "kept_top10": sorted(((kept_hist[v], v) for v in range(101)), reverse=True)[:10],
    })
    with open(filt_dir / "ingest_stats.json", "w") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
        fh.write("\n")
    print(json.dumps({k: stats[k] for k in (
        "rows", "blank_cells", "filled_cells", "kept_samples", "kept_values",
        "columns_with_kept_samples", "median_sample_values", "min_sample_values",
        "max_sample_values", "kept_share_0", "kept_share_100", "dropped_short_segments",
        "dropped_short_values", "dropped_constant_segments", "dropped_constant_values",
        "dropped_duplicate_segments", "step_histogram", "end_reasons_kept", "odd_spellings")}, indent=1))
    print(f"time_gaps={len(stats['time_gaps'])}")
    if not index_rows:
        fatal("no samples kept")


if __name__ == "__main__":
    main()
