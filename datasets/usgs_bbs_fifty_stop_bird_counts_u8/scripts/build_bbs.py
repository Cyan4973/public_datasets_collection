#!/usr/bin/env python3
"""Build per-route uint8 stop-count samples from the BBS 50-StopData.zip.

Pure standard library. Reads Fifty1.csv..Fifty10.csv directly from the pinned
ZIP (no extraction), keeps RPID 101 (standard runs) only, drops whole
species-run records that contain any stop count above 255, and writes one
sample per BBS route (CountryNum, StateNum, Route): every kept record of that
route in source file order, row-major, 50 uint8 stop counts per record.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import sys
import zipfile
from pathlib import Path

DATASET_ID = "usgs_bbs_fifty_stop_bird_counts_u8"
SERIES_ID = "bbs_stop_count_u8"
MEMBERS = [f"50-StopData/Fifty{i}.csv" for i in range(1, 11)]
STOP_COLS = [f"Stop{i}" for i in range(1, 51)]
HEADER = ["RouteDataID", "CountryNum", "StateNum", "Route", "RPID", "Year", "AOU"] + STOP_COLS
KEEP_RPID = 101
MAX_U8 = 255


def route_name(country: int, state: int, route: int) -> str:
    return f"route_c{country:03d}_s{state:02d}_r{route:03d}.bin"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zip", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()

    data_root = Path(args.data_root)
    samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"

    zf = zipfile.ZipFile(args.zip)
    names = {zi.filename for zi in zf.infolist() if not zi.is_dir()}
    missing = [m for m in MEMBERS if m not in names]
    if missing:
        raise SystemExit(f"missing members: {missing}")

    routes: dict[tuple[int, int, int], bytearray] = {}
    route_records: dict[tuple[int, int, int], int] = {}
    route_runs: dict[tuple[int, int, int], set[int]] = {}
    route_years: dict[tuple[int, int, int], set[int]] = {}
    route_file: dict[tuple[int, int, int], str] = {}
    run_meta: dict[int, tuple[int, int, int, int, int]] = {}
    seen_keys: set[int] = set()
    rpid_counts: dict[str, int] = {}
    per_file: dict[str, int] = {}
    dropped: list[dict] = []
    dropped_values_over = 0
    hist = [0] * 256

    for member in MEMBERS:
        rows = 0
        with zf.open(member) as fb:
            reader = csv.reader(io.TextIOWrapper(fb, encoding="ascii", newline=""))
            header = next(reader)
            if header != HEADER:
                raise SystemExit(f"{member}: unexpected header {header[:10]}...")
            last_key = None
            for row in reader:
                rows += 1
                if len(row) != 57:
                    raise SystemExit(f"{member} row {rows}: {len(row)} fields")
                rdid = int(row[0])
                country, state, route, rpid, year, aou = (int(x) for x in row[1:7])
                rpid_counts[row[4]] = rpid_counts.get(row[4], 0) + 1
                # integrity: (RouteDataID, AOU) unique, RouteDataID metadata consistent
                k = rdid * 100000 + aou
                if k in seen_keys:
                    raise SystemExit(f"duplicate record RouteDataID={rdid} AOU={aou}")
                seen_keys.add(k)
                meta = (country, state, route, rpid, year)
                if run_meta.setdefault(rdid, meta) != meta:
                    raise SystemExit(f"inconsistent RouteDataID {rdid}: {meta} vs {run_meta[rdid]}")
                if rpid != KEEP_RPID:
                    continue
                vals = [int(x) for x in row[7:57]]
                if min(vals) < 0:
                    raise SystemExit(f"negative count RouteDataID={rdid} AOU={aou}")
                key = (country, state, route)
                if key != last_key:
                    if key in route_file and route_file[key] != member:
                        raise SystemExit(f"route {key} spans files {route_file[key]} and {member}")
                    route_file[key] = member
                    last_key = key
                if max(vals) > MAX_U8:
                    n_over = sum(1 for v in vals if v > MAX_U8)
                    dropped_values_over += n_over
                    dropped.append({"RouteDataID": rdid, "AOU": aou, "country": country, "state": state,
                                    "route": route, "year": year, "max": max(vals), "values_over_255": n_over})
                    continue
                buf = routes.setdefault(key, bytearray())
                buf.extend(bytes(vals))
                route_records[key] = route_records.get(key, 0) + 1
                route_runs.setdefault(key, set()).add(rdid)
                route_years.setdefault(key, set()).add(year)
                for v in vals:
                    hist[v] += 1
        per_file[member] = rows
        print(f"parsed {member} rows={rows}", flush=True)

    samples_dir.mkdir(parents=True, exist_ok=True)
    for old in samples_dir.glob("*.bin"):
        old.unlink()
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    total_bytes = 0
    with index_path.open("w", encoding="utf-8") as idx:
        for key in sorted(routes):
            buf = routes[key]
            name = route_name(*key)
            path = samples_dir / name
            path.write_bytes(bytes(buf))
            total_bytes += len(buf)
            row = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(path.relative_to(data_root)),
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": len(buf),
                "value_count": len(buf),
                "sample_shape": [route_records[key], 50],
                "country_num": key[0],
                "state_num": key[1],
                "route": key[2],
                "source_member": route_file[key],
                "record_count": route_records[key],
                "run_count": len(route_runs[key]),
                "year_min": min(route_years[key]),
                "year_max": max(route_years[key]),
                "min": min(buf),
                "max": max(buf),
                "sha256": hashlib.sha256(buf).hexdigest(),
            }
            idx.write(json.dumps(row, sort_keys=True) + "\n")

    total_vals = sum(hist)
    stats = {
        "dataset_id": DATASET_ID,
        "members": per_file,
        "rows_total": sum(per_file.values()),
        "rpid_counts": rpid_counts,
        "kept_rpid": KEEP_RPID,
        "routes": len(routes),
        "kept_records": sum(route_records.values()),
        "kept_values": total_vals,
        "total_sample_bytes": total_bytes,
        "dropped_records_over_255": len(dropped),
        "dropped_values_over_255": dropped_values_over,
        "dropped_records": dropped,
        "value_histogram": {str(v): c for v, c in enumerate(hist) if c},
        "zero_fraction": hist[0] / total_vals if total_vals else None,
    }
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"routes={len(routes)} kept_records={stats['kept_records']} kept_values={total_vals} "
          f"bytes={total_bytes} dropped_records_over_255={len(dropped)} "
          f"dropped_values_over_255={dropped_values_over} zero_fraction={stats['zero_fraction']:.4f}")


if __name__ == "__main__":
    sys.exit(main())
