"""Build float64 string-current samples from the pinned PVDAQ 9069 CSVs.

Usage: python3 -I build.py <DATA_ROOT> <RECIPE_DIR>

One sample per combiner box: the complete 'DC CURRENT STRING 01 (A)' column of
that combiner's CSV, rows kept in file order, each value float(text) packed as
little-endian IEEE-754 binary64. Local files only.

Missing-value policy: a row whose value cell is empty, non-numeric, NaN or
infinite is dropped (counted, never filled); time gaps are not resampled.
Quality rejection (whole sample, recorded in build_stats.json):
  - fewer than 1000 kept values
  - timestamps not strictly increasing
  - one value accounts for >= 80% of the kept values
  - non-zero share < 20% (dead string)
  - fewer than 100 distinct values
  - share of values inside non-zero constant runs of >= 96 rows (24 h of
    15-min samples, i.e. sample-and-hold stale data) > 10%
  - dead_day_share > 0.30, where dead_day_share is the share of values lying
    in calendar days (measured_on date) with >= 48 rows that are all exactly
    0.0 (partially dead / disconnected channel record)
"""

import collections
import hashlib
import json
import math
import os
import re
import struct
import sys

DATASET_ID = "oedi_pvdaq_simon_solar_string_dc_current_f64"
SERIES_ID = "string_01_dc_current_f64"
TS_RE = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$")
STALE_RUN = 96
DEAD_DAY_MIN_ROWS = 48
LIMITS = {"min_values": 1000, "max_top_share": 0.80, "min_nonzero_share": 0.20,
          "min_distinct": 100, "max_stale_share": 0.10, "max_dead_day_share": 0.30}


def dead_day_values(values, stamps):
    """Number of values lying in all-zero calendar days with >= 48 rows."""
    day_rows = collections.Counter()
    day_nonzero = collections.Counter()
    for v, ts in zip(values, stamps):
        day = ts[:10]
        day_rows[day] += 1
        if v != 0.0:
            day_nonzero[day] += 1
    return sum(c for d, c in day_rows.items() if c >= DEAD_DAY_MIN_ROWS and day_nonzero[d] == 0)


def parse_csv(path, cid, metrics):
    with open(path, "rb") as fh:
        text = fh.read().decode("ascii")
    lines = text.splitlines()
    cols = lines[0].split(",")
    prefix = "combiner_dc_input_%s.01_dc_current_string_01_(a)" % cid
    if len(cols) != 2 or cols[0] != "measured_on" or not cols[1].startswith(prefix):
        raise SystemExit("unexpected header in %s: %r" % (path, lines[0]))
    info = metrics.get(cols[1])
    if info is None or info["units"] != "A":
        raise SystemExit("header metric not in metadata or not amperes: %s" % cols[1])
    values, stamps = [], []
    dropped = collections.Counter()
    rows = 0
    for ln in lines[1:]:
        if not ln:
            continue
        rows += 1
        parts = ln.split(",")
        if len(parts) != 2 or not TS_RE.match(parts[0]):
            raise SystemExit("malformed row in %s: %r" % (path, ln))
        cell = parts[1].strip()
        if cell == "":
            dropped["empty"] += 1
            continue
        try:
            v = float(cell)
        except ValueError:
            dropped["non_numeric"] += 1
            continue
        if math.isnan(v) or math.isinf(v):
            dropped["nan_or_inf"] += 1
            continue
        values.append(v)
        stamps.append(parts[0])
    return cols[1], info["metric_id"], rows, values, stamps, dropped


def quality(values, stamps):
    n = len(values)
    reasons = []
    stats = {"value_count": n}
    if n < LIMITS["min_values"]:
        return ["too_few_values"], stats
    if any(b <= a for a, b in zip(stamps, stamps[1:])):
        reasons.append("timestamps_not_strictly_increasing")
    counts = collections.Counter(values)
    top_value, top_count = counts.most_common(1)[0]
    zeros = counts.get(0.0, 0)
    stale = 0
    run_v, run_len = None, 0
    for v in values + [None]:
        if v is not None and v == run_v:
            run_len += 1
            continue
        if run_v is not None and run_v != 0.0 and run_len >= STALE_RUN:
            stale += run_len
        run_v, run_len = v, 1
    dead = dead_day_values(values, stamps)
    stats.update({
        "distinct_values": len(counts),
        "top_value": top_value,
        "top_value_share": top_count / n,
        "zero_share": zeros / n,
        "stale_hold_share": stale / n,
        "dead_day_share": dead / n,
        "dead_day_values": dead,
    })
    if top_count / n >= LIMITS["max_top_share"]:
        reasons.append("dominant_single_value")
    if (n - zeros) / n < LIMITS["min_nonzero_share"]:
        reasons.append("dead_string_mostly_zero")
    if len(counts) < LIMITS["min_distinct"]:
        reasons.append("too_few_distinct_values")
    if stale / n > LIMITS["max_stale_share"]:
        reasons.append("dominant_stale_hold")
    if dead / n > LIMITS["max_dead_day_share"]:
        reasons.append("dominant_dead_days")
    return reasons, stats


def main():
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    ddir = os.path.join(data_root, "downloads", DATASET_ID)
    sdir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    idir = os.path.join(data_root, "index", DATASET_ID)
    fdir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (sdir, idir, fdir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(sdir):
        if name.endswith(".bin"):
            os.remove(os.path.join(sdir, name))
    meta = json.load(open(os.path.join(ddir, "9069_system_metadata.json"), encoding="utf-8"))
    metrics = meta["Metrics"]
    sources = [ln.rstrip("\n").split("\t") for ln in open(os.path.join(recipe_dir, "sources.tsv"), encoding="utf-8")][1:]
    csvs = sorted((r[1], r[3]) for r in sources if r[0] == "string01_csv")

    index_rows, rejected = [], []
    totals = collections.Counter()
    for cid, filename in csvs:
        header, metric_id, rows, values, stamps, dropped = parse_csv(os.path.join(ddir, filename), cid, metrics)
        totals["rows"] += rows
        for k, v in dropped.items():
            totals["dropped_" + k] += v
        reasons, stats = quality(values, stamps)
        if reasons:
            rejected.append({"combiner": cid, "reasons": reasons, **stats})
            print("reject combiner=%s reasons=%s" % (cid, ",".join(reasons)))
            continue
        payload = struct.pack("<%dd" % len(values), *values)
        stored = struct.unpack("<%dd" % len(values), payload)
        rel = "samples/%s/%s/combiner_%s_string_01.bin" % (DATASET_ID, SERIES_ID, cid)
        with open(os.path.join(data_root, rel), "wb") as fh:
            fh.write(payload)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "combiner": cid,
            "source_file": filename,
            "source_header": header,
            "metric_id": metric_id,
            "source_rows": rows,
            "dropped_rows": sum(dropped.values()),
            "first_timestamp": stamps[0],
            "last_timestamp": stamps[-1],
            "min": min(stored),
            "max": max(stored),
            "zero_share": round(stats["zero_share"], 6),
            "top_value_share": round(stats["top_value_share"], 6),
            "stale_hold_share": round(stats["stale_hold_share"], 6),
            "dead_day_share": round(stats["dead_day_share"], 6),
            "distinct_values": stats["distinct_values"],
            "sha256": hashlib.sha256(payload).hexdigest(),
        })
        totals["samples"] += 1
        totals["values"] += len(values)
        totals["bytes"] += len(payload)
        totals["dead_day_values"] += stats["dead_day_values"]
        print("sample combiner=%s values=%d zero_share=%.3f stale=%.4f dead_days=%.4f distinct=%d" % (
            cid, len(values), stats["zero_share"], stats["stale_hold_share"],
            stats["dead_day_share"], stats["distinct_values"]))

    with open(os.path.join(idir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {"csv_files": len(csvs), "limits": LIMITS, "stale_run_rows": STALE_RUN,
               "dead_day_min_rows": DEAD_DAY_MIN_ROWS,
               "totals": dict(totals), "rejected": rejected}
    with open(os.path.join(fdir, "build_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    print("build summary samples=%d values=%d bytes=%d rejected=%d dropped=%s" % (
        totals["samples"], totals["values"], totals["bytes"], len(rejected),
        {k: v for k, v in totals.items() if k.startswith("dropped_")}))
    if totals["samples"] == 0:
        raise SystemExit("no samples built")


if __name__ == "__main__":
    main()
