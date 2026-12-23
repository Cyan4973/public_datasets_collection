#!/usr/bin/env python3
"""Build one little-endian float64 gravity sample per GPS-timed hourly CSV.

Source: HOVL_<year>.zip members HOVL_<year>/<doy>/HOVL<yyyymmddhh>.csv with
rows 'MM/DD/YYYY hh:mm:ss.sss, <gravity mGal>, <long level>, <cross level>,
<temp C>, <battery V>'.

Row policy: a physical line (CR/LF stripped) is a valid row when it splits
into exactly 6 comma fields, field 1 (stripped) is a single timestamp and
field 2 matches ' *-?digits.ddd' (exactly 3 decimals). Lines with another
field count are datalogger line splits/truncations and are dropped and
counted. The Jan 2018 logger variant (5 comma fields, 'MM-DD-YY hh:mm:ss.ffffff
   <gravity>' in field 1) is split into the same 6 fields. A 6-field line with a malformed timestamp or gravity token is also
dropped and counted; more than 0.1% of such lines in a year is fatal.

Hour policy, applied in this order (first matching rule names the reason):
1. short: fewer than 1,000 valid rows;
2. fragmented: 20 or more forward timestamp gaps > 5.0 s between consecutive
   valid rows (duty-cycled burst logging or a failing logger; timestamps are
   converted to absolute datetimes so the midnight crossing is not a gap, and
   backward steps at datalogger line splits are ignored);
3. fill: one gravity value covers >= 80% of rows (flatline).
Excluded hours are counted and listed. Kept hours are written in member-name order.
"""
from __future__ import annotations

import argparse
import collections
import datetime
import hashlib
import json
import re
import struct
import sys
import zipfile
from pathlib import Path

YEARS = (2015, 2016, 2018)
MIN_ROWS = 1000
FILL_SHARE = 0.80
GAP_SECONDS = 5.0
MAX_GAPS = 20  # an hour with >= MAX_GAPS forward gaps > GAP_SECONDS is fragmented
MAX_ABS_MGAL = 7000.0  # LaCoste & Romberg G-meter world-wide range
BAD_TOKEN_FATAL_SHARE = 0.001
# 2015-2016 loggers write MM/DD/YYYY; the 2018 logger writes MM-DD-YY with microseconds.
TS_RE = re.compile(r"^(?:\d{2}/\d{2}/\d{4}|\d{2}-\d{2}-\d{2}) \d{2}:\d{2}:\d{2}(\.\d+)?$", re.ASCII)
GRAV_RE = re.compile(r"^ *-?\d+\.\d{3}$", re.ASCII)
# Jan 2018 (doy 015-017) logger variant: 5 comma fields, timestamp and gravity
# separated by spaces only ('01-15-18 06:00:00.022916   -0.661, 32505, ...').
# Accepted only with the 2018 MM-DD-YY timestamp form.
TS_GRAV_RE = re.compile(r"^(\d{2}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d+)( +-?\d+\.\d{3})$", re.ASCII)


def ts_seconds(ts: str) -> float:
    """Absolute seconds (proleptic ordinal days * 86400 + time of day)."""
    date, clock = ts.split(" ")
    if "/" in date:
        month, day, year = (int(x) for x in date.split("/"))
    else:
        month, day, yy = (int(x) for x in date.split("-"))
        year = 2000 + yy
    hh, mm, ss = clock.split(":")
    try:
        ordinal = datetime.date(year, month, day).toordinal()
    except ValueError as exc:
        raise SystemExit(f"impossible date in timestamp {ts!r}: {exc}")
    return ordinal * 86400.0 + int(hh) * 3600 + int(mm) * 60 + float(ss)


def count_gaps(times: list[float]) -> tuple[int, int]:
    gaps = back = 0
    for a, b in zip(times, times[1:]):
        if b - a > GAP_SECONDS:
            gaps += 1
        elif b < a:
            back += 1
    return gaps, back


def parse_hour(text: str) -> tuple[list[float], list[float], collections.Counter]:
    stats: collections.Counter = collections.Counter()
    values: list[float] = []
    times: list[float] = []
    for line in text.split("\n"):
        line = line.rstrip("\r")
        if not line.strip(" \t"):
            continue
        fields = line.split(",")
        if len(fields) == 5 and (m := TS_GRAV_RE.match(fields[0].strip(" \t"))):
            fields = [m.group(1), m.group(2)] + fields[1:]
            stats["rows_space_separated_variant"] += 1
        if len(fields) != 6:
            stats[f"dropped_rows_fields_{len(fields)}"] += 1
            continue
        ts = fields[0].strip(" \t")
        if not TS_RE.match(ts):
            stats["dropped_rows_bad_timestamp"] += 1
            continue
        if not GRAV_RE.match(fields[1]):
            stats["dropped_rows_bad_gravity_token"] += 1
            continue
        value = float(fields[1]) + 0.0  # 2015 prints "-0.000" (count in ingest_stats.json): store +0.0, not IEEE -0.0
        if value == 0.0 and fields[1].strip(" ").startswith("-"):
            stats["negative_zero_tokens_stored_as_plus_zero"] += 1
        scaled = value * 1000.0
        if abs(round(scaled) - scaled) > 1e-6 or abs(value) > MAX_ABS_MGAL:
            raise SystemExit(f"value off the 0.001 lattice or out of range: {fields[1]!r}")
        values.append(value)
        times.append(ts_seconds(ts))
    return values, times, stats


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--dataset-id", required=True)
    ap.add_argument("--series-id", required=True)
    args = ap.parse_args()

    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    out_dir = data_root / "samples" / args.dataset_id / args.series_id
    index_dir = data_root / "index" / args.dataset_id
    filtered_dir = data_root / "filtered" / args.dataset_id
    for d in (out_dir, index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()

    status = {}
    for line in (downloads / "download_status.tsv").read_text(encoding="utf-8").splitlines()[1:]:
        name, size, digest = line.split("\t")
        status[name] = (int(size), digest)

    index_rows = []
    excluded = []
    totals: collections.Counter = collections.Counter()
    per_year = {}
    for year in YEARS:
        zpath = downloads / f"HOVL_{year}.zip"
        size, digest = status[zpath.name]
        if zpath.stat().st_size != size:
            raise SystemExit(f"{zpath.name}: size differs from download_status.tsv")
        h = hashlib.sha256()
        with zpath.open("rb") as fh:
            while block := fh.read(8 << 20):
                h.update(block)
        if h.hexdigest() != digest:
            raise SystemExit(f"{zpath.name}: sha256 differs from download_status.tsv")
        member_re = re.compile(rf"^HOVL_{year}/(\d{{3}})/(HOVL{year}\d{{6}})\.csv$")
        ystats: collections.Counter = collections.Counter()
        with zipfile.ZipFile(zpath) as z:
            members = sorted(
                (m.group(2), info.filename)
                for info in z.infolist()
                if not info.is_dir() and (m := member_re.match(info.filename))
            )
            names = [stem for stem, _ in members]
            if len(names) != len(set(names)):
                raise SystemExit(f"{zpath.name}: duplicate hourly file stems")
            for stem, member in members:
                ystats["hours_total"] += 1
                raw = z.read(member)
                ystats["lines_with_non_ascii_bytes"] += sum(1 for l in raw.split(b"\n") if max(l, default=0) > 127)
                text = raw.decode("latin-1")  # 1:1 bytes; glitch lines then fail the ASCII regexes
                values, times, rstats = parse_hour(text)
                ystats.update(rstats)
                ystats["valid_rows"] += len(values)
                if len(values) < MIN_ROWS:
                    ystats["hours_excluded_short"] += 1
                    excluded.append({"source_member": member, "reason": "fewer_than_1000_valid_rows", "valid_rows": len(values)})
                    continue
                gaps, back = count_gaps(times)
                modal_value, modal_count = collections.Counter(values).most_common(1)[0]
                share = modal_count / len(values)
                if gaps >= MAX_GAPS:
                    ystats["hours_excluded_fragmented"] += 1
                    ystats["hours_excluded_fragmented_also_modal_ge_0.80"] += share >= FILL_SHARE
                    excluded.append({"source_member": member, "reason": "fragmented_logging_ge_20_gaps_gt_5s", "valid_rows": len(values), "gap_count": gaps, "modal_value": modal_value, "modal_share": round(share, 6)})
                    continue
                if share >= FILL_SHARE:
                    ystats["hours_excluded_fill"] += 1
                    excluded.append({"source_member": member, "reason": "modal_value_share_ge_0.80", "valid_rows": len(values), "modal_value": modal_value, "modal_share": round(share, 6)})
                    continue
                payload = struct.pack(f"<{len(values)}d", *values)
                sample_path = out_dir / f"{stem}.bin"
                sample_path.write_bytes(payload)
                stored = struct.unpack(f"<{len(values)}d", payload)
                ystats["hours_kept"] += 1
                ystats["kept_negative_zero_tokens_stored_as_plus_zero"] += rstats["negative_zero_tokens_stored_as_plus_zero"]
                ystats["kept_hours_backward_steps"] += back
                ystats["kept_hours_with_backward_steps"] += bool(back)
                ystats["kept_hours_forward_gaps_gt_5s"] += gaps
                ystats["kept_values"] += len(values)
                index_rows.append({
                    "dataset_id": args.dataset_id,
                    "series_id": args.series_id,
                    "sample_path": str(sample_path.relative_to(data_root)),
                    "numeric_kind": "float",
                    "bit_width": 64,
                    "float_format": "ieee754",
                    "endianness": "little",
                    "element_size_bytes": 8,
                    "sample_size_bytes": len(payload),
                    "value_count": len(values),
                    "station": "HOVL",
                    "instrument": "LaCoste & Romberg G-721 with Aliod-100 feedback",
                    "year": year,
                    "hour_stem": stem,
                    "source_resource": zpath.name,
                    "source_member": member,
                    "min": min(stored),
                    "max": max(stored),
                    "distinct_values": len(set(stored)),
                    "modal_share": round(share, 6),
                    "gap_count_gt_5s": gaps,
                    "backward_steps": back,
                    "sample_sha256": hashlib.sha256(payload).hexdigest(),
                })
        bad_tokens = ystats["dropped_rows_bad_timestamp"] + ystats["dropped_rows_bad_gravity_token"]
        if ystats["valid_rows"] and bad_tokens > BAD_TOKEN_FATAL_SHARE * ystats["valid_rows"]:
            raise SystemExit(f"HOVL_{year}: {bad_tokens} six-field rows with malformed tokens; format changed?")
        per_year[str(year)] = dict(sorted(ystats.items()))
        totals.update(ystats)
        print(f"year={year} " + " ".join(f"{k}={v}" for k, v in sorted(ystats.items())), flush=True)

    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as out:
        for row in index_rows:
            out.write(json.dumps(row, sort_keys=True) + "\n")
    with (filtered_dir / "excluded_hours.jsonl").open("w", encoding="utf-8") as out:
        for row in excluded:
            out.write(json.dumps(row, sort_keys=True) + "\n")
    sizes = sorted(r["value_count"] for r in index_rows)
    summary = {
        "dataset_id": args.dataset_id,
        "series_id": args.series_id,
        "sample_count": len(index_rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "total_values": sum(sizes),
        "median_values": sizes[len(sizes) // 2] if sizes else 0,
        "global_min": min(r["min"] for r in index_rows),
        "global_max": max(r["max"] for r in index_rows),
        "per_year": per_year,
        "totals": dict(sorted(totals.items())),
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k not in ("per_year", "totals")}, sort_keys=True))


if __name__ == "__main__":
    main()
