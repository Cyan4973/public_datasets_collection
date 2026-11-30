#!/usr/bin/env python3
"""Build per-sub-link int8 [Pmin, Pmax] timelines from the 2014 NOKIA daily CSVs.

Pure standard library. Reads only the validated .csv.gz members written by
download.sh. See ../README.md and ../manifest.toml for the policy.
"""
from __future__ import annotations

import argparse
import collections
import csv
import datetime
import gzip
import hashlib
import io
import json
import re
import shutil
import sys
from array import array
from pathlib import Path

DATASET_ID = "tudelft_4tu_nl_cml_nokia_received_power_i8"
SERIES_ID = "cml_nokia_rsl_minmax_i8"
HEADER = [
    "LINK_ID", "SITE_ID", "SITE_LAT_SECS", "SITE_LON_SECS", "FAR_END_SITE_ID", "FAR_END_LAT_SECS",
    "FAR_END_LON_SECS", "FREQ", "YYYYMMDDHHMMSS", "NAME", "PERIOD_DURATION", "ERR_SEC", "ERR_SEC_SEVERE",
    "RF_INPUT_LEVEL_MIN", "RF_INPUT_LEVEL_MAX",
]
KEY_COLUMNS = (0, 1, 2, 3, 4, 5, 6, 7, 9)  # every static descriptor column, including NAME
MIN_RECORDS = 1000
AMBIGUOUS_DUP_FRACTION = 0.01
MAX_OUT_OF_RANGE_FRACTION = 0.001
INT_RE = re.compile(r"-?[0-9]+\Z")
TS_RE = re.compile(r"[0-9]{12}00\Z")
EPOCH = datetime.datetime(2014, 1, 1)
NAME_RE = re.compile(r"NOKIA_FH_(\d{1,2})-(\d{1,2})-2014\.csv\.gz\Z")


def member_order(members_tsv: Path) -> list[tuple[datetime.date, str]]:
    out = []
    with members_tsv.open(encoding="utf-8") as fh:
        fh.readline()
        for line in fh:
            if not line.strip():
                continue
            name = line.split("\t", 1)[0]
            base = name.rsplit("/", 1)[1]
            m = NAME_RE.fullmatch(base)
            if not m:
                raise SystemExit(f"unexpected member name {name}")
            out.append((datetime.date(2014, int(m.group(1)), int(m.group(2))), base))
    out.sort()
    if len({d for d, _ in out}) != len(out):
        raise SystemExit("duplicate member dates")
    return out


def sanitize(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("_") or "x"


def key_digest(key: tuple[str, ...]) -> str:
    return hashlib.sha1("\x1f".join(key).encode("utf-8")).hexdigest()[:10]


def fmt_minutes(minutes: int) -> str:
    return (EPOCH + datetime.timedelta(minutes=minutes)).strftime("%Y%m%d%H%M")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    recipe = Path(args.recipe_dir)
    root = Path(args.data_root)
    members_dir = root / "downloads" / DATASET_ID / "RawCMLdata_2014_NOKIA"
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_dir = root / "index" / DATASET_ID
    filtered_dir = root / "filtered" / DATASET_ID

    order = member_order(recipe / "members_2014.tsv")
    drops = collections.Counter()
    rows_read = 0
    rows_kept = 0
    ts_cache: dict[str, int] = {}
    keys: dict[tuple[str, ...], int] = {}
    ts_arr: list[array] = []
    val_arr: list[array] = []
    meta_es = collections.Counter()
    empty_members = []

    for day, base in order:
        path = members_dir / base
        if not path.is_file():
            raise SystemExit(f"missing member {path}; run download.sh")
        n_member = 0
        with gzip.open(path, "rt", encoding="utf-8", newline="") as fh:
            reader = csv.reader(fh)
            header = next(reader, None)
            if header is None:
                empty_members.append(base)
                continue
            if header != HEADER:
                raise SystemExit(f"{base}: header {header}")
            for row in reader:
                rows_read += 1
                n_member += 1
                if len(row) != 15:
                    drops["malformed_field_count"] += 1
                    continue
                if row[10] != "15":
                    drops["period_duration_not_15"] += 1
                    continue
                ts = row[8]
                minutes = ts_cache.get(ts)
                if minutes is None:
                    if not TS_RE.match(ts):
                        drops["timestamp_not_whole_minute_yyyymmddhhmm00"] += 1
                        continue
                    try:
                        dt = datetime.datetime.strptime(ts[:12], "%Y%m%d%H%M")
                    except ValueError:
                        drops["timestamp_unparseable"] += 1
                        continue
                    minutes = int((dt - EPOCH).total_seconds() // 60)
                    ts_cache[ts] = minutes
                smin, smax = row[13], row[14]
                if smin == "" or smax == "":
                    drops["missing_level"] += 1
                    continue
                if not (INT_RE.match(smin) and INT_RE.match(smax)):
                    drops["non_integer_level"] += 1
                    continue
                pmin, pmax = int(smin), int(smax)
                if not (-128 <= pmin <= 127 and -128 <= pmax <= 127):
                    drops["level_outside_int8"] += 1
                    continue
                key = tuple(row[i] for i in KEY_COLUMNS)
                k = keys.get(key)
                if k is None:
                    k = len(keys)
                    keys[key] = k
                    ts_arr.append(array("i"))
                    val_arr.append(array("b"))
                ts_arr[k].append(minutes)
                val_arr[k].append(pmin)
                val_arr[k].append(pmax)
                meta_es["es_nonzero" if row[11] not in ("0", "") else "es_zero"] += 1
                rows_kept += 1
        if n_member == 0:
            empty_members.append(base)

    if rows_read == 0:
        raise SystemExit("no rows read")
    if drops["level_outside_int8"] > MAX_OUT_OF_RANGE_FRACTION * rows_read:
        raise SystemExit(f"too many out-of-int8 levels: {drops['level_outside_int8']}")

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)

    excluded = collections.Counter()
    excluded_records = collections.Counter()
    dup_rows_dropped_total = 0
    pmin_gt_pmax_total = 0
    hist = collections.Counter()
    index_rows = []
    names_seen = set()
    for key in sorted(keys):
        k = keys[key]
        ts = ts_arr[k]
        vals = val_arr[k]
        n = len(ts)
        idx = sorted(range(n), key=ts.__getitem__)  # stable: earliest file/row wins on ties
        out = array("b")
        times = []
        dups = 0
        last = None
        for i in idx:
            t = ts[i]
            if t == last:
                dups += 1
                continue
            last = t
            times.append(t)
            out.append(vals[2 * i])
            out.append(vals[2 * i + 1])
        rec = len(times)
        if dups > AMBIGUOUS_DUP_FRACTION * n:
            excluded["ambiguous_duplicate_timestamps"] += 1
            excluded_records["ambiguous_duplicate_timestamps"] += n
            continue
        if rec < MIN_RECORDS:
            excluded["fewer_than_1000_records"] += 1
            excluded_records["fewer_than_1000_records"] += rec
            continue
        lo, hi = min(out), max(out)
        if lo == hi:
            excluded["constant_series"] += 1
            excluded_records["constant_series"] += rec
            continue
        dup_rows_dropped_total += dups
        gt = sum(1 for j in range(0, len(out), 2) if out[j] > out[j + 1])
        pmin_gt_pmax_total += gt
        gaps = sum(1 for a, b in zip(times, times[1:]) if b - a != 15)
        span_steps = (times[-1] - times[0]) // 15 + 1
        payload = out.tobytes()  # int8: byte order irrelevant
        hist.update(out)
        fname = f"{sanitize(key[0])}__{sanitize(key[1])}__{key_digest(key)}.bin"
        if fname in names_seen:
            raise SystemExit(f"sample name collision {fname}")
        names_seen.add(fname)
        (out_dir / fname).write_bytes(payload)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{fname}",
            "numeric_kind": "int",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(payload),
            "value_count": len(out),
            "record_count": rec,
            "layout": "interleaved [Pmin, Pmax] per 15-minute record, DateTime ascending",
            "link_id": key[0], "site_id": key[1], "site_lat_msec": key[2], "site_lon_msec": key[3],
            "far_end_site_id": key[4], "far_end_lat_msec": key[5], "far_end_lon_msec": key[6],
            "freq_khz": key[7], "name": key[8],
            "first_local_time": fmt_minutes(times[0]), "last_local_time": fmt_minutes(times[-1]),
            "span_steps": span_steps, "missing_steps_in_span": span_steps - rec, "gap_count": gaps,
            "duplicate_rows_dropped": dups, "pmin_gt_pmax_records": gt,
            "min": lo, "max": hi,
            "sha256": hashlib.sha256(payload).hexdigest(),
        })

    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    all_minutes = sorted(ts_cache.values())
    vc = sorted(r["value_count"] for r in index_rows)
    stats = {
        "dataset_id": DATASET_ID,
        "members": len(order),
        "empty_members": empty_members,
        "rows_read": rows_read,
        "rows_kept_before_grouping": rows_kept,
        "row_drops": dict(sorted(drops.items())),
        "sub_link_keys": len(keys),
        "excluded_keys": dict(excluded),
        "excluded_key_records": dict(excluded_records),
        "duplicate_rows_dropped_in_retained": dup_rows_dropped_total,
        "pmin_gt_pmax_records_in_retained": pmin_gt_pmax_total,
        "errored_seconds_rows": dict(meta_es),
        "samples": len(index_rows),
        "total_values": sum(vc),
        "total_bytes": sum(vc),
        "median_values": vc[len(vc) // 2] if vc else 0,
        "min_values": vc[0] if vc else 0,
        "max_values": vc[-1] if vc else 0,
        "window_local_first": fmt_minutes(all_minutes[0]),
        "window_local_last": fmt_minutes(all_minutes[-1]),
        "distinct_timestamps": len(all_minutes),
        "value_min": min(hist) if hist else None,
        "value_max": max(hist) if hist else None,
        "value_top": hist.most_common(12),
        "value_minus1_count": hist.get(-1, 0),
        "values_le_minus95": sum(c for v, c in hist.items() if v <= -95),
    }
    (filtered_dir / "build_stats.json").write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(stats, indent=1))
    if not index_rows:
        raise SystemExit("no samples")


if __name__ == "__main__":
    main()
