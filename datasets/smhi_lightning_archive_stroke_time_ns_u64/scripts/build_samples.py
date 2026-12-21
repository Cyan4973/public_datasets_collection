#!/usr/bin/env python3
"""Build one raw little-endian uint64 stroke-time sample per selected UTC day.

value = calendar.timegm((year, month, day, hours, minutes, seconds)) * 10**9
        + nanoseconds            (exact Python ints, no floats)

Rows are kept in published file order (not sorted, not deduplicated).
Selection over every calendar day in [START_DATE, END_DATE]:
  - days with fewer than MIN_STROKES rows (incl. header-only days) are skipped
    and listed in build_stats.json;
  - days with any nanoseconds value off the 256-ns lattice would be excluded
    whole and listed (era rule; expected never to trigger in the pinned era).
Local files only.
"""
import argparse
import calendar
import datetime as dt
import hashlib
import json
import os
import sys
from array import array
from pathlib import Path

DATASET_ID = "smhi_lightning_archive_stroke_time_ns_u64"
SERIES_ID = "stroke_time_ns_u64"
START_DATE = dt.date(2021, 3, 1)
END_DATE = dt.date(2026, 11, 30)
MIN_STROKES = 1000
LATTICE = 256
HEADER = (
    "version;year;month;day;hours;minutes;seconds;nanoseconds;lat;lon;peakCurrent;"
    "multiplicity;numberOfSensors;degreesOfFreedom;ellipseAngle;semiMajorAxis;"
    "semiMinorAxis;chiSquareValue;riseTime;peakToZeroTime;maxRateOfRise;"
    "cloudIndicator;angleIndicator;signalIndicator;timingIndicator"
)


def die(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def parse_day(date: dt.date, path: Path) -> list[int]:
    text = path.read_text(encoding="ascii")
    if not text.endswith("\n") or "\r" in text:
        die(f"{path}: malformed line endings")
    lines = text[:-1].split("\n")
    if lines[0] != HEADER:
        die(f"{path}: header mismatch")
    values = []
    for lineno, line in enumerate(lines[1:], start=2):
        f = line.split(";")
        if len(f) != 25 or f[0] != "0":
            die(f"{path}:{lineno}: bad row")
        if not all(x.isdigit() for x in f[1:8]):
            die(f"{path}:{lineno}: non-integer time field")
        y, mo, d, h, mi, s, ns = (int(x) for x in f[1:8])
        if (y, mo, d) != (date.year, date.month, date.day):
            die(f"{path}:{lineno}: row date differs from file date")
        if not (h < 24 and mi < 60 and s < 60 and ns < 1_000_000_000):
            die(f"{path}:{lineno}: time field out of range (leap second or corrupt)")
        values.append(calendar.timegm((y, mo, d, h, mi, s, 0, 0, 0)) * 1_000_000_000 + ns)
    return values


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--download-dir", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_root)
    download_dir = Path(args.download_dir)
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    for d in (sample_dir, index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in sample_dir.glob("*.bin"):
        old.unlink()

    index_rows = []
    skipped = []
    excluded = []
    total_rows = 0
    date = START_DATE
    while date <= END_DATE:
        path = download_dir / f"{date.year:04d}" / f"{date.isoformat()}.csv"
        if not path.is_file():
            die(f"missing local day file {path} (run download.sh)")
        values = parse_day(date, path)
        total_rows += len(values)
        if len(values) < MIN_STROKES:
            skipped.append({"date": date.isoformat(), "strokes": len(values)})
        else:
            off = sum(1 for v in values if v % LATTICE)
            if off:
                excluded.append({"date": date.isoformat(), "strokes": len(values), "off_lattice": off})
            else:
                arr = array("Q", values)
                if sys.byteorder != "little":
                    arr.byteswap()
                data = arr.tobytes()
                name = f"{date.isoformat()}.bin"
                out = sample_dir / name
                tmp = out.with_suffix(".bin.tmp")
                tmp.write_bytes(data)
                os.replace(tmp, out)
                index_rows.append({
                    "dataset_id": DATASET_ID,
                    "series_id": SERIES_ID,
                    "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
                    "numeric_kind": "uint",
                    "bit_width": 64,
                    "endianness": "little",
                    "element_size_bytes": 8,
                    "sample_size_bytes": len(data),
                    "value_count": len(values),
                    "utc_date": date.isoformat(),
                    "source_file": f"downloads/{DATASET_ID}/{date.year:04d}/{date.isoformat()}.csv",
                    "min": min(values),
                    "max": max(values),
                    "distinct_values": len(set(values)),
                    "order_inversions": sum(1 for a, b in zip(values, values[1:]) if b < a),
                    "sha256": hashlib.sha256(data).hexdigest(),
                })
        date += dt.timedelta(days=1)

    if not index_rows:
        die("no samples produced")
    with open(index_dir / "samples.jsonl.tmp", "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(index_dir / "samples.jsonl.tmp", index_dir / "samples.jsonl")
    counts = sorted(r["value_count"] for r in index_rows)
    stats = {
        "dataset_id": DATASET_ID,
        "start_date": START_DATE.isoformat(),
        "end_date": END_DATE.isoformat(),
        "min_strokes": MIN_STROKES,
        "days_scanned": (END_DATE - START_DATE).days + 1,
        "strokes_scanned": total_rows,
        "sample_count": len(index_rows),
        "value_count": sum(counts),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "median_value_count": counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2,
        "skipped_below_min_strokes": skipped,
        "skipped_header_only_count": sum(1 for s in skipped if s["strokes"] == 0),
        "excluded_off_lattice": excluded,
    }
    (filtered_dir / "build_stats.json").write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(
        f"samples={stats['sample_count']} values={stats['value_count']} bytes={stats['total_size_bytes']} "
        f"median={stats['median_value_count']} skipped={len(skipped)} (header_only={stats['skipped_header_only_count']}) "
        f"excluded_off_lattice={len(excluded)} strokes_scanned={total_rows}"
    )


if __name__ == "__main__":
    main()
