#!/usr/bin/env python3
"""Build per-station-month uint8 bike-count samples from the Bicing monthly CSVs.

Each monthly 7z member is streamed through `bsdtar -xOf` (never extracted to
disk) and parsed with the csv module. Rows are grouped by station_id and kept
in last_updated order (stable sort, so repeated stale snapshots stay in their
published order and are never deduplicated). Two homogeneous series are
emitted, one sample per (series, month, station):

  mechanical_bikes_available_u8  <- num_bikes_available_types.mechanical
  ebikes_available_u8            <- num_bikes_available_types.ebike
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path

DATASET_ID = "opendata_bcn_bicing_station_bikes_available_u8"
HEADER = ["station_id", "num_bikes_available", "num_bikes_available_types.mechanical",
          "num_bikes_available_types.ebike", "num_docks_available", "last_reported",
          "is_charging_station", "status", "is_installed", "is_renting", "is_returning",
          "traffic", "last_updated", "ttl", "V1"]
I_STATION, I_TOTAL, I_MECH, I_EBIKE, I_LU = 0, 1, 2, 3, 12
SERIES = [("mechanical_bikes_available_u8", "mech"), ("ebikes_available_u8", "ebike")]
MIN_ROWS = 288  # one day of ~5-minute snapshots; shorter station-months are fragments
MISSING_TOKENS = {"", "NA"}


def load_sources(path: Path) -> list[dict]:
    with path.open() as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if len(rows) != 12:
        raise SystemExit(f"expected 12 sources, got {len(rows)}")
    return rows


def parse_month(archive: Path, month: str, stats: dict):
    proc = subprocess.Popen(["bsdtar", "-xOf", str(archive)], stdout=subprocess.PIPE)
    text = io.TextIOWrapper(proc.stdout, encoding="utf-8", newline="")
    reader = csv.reader(text)
    header = next(reader)
    if header != HEADER:
        raise SystemExit(f"{month}: unexpected header {header}")
    stations: dict[int, list] = {}
    n_rows = n_kept = n_missing = n_negative = n_sum_mismatch = 0
    for row in reader:
        n_rows += 1
        if len(row) != len(HEADER):
            raise SystemExit(f"{month}: row {n_rows} has {len(row)} fields")
        sid_s, mech_s, ebike_s, lu_s = row[I_STATION], row[I_MECH], row[I_EBIKE], row[I_LU]
        if (sid_s in MISSING_TOKENS or mech_s in MISSING_TOKENS or ebike_s in MISSING_TOKENS
                or lu_s in MISSING_TOKENS):
            n_missing += 1
            continue
        if ((mech_s[:1] == "-" and mech_s[1:].isdigit()) or (ebike_s[:1] == "-" and ebike_s[1:].isdigit())):
            # Physically impossible negative counts (operator glitch, Jan-May 2024
            # e-bike column only): dropped from both series and counted.
            n_negative += 1
            continue
        if not (sid_s.isdigit() and mech_s.isdigit() and ebike_s.isdigit() and lu_s.isdigit()):
            raise SystemExit(f"{month}: non-integer value in row {n_rows}: {row}")
        mech = int(mech_s)
        ebike = int(ebike_s)
        if mech > 255 or ebike > 255:
            raise SystemExit(f"{month}: count above uint8 range in row {n_rows}: {row}")
        tot = row[I_TOTAL]
        if tot.isdigit() and int(tot) != mech + ebike:
            n_sum_mismatch += 1
        sid = int(sid_s)
        rec = stations.get(sid)
        if rec is None:
            rec = stations[sid] = [array.array("q"), bytearray(), bytearray()]
        rec[0].append(int(lu_s))
        rec[1].append(mech)
        rec[2].append(ebike)
        n_kept += 1
    text.close()
    rc = proc.wait()
    if rc != 0:
        raise SystemExit(f"{month}: bsdtar exited with status {rc}")
    stats.update(rows=n_rows, kept_rows=n_kept, dropped_missing_rows=n_missing,
                 dropped_negative_count_rows=n_negative,
                 total_ne_mech_plus_ebike_rows=n_sum_mismatch, stations_seen=len(stations))
    return stations


def order_record(rec):
    lu, mech, ebike = rec
    n = len(lu)
    if all(lu[i] <= lu[i + 1] for i in range(n - 1)):
        return lu, bytes(mech), bytes(ebike), False
    idx = sorted(range(n), key=lu.__getitem__)  # stable: ties keep published order
    return (array.array("q", (lu[i] for i in idx)), bytes(mech[i] for i in idx),
            bytes(ebike[i] for i in idx), True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", type=Path, required=True)
    ap.add_argument("--data-root", type=Path, required=True)
    args = ap.parse_args()

    root = args.data_root
    dl = root / "downloads" / DATASET_ID
    samples = root / "samples" / DATASET_ID
    index_dir = root / "index" / DATASET_ID
    filtered = root / "filtered" / DATASET_ID
    for d in (index_dir, filtered):
        d.mkdir(parents=True, exist_ok=True)
    for sid, _ in SERIES:
        (samples / sid).mkdir(parents=True, exist_ok=True)

    index_rows = []
    month_stats = []
    for src in load_sources(args.sources):
        month = src["month"]
        archive = dl / src["filename"]
        if not archive.is_file() or archive.stat().st_size != int(src["size_bytes"]):
            raise SystemExit(f"missing or wrong-size local archive {archive}; run download.sh")
        st = {"month": month}
        stations = parse_month(archive, month, st)
        short = constant = resorted = emitted = 0
        for station in sorted(stations):
            lu, mech, ebike, was_sorted = order_record(stations[station])
            resorted += was_sorted
            if len(lu) < MIN_ROWS:
                short += 1
                continue
            if min(mech) == max(mech) and min(ebike) == max(ebike):
                constant += 1
                continue
            emitted += 1
            for series_id, key in SERIES:
                payload = mech if key == "mech" else ebike
                name = f"{month}_station_{station:04d}.bin"
                out = samples / series_id / name
                tmp = out.with_suffix(".bin.tmp")
                tmp.write_bytes(payload)
                os.replace(tmp, out)
                index_rows.append({
                    "dataset_id": DATASET_ID,
                    "series_id": series_id,
                    "sample_path": f"samples/{DATASET_ID}/{series_id}/{name}",
                    "numeric_kind": "uint",
                    "bit_width": 8,
                    "endianness": "little",
                    "element_size_bytes": 1,
                    "sample_size_bytes": len(payload),
                    "value_count": len(payload),
                    "month": month,
                    "station_id": station,
                    "first_last_updated": lu[0],
                    "final_last_updated": lu[-1],
                    "min": min(payload),
                    "max": max(payload),
                    "sha256": hashlib.sha256(payload).hexdigest(),
                })
        st.update(station_months_emitted=emitted, dropped_short_station_months=short,
                  dropped_constant_station_months=constant, resorted_station_months=resorted)
        month_stats.append(st)
        print(json.dumps(st), flush=True)

    tmp = index_dir / "samples.jsonl.tmp"
    with tmp.open("w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, index_dir / "samples.jsonl")

    summary = {"months": month_stats, "series": {}}
    for series_id, _ in SERIES:
        rows = [r for r in index_rows if r["series_id"] == series_id]
        counts = sorted(r["value_count"] for r in rows)
        summary["series"][series_id] = {
            "sample_count": len(rows),
            "total_size_bytes": sum(counts),
            "median_value_count": counts[len(counts) // 2] if counts else 0,
            "min_value_count": counts[0] if counts else 0,
        }
    (filtered / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(json.dumps(summary["series"], indent=1))


if __name__ == "__main__":
    sys.exit(main())
