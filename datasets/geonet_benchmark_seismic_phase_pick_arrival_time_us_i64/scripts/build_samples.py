#!/usr/bin/env python3
"""Build int64 µs pick-time samples from the GeoNet benchmark metadata CSVs.

One sample per annual file metadata_events_<YYYY>.csv (the upstream
publication unit), single primary series:
  p_arrival_time_us_i64 <- column trace_P_arrival_time
(trace_S_arrival_time is not emitted; a stale s_arrival_time_us_i64 sample
directory from earlier builds is removed.)

value = calendar.timegm((Y, M, D, h, m, s)) * 1_000_000 + fraction_µs
with the fraction right-padded to 6 digits; exact Python ints, no floats.
Empty cells are missing and dropped (counted). Rows stay in published order;
nothing is sorted, deduplicated or delta coded. Local files only.

Structure statistic (not a transform): each P pick is tested against the
sample grid of its own trace, r = (p_us - start_us) % step with start_us =
trace_start_time (same exact parser) and step = round(1e6 / sampling rate);
on_grid = min(r, step - r) <= 5 µs.
"""
import argparse
import calendar
import csv
import hashlib
import json
import re
import shutil
import sys
from array import array
from pathlib import Path

DATASET_ID = "geonet_benchmark_seismic_phase_pick_arrival_time_us_i64"
YEARS = list(range(2013, 2026))
SERIES = [
    ("p_arrival_time_us_i64", "trace_P_arrival_time", "trace_P_status"),
]
STALE_SERIES = ["s_arrival_time_us_i64"]
GRID_TOL_US = 5
TS_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,6}))?Z$")
DAY_US = 86_400 * 1_000_000
LATTICE_10MS = 10_000

sys.path.insert(0, str(Path(__file__).resolve().parent))
from download_helper import HEADER  # noqa: E402  (pinned 63-column header)


def die(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def to_us(text: str, where: str, stats: dict) -> int:
    m = TS_RE.match(text)
    if not m:
        die(f"{where}: unparseable timestamp {text!r}")
    y, mo, d, h, mi, s = (int(m.group(i)) for i in range(1, 7))
    frac = m.group(7) or ""
    if not frac:
        stats["no_fraction"] += 1
    elif len(frac) < 6:
        stats["short_fraction"] += 1
    if not (1 <= mo <= 12 and 1 <= d <= 31 and h < 24 and mi < 60 and s <= 60):
        die(f"{where}: field out of range {text!r}")
    if s == 60:
        stats["leap_second"] += 1  # POSIX: 23:59:60 maps onto the next second
    return calendar.timegm((y, mo, d, h, mi, s, 0, 0, 0)) * 1_000_000 + int(frac.ljust(6, "0") or "0")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--download-dir", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_root)
    download_dir = Path(args.download_dir)
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)
    for stale in STALE_SERIES:
        sdir = data_root / "samples" / DATASET_ID / stale
        if sdir.exists():
            shutil.rmtree(sdir)
    for sid, _c, _s in SERIES:
        sdir = data_root / "samples" / DATASET_ID / sid
        sdir.mkdir(parents=True, exist_ok=True)
        for old in sdir.glob("*.bin"):
            old.unlink()

    inventory = {}
    inv_path = download_dir / "download_inventory.tsv"
    for line in inv_path.read_text().splitlines()[1:]:
        f = line.split("\t")
        inventory[int(f[0])] = f
    if sorted(inventory) != YEARS:
        die(f"download inventory years {sorted(inventory)} != {YEARS}")

    index_rows = []
    per_file = []
    for year in YEARS:
        path = download_dir / f"metadata_events_{year}.csv"
        if path.stat().st_size != int(inventory[year][2]):
            die(f"{path} size differs from inventory")
        lo = calendar.timegm((year, 1, 1, 0, 0, 0, 0, 0, 0)) * 1_000_000 - DAY_US
        hi = calendar.timegm((year + 1, 1, 1, 0, 0, 0, 0, 0, 0)) * 1_000_000 + DAY_US
        with path.open("r", encoding="ascii", newline="") as fh:
            reader = csv.reader(fh)
            header = next(reader)
            if ",".join(header) != HEADER:
                die(f"{path}: header differs from the pinned 63-column header")
            col = {name: i for i, name in enumerate(header)}
            i_src = col["source_id"]
            i_origin = col["source_origin_time"]
            i_start = col["trace_start_time"]
            i_rate = col["trace_sampling_rate_Hz"]
            grid_on = {sid: 0 for sid, _c, _s in SERIES}
            grid_by_status = {sid: {} for sid, _c, _s in SERIES}
            auto_ms_hist = {sid: [0] * 10 for sid, _c, _s in SERIES}
            auto_us_offsets = {sid: {} for sid, _c, _s in SERIES}
            step_counts = {}
            vals = {sid: [] for sid, _c, _s in SERIES}
            status = {sid: {} for sid, _c, _s in SERIES}
            lattice_by_status = {sid: {} for sid, _c, _s in SERIES}
            dropped = {sid: 0 for sid, _c, _s in SERIES}
            tstats = {"no_fraction": 0, "short_fraction": 0, "leap_second": 0}
            rows = 0
            events_seen = set()
            event_blocks = 0
            event_reentries = 0
            origin_inversions = 0
            prev_src = None
            prev_origin = None
            for row in reader:
                rows += 1
                if len(row) != 63:
                    die(f"{path}: row {rows} has {len(row)} fields")
                src = row[i_src]
                if src != prev_src:
                    if src in events_seen:
                        event_reentries += 1  # informational: event split over blocks
                    events_seen.add(src)
                    event_blocks += 1
                    origin = row[i_origin]
                    # 'YYYY-MM-DD HH:MM:SS[.ffffff]+00:00' compares lexically
                    if prev_origin is not None and origin < prev_origin:
                        origin_inversions += 1
                    prev_origin = origin
                    prev_src = src
                for sid, cname, sname in SERIES:
                    cell = row[col[cname]]
                    if cell == "":
                        dropped[sid] += 1
                        continue
                    v = to_us(cell, f"{path.name}:{rows}:{cname}", tstats)
                    if not (lo <= v < hi):
                        die(f"{path.name}:{rows}: {cname} {cell} outside year {year} +-1 day")
                    vals[sid].append(v)
                    st = row[col[sname]] or "(empty)"
                    status[sid][st] = status[sid].get(st, 0) + 1
                    if v % LATTICE_10MS == 0:
                        lattice_by_status[sid][st] = lattice_by_status[sid].get(st, 0) + 1
                    start_us = to_us(row[i_start], f"{path.name}:{rows}:trace_start_time", {"no_fraction": 0, "short_fraction": 0, "leap_second": 0})
                    step = round(1_000_000 / float(row[i_rate]))
                    if step <= 0:
                        die(f"{path.name}:{rows}: bad sampling rate {row[i_rate]!r}")
                    step_counts[step] = step_counts.get(step, 0) + 1
                    r = (v - start_us) % step
                    if min(r, step - r) <= GRID_TOL_US:
                        grid_on[sid] += 1
                        grid_by_status[sid][st] = grid_by_status[sid].get(st, 0) + 1
                    if st == "automatic":
                        auto_ms_hist[sid][v % 10_000 // 1_000] += 1
                        off = v % 10_000
                        auto_us_offsets[sid][off] = auto_us_offsets[sid].get(off, 0) + 1
        file_stats = {
            "year": year, "source_file": path.name, "source_rows": rows, "events": event_blocks,
            "event_origin_inversions": origin_inversions, "event_block_reentries": event_reentries, "timestamp_format": tstats, "series": {},
        }
        for sid, cname, _s in SERIES:
            v = vals[sid]
            n = len(v)
            if n < 1000:
                die(f"{path.name}: {cname} has only {n} values")
            arr = array("q", v)
            if sys.byteorder != "little":
                arr.byteswap()
            data = arr.tobytes()
            rel = Path("samples") / DATASET_ID / sid / f"{year}.bin"
            (data_root / rel).write_bytes(data)
            distinct = len(set(v))
            adjacent = sum(1 for a, b in zip(v, v[1:]) if a == b)
            negative = sum(1 for a, b in zip(v, v[1:]) if b < a)
            lattice = sum(1 for x in v if x % LATTICE_10MS == 0)
            manual = status[sid].get("manual", 0)
            row = {
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": str(rel),
                "numeric_kind": "int",
                "bit_width": 64,
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(data),
                "value_count": n,
                "year": year,
                "source_file": path.name,
                "source_column": cname,
                "source_rows": rows,
                "dropped_empty": dropped[sid],
                "min": min(arr),
                "max": max(arr),
                "distinct_values": distinct,
                "exact_duplicates": n - distinct,
                "adjacent_repeats": adjacent,
                "negative_delta_fraction": round(negative / (n - 1), 6),
                "lattice_10ms_fraction": round(lattice / n, 6),
                "manual_fraction": round(manual / n, 6),
                "sample_grid_fraction": round(grid_on[sid] / n, 6),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
            if distinct < 2:
                die(f"{rel}: constant series")
            index_rows.append(row)
            file_stats["series"][sid] = {
                "values": n, "dropped_empty": dropped[sid], "status_counts": status[sid],
                "lattice_10ms_by_status": lattice_by_status[sid],
                "exact_duplicates": n - distinct, "exact_duplicate_fraction": round((n - distinct) / n, 6),
                "adjacent_repeats": adjacent, "negative_delta_fraction": row["negative_delta_fraction"],
                "lattice_10ms_fraction": row["lattice_10ms_fraction"], "manual_fraction": row["manual_fraction"],
                "sample_grid_tolerance_us": GRID_TOL_US, "sample_step_us_counts": {str(k): c for k, c in sorted(step_counts.items())},
                "sample_grid_on": grid_on[sid], "sample_grid_fraction": row["sample_grid_fraction"],
                "sample_grid_on_by_status": grid_by_status[sid],
                "sample_grid_fraction_by_status": {k: round(grid_by_status[sid].get(k, 0) / c, 6) for k, c in status[sid].items()},
                "automatic_ms_offset_histogram": auto_ms_hist[sid],
                "automatic_top_us_offsets": [[o, c] for o, c in sorted(auto_us_offsets[sid].items(), key=lambda t: (-t[1], t[0]))[:4]],
            }
            print(f"{year} {sid}: rows={rows} values={n} dropped_empty={dropped[sid]} "
                  f"dup={n - distinct} adj={adjacent} neg={row['negative_delta_fraction']} "
                  f"lat10ms={row['lattice_10ms_fraction']} grid={row['sample_grid_fraction']} "
                  f"grid_by_status={file_stats['series'][sid]['sample_grid_fraction_by_status']} "
                  f"auto_ms_hist={auto_ms_hist[sid]} top_us={file_stats['series'][sid]['automatic_top_us_offsets']} manual={row['manual_fraction']}")
        print(f"{year}: event_blocks={event_blocks} reentries={event_reentries} origin_inversions={origin_inversions} ts={tstats}")
        per_file.append(file_stats)

    with (index_dir / "samples.jsonl").open("w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    totals = {}
    for sid, _c, _s in SERIES:
        rs = [r for r in index_rows if r["series_id"] == sid]
        totals[sid] = {
            "sample_count": len(rs),
            "total_size_bytes": sum(r["sample_size_bytes"] for r in rs),
            "value_count": sum(r["value_count"] for r in rs),
            "dropped_empty": sum(r["dropped_empty"] for r in rs),
            "exact_duplicates": sum(r["exact_duplicates"] for r in rs),
        }
        print(f"TOTAL {sid}: {totals[sid]}")
    (filtered_dir / "build_stats.json").write_text(json.dumps({"totals": totals, "files": per_file}, indent=1) + "\n")


if __name__ == "__main__":
    main()
