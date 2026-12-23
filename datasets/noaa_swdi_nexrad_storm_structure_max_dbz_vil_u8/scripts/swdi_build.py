#!/usr/bin/env python3
"""Build uint8 MAX_REFLECT radar-year samples from NCEI SWDI nx3structure CSV gzips.

Standard library only. Each yearly gzip is streamed line by line; rows are
bucketed by WSR_ID into per-radar bytearrays (one byte per detection),
preserving the stored row order exactly. The NCEI export lists the cells of
each (WSR_ID, ZTIME) volume scan in non-decreasing MAX_REFLECT order; the
build counts violations of that invariant (it never re-sorts) and fails if any
are found, because a year without it is a different serialization regime.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

DATASET_ID = "noaa_swdi_nexrad_storm_structure_max_dbz_vil_u8"
SERIES_ID = "max_reflect_dbz_u8"
HEADER = "#ZTIME,LON,LAT,WSR_ID,CELL_ID,RANGE,AZIMUTH,BASE_HEIGHT,TOP_HEIGHT,VIL,MAX_REFLECT,HEIGHT"
# WSR-88D identifiers: CONUS K***, Alaska/Pacific P***, and Puerto Rico TJUA.
# Every other T-prefixed ID would be a TDWR and is excluded.
WSR88D_RE = re.compile(rb"^(?:[KP][A-Z]{3}|TJUA)$")
# IDs that match the pattern but are not WSR-88D sites. KJUA (2020) repeats
# TJUA rows at the same ZTIME with only the ID changed; Puerto Rico's
# WSR-88D is TJUA and no WSR-88D site is named KJUA.
EXCLUDED_ALIAS_IDS = {b"KJUA"}
I_VIL, I_MR = 9, 10
MIN_DETECTIONS = 1000


def parse_year_files(items: list[str]) -> list[tuple[int, Path]]:
    out = []
    for item in items:
        year, _, path = item.partition("=")
        out.append((int(year), Path(path)))
    return sorted(out)


def is_uint8_token(tok: bytes) -> bool:
    return tok.isdigit() and len(tok) <= 3 and int(tok) <= 255


def stream_year(year: int, path: Path) -> tuple[dict[bytes, bytearray], dict]:
    stats = {
        "year": year,
        "file": path.name,
        "header_lines": 0,
        "data_rows": 0,
        "kept_rows": 0,
        "dropped_wrong_field_count": 0,
        "dropped_bad_ztime": 0,
        "dropped_non_wsr88d_id": 0,
        "dropped_alias_id": 0,
        "dropped_bad_vil_or_max_reflect": 0,
        "dropped_exact_duplicate_within_scan": 0,
        "exact_duplicates_by_radar": {},
        "non_wsr88d_ids": {},
        "ztime_order_inversions_within_radar": 0,
        "same_scan_consecutive_pairs": 0,
        "max_reflect_order_violations_within_scan": 0,
    }
    buffers: dict[bytes, bytearray] = {}
    last_time: dict[bytes, bytes] = {}
    last_mr: dict[bytes, int] = {}
    # Full row bodies already kept in the current volume scan of each radar.
    scan_rows: dict[bytes, set[bytes]] = {}
    year_prefix = str(year).encode()
    header_ok = False
    with gzip.open(path, "rb") as fh:
        for raw in fh:
            if raw.startswith(b"#"):
                stats["header_lines"] += 1
                if raw.rstrip(b"\r\n").decode("ascii", "replace") == HEADER:
                    header_ok = True
                continue
            line = raw.rstrip(b"\r\n")
            if not line:
                continue
            stats["data_rows"] += 1
            f = line.split(b",")
            if len(f) != 12:
                stats["dropped_wrong_field_count"] += 1
                continue
            zt = f[0]
            if len(zt) != 14 or not zt.isdigit() or not zt.startswith(year_prefix):
                stats["dropped_bad_ztime"] += 1
                continue
            wsr = f[3]
            if not WSR88D_RE.match(wsr):
                stats["dropped_non_wsr88d_id"] += 1
                key = wsr.decode("ascii", "replace")
                stats["non_wsr88d_ids"][key] = stats["non_wsr88d_ids"].get(key, 0) + 1
                continue
            if wsr in EXCLUDED_ALIAS_IDS:
                stats["dropped_alias_id"] += 1
                continue
            vil = f[I_VIL]
            mr = f[I_MR]
            # VIL is validated so the kept-row set is well defined, but it is not emitted.
            if not (is_uint8_token(vil) and is_uint8_token(mr)):
                stats["dropped_bad_vil_or_max_reflect"] += 1
                continue
            buf = buffers.get(wsr)
            if buf is None:
                buf = bytearray()
                buffers[wsr] = buf
            mri = int(mr)
            prev = last_time.get(wsr)
            # Exact duplicate export rows within one volume scan are not
            # separate detections. ZTIME never decreases within a radar, so a
            # per-radar set of row bodies reset at each new ZTIME suffices.
            seen = scan_rows.get(wsr)
            if seen is None or prev != zt:
                seen = scan_rows[wsr] = set()
            if line in seen:
                stats["dropped_exact_duplicate_within_scan"] += 1
                key = wsr.decode("ascii")
                stats["exact_duplicates_by_radar"][key] = stats["exact_duplicates_by_radar"].get(key, 0) + 1
                continue
            seen.add(line)
            if prev is not None:
                if zt < prev:
                    stats["ztime_order_inversions_within_radar"] += 1
                elif zt == prev:
                    stats["same_scan_consecutive_pairs"] += 1
                    if mri < last_mr[wsr]:
                        stats["max_reflect_order_violations_within_scan"] += 1
            last_time[wsr] = zt
            last_mr[wsr] = mri
            buf.append(mri)
            stats["kept_rows"] += 1
    if not header_ok:
        raise SystemExit(f"{path}: expected column header line not found")
    return buffers, stats


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--year-file", action="append", required=True, help="YEAR=path/to/structure-YEAR.csv.gz")
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--min-detections", type=int, default=MIN_DETECTIONS)
    args = ap.parse_args()

    data_root = Path(args.data_root)
    samples_dir = data_root / "samples" / DATASET_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    # Start from an empty samples tree (also removes series of older revisions).
    if samples_dir.exists():
        shutil.rmtree(samples_dir)
    (samples_dir / SERIES_ID).mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    rows: list[dict] = []
    all_stats = {"dataset_id": DATASET_ID, "min_detections": args.min_detections, "years": []}
    for year, path in parse_year_files(args.year_file):
        if not path.is_file():
            raise SystemExit(f"missing input {path}")
        print(f"streaming year={year} file={path}", flush=True)
        buffers, stats = stream_year(year, path)
        kept_radars, small_radars = [], {}
        for wsr in sorted(buffers):
            data = bytes(buffers[wsr])
            name = wsr.decode("ascii")
            if len(data) < args.min_detections:
                small_radars[name] = len(data)
                continue
            kept_radars.append(name)
            rel = Path("samples") / DATASET_ID / SERIES_ID / f"{year}_{name}.bin"
            (data_root / rel).write_bytes(data)
            rows.append(
                {
                    "dataset_id": DATASET_ID,
                    "series_id": SERIES_ID,
                    "sample_path": rel.as_posix(),
                    "numeric_kind": "uint",
                    "bit_width": 8,
                    "endianness": "little",
                    "element_size_bytes": 1,
                    "sample_size_bytes": len(data),
                    "value_count": len(data),
                    "year": year,
                    "wsr_id": name,
                    "min": min(data),
                    "max": max(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
            )
        stats["radars_seen"] = len(buffers)
        stats["radar_years_kept"] = len(kept_radars)
        stats["radar_years_below_min_detections"] = small_radars
        stats["rows_in_kept_radar_years"] = sum(len(buffers[r.encode()]) for r in kept_radars)
        all_stats["years"].append(stats)
        print(json.dumps({k: v for k, v in stats.items() if k != "radar_years_below_min_detections"}), flush=True)
        del buffers

    with index_path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    all_stats[SERIES_ID] = {
        "sample_count": len(rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
    }
    stats_path.write_text(json.dumps(all_stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"series={SERIES_ID} samples={all_stats[SERIES_ID]['sample_count']} bytes={all_stats[SERIES_ID]['total_size_bytes']}")
    bad = {s["year"]: s["max_reflect_order_violations_within_scan"] for s in all_stats["years"] if s["max_reflect_order_violations_within_scan"]}
    if bad:
        print(f"FATAL: within-scan MAX_REFLECT order violations per year: {bad}; replace the year(s), do not re-sort", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
