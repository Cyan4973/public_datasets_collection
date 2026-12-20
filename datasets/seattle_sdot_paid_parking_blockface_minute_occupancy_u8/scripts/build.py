#!/usr/bin/env python3
"""Build seattle_sdot_paid_parking_blockface_minute_occupancy_u8 from local day files.

Input : downloads/<id>/days/2024-MM-DD.csv.gz (one SoQL response per calendar day,
        rows ordered by sourceelementkey, occupancydatetime; header
        sourceelementkey,occupancydatetime,paidoccupancy).
Output: samples/<id>/paid_occupancy_u8/blockface_<key:06d>.bin, one per pinned
        blockface: its published paidoccupancy values for every 2024 row, in
        occupancydatetime order (days in calendar order, minutes ascending),
        concatenated without padding, as uint8.
        index/<id>/samples.jsonl, filtered/<id>/build_stats.json,
        filtered/<id>/day_runs.jsonl (timestamps as run-length metadata).
"""
import csv
import datetime
import gzip
import hashlib
import io
import json
import os
import re
import sys
from collections import Counter

DATASET_ID = "seattle_sdot_paid_parking_blockface_minute_occupancy_u8"
SERIES_ID = "paid_occupancy_u8"
HERE = os.path.dirname(os.path.abspath(__file__))
TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2}):00\.000$")
MIN_NONZERO = 1000   # drop rule: fewer nonzero minutes in the year
MIN_DISTINCT = 3     # drop rule: fewer distinct values in the year


def load_selected():
    out = {}
    with open(os.path.join(HERE, "selected_blockfaces.tsv"), encoding="utf-8") as handle:
        handle.readline()
        for line in handle:
            p = line.rstrip("\n").split("\t")
            out[int(p[0])] = {"year_rows": int(p[1]), "max": int(p[2]), "sum": int(p[3]),
                              "spaces_min": int(p[4]), "spaces_max": int(p[5])}
    return out


def dates_2024():
    day = datetime.date(2024, 1, 1)
    while day.year == 2024:
        yield day.isoformat()
        day += datetime.timedelta(days=1)


def main() -> int:
    data_root = sys.argv[1]
    days_dir = os.path.join(data_root, "downloads", DATASET_ID, "days")
    sample_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    index_dir = os.path.join(data_root, "index", DATASET_ID)
    filtered_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (sample_dir, index_dir, filtered_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(sample_dir):
        if name.endswith(".bin"):
            os.remove(os.path.join(sample_dir, name))

    selected = load_selected()
    values = {k: bytearray() for k in selected}
    runs = {k: [] for k in selected}          # [date, start_minute, length]
    last = {k: None for k in selected}        # (date, minute)
    day_rows = {}
    for date in dates_2024():
        path = os.path.join(days_dir, f"{date}.csv.gz")
        if not os.path.isfile(path):
            raise SystemExit(f"missing {path}; run download.sh")
        n = 0
        with io.TextIOWrapper(gzip.open(path, "rb"), encoding="utf-8", newline="") as handle:
            reader = csv.reader(handle)
            if next(reader) != ["sourceelementkey", "occupancydatetime", "paidoccupancy"]:
                raise SystemExit(f"{path}: bad header")
            for key_s, ts, val in reader:
                key = int(key_s)
                if key not in values:
                    raise SystemExit(f"{path}: unexpected key {key}")
                m = TS_RE.match(ts)
                if not m or m.group(1) != date:
                    raise SystemExit(f"{path}: bad timestamp {ts!r}")
                minute = int(m.group(2)) * 60 + int(m.group(3))
                v = int(val)
                if not 0 <= v <= 255 or val != str(v):
                    raise SystemExit(f"{path}: bad paidoccupancy {val!r}")
                stamp = (date, minute)
                if last[key] is not None and stamp <= last[key]:
                    raise SystemExit(f"{path}: key {key} timestamps not strictly increasing at {ts}")
                r = runs[key]
                if r and r[-1][0] == date and r[-1][1] + r[-1][2] == minute:
                    r[-1][2] += 1
                else:
                    r.append([date, minute, 1])
                last[key] = stamp
                values[key].append(v)
                n += 1
        day_rows[date] = n

    index_rows = []
    dropped = []
    run_lines = []
    lengths = []
    for key in sorted(selected):
        buf = values[key]
        pin = selected[key]
        if len(buf) != pin["year_rows"] or sum(buf) != pin["sum"]:
            raise SystemExit(f"key {key}: {len(buf)} rows / sum {sum(buf)} differ from pinned "
                             f"{pin['year_rows']} / {pin['sum']}")
        counts = Counter(buf)
        nonzero = len(buf) - counts.get(0, 0)
        if nonzero < MIN_NONZERO or len(counts) < MIN_DISTINCT:
            dropped.append({"sourceelementkey": key, "rows": len(buf), "nonzero_minutes": nonzero,
                            "distinct_values": len(counts)})
            continue
        name = f"blockface_{key:06d}.bin"
        with open(os.path.join(sample_dir, name), "wb") as out:
            out.write(buf)
        paid_days = len({r[0] for r in runs[key]})
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(buf),
            "value_count": len(buf),
            "sourceelementkey": key,
            "first_timestamp": f"{runs[key][0][0]}T{runs[key][0][1] // 60:02d}:{runs[key][0][1] % 60:02d}:00",
            "last_timestamp": f"{runs[key][-1][0]}T{(runs[key][-1][1] + runs[key][-1][2] - 1) // 60:02d}:"
                              f"{(runs[key][-1][1] + runs[key][-1][2] - 1) % 60:02d}:00",
            "paid_days": paid_days,
            "minute_runs": len(runs[key]),
            "parkingspacecount_min": pin["spaces_min"],
            "parkingspacecount_max": pin["spaces_max"],
            "min_value": min(buf),
            "max_value": max(buf),
            "nonzero_minutes": nonzero,
            "distinct_values": len(counts),
            "sha256": hashlib.sha256(buf).hexdigest(),
        })
        run_lines.append(json.dumps({"sourceelementkey": key, "runs": runs[key]}, separators=(",", ":")))
        lengths.append(len(buf))

    with open(os.path.join(index_dir, "samples.jsonl.part"), "w", encoding="utf-8") as handle:
        for row in index_rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(os.path.join(index_dir, "samples.jsonl.part"), os.path.join(index_dir, "samples.jsonl"))
    with open(os.path.join(filtered_dir, "day_runs.jsonl"), "w", encoding="utf-8") as handle:
        handle.write("\n".join(run_lines) + "\n")
    lengths.sort()
    all_counts = Counter()
    for key in sorted(selected):
        if any(d["sourceelementkey"] == key for d in dropped):
            continue
        all_counts.update(values[key])
    total = sum(lengths)
    stats = {
        "dataset_id": DATASET_ID,
        "selected_blockfaces": len(selected),
        "samples": len(index_rows),
        "dropped": dropped,
        "drop_rule": f"nonzero_minutes < {MIN_NONZERO} or distinct_values < {MIN_DISTINCT}",
        "total_values": total,
        "sample_values_min_median_max": [lengths[0], lengths[len(lengths) // 2], lengths[-1]] if lengths else [],
        "nonempty_days": sum(1 for n in day_rows.values() if n),
        "day_rows": day_rows,
        "value_histogram": {str(k): v for k, v in sorted(all_counts.items())},
        "zero_share": round(all_counts.get(0, 0) / total, 4) if total else None,
    }
    with open(os.path.join(filtered_dir, "build_stats.json"), "w", encoding="utf-8") as handle:
        json.dump(stats, handle, indent=1)
    print(f"samples={len(index_rows)} dropped={len(dropped)} total_bytes={total} "
          f"median_values={stats['sample_values_min_median_max'][1] if lengths else 0} "
          f"nonempty_days={stats['nonempty_days']} zero_share={stats['zero_share']}")
    if len(index_rows) < 50:
        raise SystemExit("fewer than 50 samples built")
    return 0


if __name__ == "__main__":
    sys.exit(main())
