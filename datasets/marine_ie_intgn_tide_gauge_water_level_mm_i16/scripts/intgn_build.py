#!/usr/bin/env python3
"""Irish National Tide Gauge Network: validate ERDDAP CSV station-years and build int16 mm samples.

Pure standard library. No network I/O: download.sh fetches with curl and calls
`validate` on each response; build.sh calls `build` on the local files.

Policy (shared with intgn_verify.py, which re-implements it independently):
  * CSV must be the ERDDAP tabledap response for `time,Water_Level_LAT`:
    header lines exactly `time,Water_Level_LAT` and `UTC,metres`.
  * time: ISO-8601 `YYYY-MM-DDTHH:MM:SSZ`, inside the requested calendar year,
    strictly increasing (no duplicates). Rows off the 300 s grid are dropped as
    off-cadence records; at most 0.1 % of a station-year's rows may be off-grid
    (more means a different sampling regime, e.g. the legacy 6-minute cadence).
  * Water_Level_LAT: `NaN`/empty (ERDDAP rendering of _FillValue -9999) and a
    literal -9999 sentinel are dropped. Other values must be decimal metres with
    at most 3 fractional digits; mm = value*1000 must be an exact integer
    (Decimal check plus float residual < 1e-6).
  * Physical plausibility window [-1000, 7000] mm above LAT: values outside are
    logger dropouts (e.g. -30.253 m at Dublin Port, -1.540 m stuck at Howth)
    and are dropped.
  * Stuck sensor: maximal runs of >= 36 identical consecutive in-window values
    (3 h at 5 min; natural runs at drying piers stay <= 20) are dropped.
  * Off-grid + out-of-window + stuck drops together must stay <= 5 % of the
    non-missing rows, otherwise the station-year is rejected.
  * Gaps are dropped, not gap-marked: a sample holds the kept values in time
    order. A station-year must keep >= 80 % of its 5-minute slots.
"""
from __future__ import annotations

import argparse
import calendar
import datetime as dt
import hashlib
import json
import struct
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

DATASET_ID = "marine_ie_intgn_tide_gauge_water_level_mm_i16"
SERIES_ID = "water_level_lat_mm_i16"
HEADER = ["time,Water_Level_LAT", "UTC,metres"]
EXCLUDED_STATIONS = {"Galway Port 2", "Howth Water Level 2", "Union Hall Harbor 2", "Kinvara - Unreferenced"}
CADENCE_S = 300
MIN_MM, MAX_MM = -1000, 7000
MIN_COMPLETENESS = 0.80
MAX_DROPOUT_FRACTION = 0.05
MAX_OFFGRID_FRACTION = 0.001
STUCK_RUN = 36
PIN_TOLERANCE = 0.98


class BadPayload(Exception):
    pass


def year_bounds(year: int) -> tuple[int, int, int]:
    start = calendar.timegm((year, 1, 1, 0, 0, 0))
    end = calendar.timegm((year + 1, 1, 1, 0, 0, 0))
    return start, end, (end - start) // CADENCE_S


def parse_time(text: str) -> int:
    if len(text) != 20 or text[10] != "T" or text[19] != "Z":
        raise BadPayload(f"bad timestamp {text!r}")
    return calendar.timegm(dt.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").timetuple())


def parse_mm(text: str) -> int | None:
    """Return integer millimetres, or None for a missing value."""
    if text in ("", "NaN", "nan"):
        return None
    try:
        value = Decimal(text)
    except InvalidOperation as exc:
        raise BadPayload(f"unparseable value {text!r}") from exc
    if not value.is_finite():
        return None
    if value == Decimal(-9999):
        return None
    mm_dec = value * 1000
    if mm_dec != mm_dec.to_integral_value():
        raise BadPayload(f"value {text!r} is not on the 1 mm lattice")
    mm = int(mm_dec)
    as_float = float(text) * 1000.0
    if abs(as_float - round(as_float)) >= 1e-6 or round(as_float) != mm:
        raise BadPayload(f"value {text!r} fails float exactness check")
    return mm


def decode(path: Path, year: int) -> dict:
    raw = path.read_bytes()
    if raw[:1] == b"<" or b"<html" in raw[:2048].lower() or b"Error {" in raw[:2048]:
        raise BadPayload("HTML or ERDDAP error body")
    text = raw.decode("ascii")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if lines[:2] != HEADER:
        raise BadPayload(f"unexpected header {lines[:2]!r}")
    start, end, slots = year_bounds(year)
    prev = None
    values: list[int] = []
    times: list[int] = []
    nan_dropped = range_dropped = offgrid_dropped = 0
    for line_number, line in enumerate(lines[2:], 3):
        parts = line.split(",")
        if len(parts) != 2:
            raise BadPayload(f"line {line_number}: expected 2 fields, got {len(parts)}")
        t = parse_time(parts[0])
        if not (start <= t < end):
            raise BadPayload(f"line {line_number}: time {parts[0]} outside {year}")
        if prev is not None and t <= prev:
            raise BadPayload(f"line {line_number}: time not strictly increasing")
        prev = t
        mm = parse_mm(parts[1])
        if mm is None:
            nan_dropped += 1
            continue
        if (t - start) % CADENCE_S:
            offgrid_dropped += 1
            continue
        if not (MIN_MM <= mm <= MAX_MM):
            range_dropped += 1
            continue
        values.append(mm)
        times.append(t)
    # Stuck-sensor runs: maximal runs of identical consecutive kept values.
    keep = [True] * len(values)
    i = 0
    while i < len(values):
        j = i
        while j + 1 < len(values) and values[j + 1] == values[i]:
            j += 1
        if j - i + 1 >= STUCK_RUN:
            for k in range(i, j + 1):
                keep[k] = False
        i = j + 1
    stuck_dropped = keep.count(False)
    if stuck_dropped:
        values = [v for v, k in zip(values, keep) if k]
        times = [t for t, k in zip(times, keep) if k]
    rows = len(lines) - 2
    return {
        "rows": rows,
        "non_missing": rows - nan_dropped,
        "values": values,
        "times": times,
        "nan_dropped": nan_dropped,
        "range_dropped": range_dropped,
        "offgrid_dropped": offgrid_dropped,
        "stuck_dropped": stuck_dropped,
        "slots": slots,
        "start": start,
    }


def check_quality(info: dict, pinned: int) -> None:
    kept = len(info["values"])
    if info["non_missing"] < PIN_TOLERANCE * pinned:
        raise BadPayload(f"non-missing count {info['non_missing']} < {PIN_TOLERANCE} x pinned {pinned}")
    if kept < MIN_COMPLETENESS * info["slots"]:
        raise BadPayload(f"kept {kept} < {MIN_COMPLETENESS} x {info['slots']} slots")
    if info["offgrid_dropped"] > MAX_OFFGRID_FRACTION * max(1, info["non_missing"]):
        raise BadPayload(f"{info['offgrid_dropped']} off-grid rows exceed {MAX_OFFGRID_FRACTION:.1%}")
    dropped = info["offgrid_dropped"] + info["range_dropped"] + info["stuck_dropped"]
    if dropped > MAX_DROPOUT_FRACTION * max(1, info["non_missing"]):
        raise BadPayload(f"{dropped} dropped values (off-grid {info['offgrid_dropped']}, out-of-window "
                         f"{info['range_dropped']}, stuck {info['stuck_dropped']}) exceed {MAX_DROPOUT_FRACTION:.0%}")
    if len(set(info["values"])) < 100:
        raise BadPayload("degenerate series (< 100 distinct values)")


def read_plan(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if lines[0].split("\t") != ["year", "station_id", "slug", "pinned_value_count"]:
        raise SystemExit("bad plan header")
    plan = []
    for line in lines[1:]:
        year, station, slug, pinned = line.split("\t")
        if station in EXCLUDED_STATIONS:
            raise SystemExit(f"plan contains excluded station {station}")
        plan.append({"year": int(year), "station_id": station, "slug": slug, "pinned": int(pinned)})
    return plan


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cmd_validate(args: argparse.Namespace) -> int:
    try:
        info = decode(Path(args.csv), args.year)
        check_quality(info, args.pinned)
    except (BadPayload, UnicodeDecodeError, ValueError) as exc:
        print(f"INVALID {args.csv}: {exc}", file=sys.stderr)
        return 1
    print(f"rows={info['rows']} non_missing={info['non_missing']} kept={len(info['values'])} "
          f"offgrid_dropped={info['offgrid_dropped']} range_dropped={info['range_dropped']} "
          f"stuck_dropped={info['stuck_dropped']} slots={info['slots']}")
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    data_root = Path(args.data_root)
    downloads = data_root / "downloads" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "build_stats.json"
    plan = read_plan(Path(args.plan))
    out_dir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    rows_out = []
    totals = {"samples": 0, "values": 0, "bytes": 0, "nan_dropped": 0, "range_dropped": 0,
              "offgrid_dropped": 0, "stuck_dropped": 0}
    for entry in plan:
        src = downloads / str(entry["year"]) / f"{entry['slug']}.csv"
        if not src.is_file():
            raise SystemExit(f"missing download {src}")
        try:
            info = decode(src, entry["year"])
            check_quality(info, entry["pinned"])
        except (BadPayload, UnicodeDecodeError, ValueError) as exc:
            raise SystemExit(f"{src}: {exc}")
        values = info["values"]
        payload = struct.pack(f"<{len(values)}h", *values)
        name = f"{entry['year']}_{entry['slug']}.bin"
        dst = out_dir / name
        dst.write_bytes(payload)
        stored = struct.unpack(f"<{len(values)}h", payload)
        times = info["times"]
        gaps = sum(1 for a, b in zip(times, times[1:]) if b - a != CADENCE_S)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(dst.relative_to(data_root)),
            "numeric_kind": "int",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "station_id": entry["station_id"],
            "year": entry["year"],
            "unit": "mm above Lowest Astronomical Tide",
            "time_first_utc": dt.datetime.fromtimestamp(times[0], dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "time_last_utc": dt.datetime.fromtimestamp(times[-1], dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "slots_in_year": info["slots"],
            "completeness": round(len(values) / info["slots"], 6),
            "gap_count": gaps,
            "nan_dropped": info["nan_dropped"],
            "range_dropped": info["range_dropped"],
            "offgrid_dropped": info["offgrid_dropped"],
            "stuck_dropped": info["stuck_dropped"],
            "min": min(stored),
            "max": max(stored),
            "distinct_values": len(set(stored)),
            "source_path": str(src.relative_to(data_root)),
            "source_sha256": sha256_file(src),
            "sample_sha256": hashlib.sha256(payload).hexdigest(),
        }
        rows_out.append(row)
        totals["samples"] += 1
        totals["values"] += len(values)
        totals["bytes"] += len(payload)
        totals["nan_dropped"] += info["nan_dropped"]
        totals["range_dropped"] += info["range_dropped"]
        totals["offgrid_dropped"] += info["offgrid_dropped"]
        totals["stuck_dropped"] += info["stuck_dropped"]
        print(f"{name}: kept={len(values)} completeness={row['completeness']:.4f} gaps={gaps} "
              f"offgrid={info['offgrid_dropped']} range_dropped={info['range_dropped']} stuck={info['stuck_dropped']} min={row['min']} max={row['max']}")
    with index_path.open("w", encoding="utf-8") as fh:
        for row in rows_out:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in rows_out)
    totals["median_values"] = counts[len(counts) // 2]
    totals["stations"] = len({r["station_id"] for r in rows_out})
    totals["years"] = sorted({r["year"] for r in rows_out})
    totals["global_min"] = min(r["min"] for r in rows_out)
    totals["global_max"] = max(r["max"] for r in rows_out)
    stats_path.write_text(json.dumps(totals, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(totals))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("csv")
    v.add_argument("year", type=int)
    v.add_argument("pinned", type=int)
    b = sub.add_parser("build")
    b.add_argument("--data-root", required=True)
    b.add_argument("--plan", required=True)
    args = parser.parse_args()
    return cmd_validate(args) if args.cmd == "validate" else cmd_build(args)


if __name__ == "__main__":
    sys.exit(main())
