#!/usr/bin/env python3
"""ORFEO HPC ipmi_sensor table: per host x UTC day Processor_1_Temp samples.

Subcommands:
  preflight  validate one downloaded day file (footer, schema, statistics)
  build      selectively decode the pinned day files and emit one little-endian
             uint8 sample per (host, day) of the 'Processor_1_Temp' sensor
             (unit 'C'), plus samples.jsonl and ingest_stats.json

The independent full-decode re-derivation lives in verify_samples.py.
"""

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import struct
import sys
from array import array
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import orfeopq as P  # noqa: E402
import ipmisel as S  # noqa: E402

DATASET_ID = "orfeo_hpc_ipmi_processor_temperature_c_u8"
SERIES_ID = "processor_1_temp_c_u8"
COLUMNS = ["timestamp", "host", "name", "unit", "value"]
EXPECTED_SCHEMA = [
    ("timestamp", P.INT64, 0),
    ("host", P.BYTE_ARRAY, 0),
    ("name", P.BYTE_ARRAY, 0),
    ("unit", P.BYTE_ARRAY, 0),
    ("value", P.DOUBLE, 1),
]
# Selection rules (mirrored in verify_samples.py)
TARGET_NAME = b"Processor_1_Temp"
TARGET_UNIT = b"C"
HOST_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]*$")
MIN_ROWS = 3600            # at least one hour of 1 Hz readings in the day
MAX_MODE_FRACTION = 0.99   # drop host-days where one value fills >= 99%
VALUE_MAX = 127            # every value must be an integer in 0..127
GAP_US = 1_500_000
DAY_US = 86_400_000_000
FILL_BINS = [0.5, 0.8, 0.9, 0.95, 0.99]


class BuildError(Exception):
    pass


def read_resources(path):
    out = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        if header != ["day", "file", "size_bytes", "sha256"]:
            raise BuildError(f"bad resources.tsv header {header}")
        for line in fh:
            if not line.strip():
                continue
            day, name, size, sha = line.rstrip("\n").split("\t")
            out.append({"day": day, "file": name, "size": int(size), "sha256": sha})
    return out


def day_start_us(day):
    d = dt.datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=dt.timezone.utc)
    return int(d.timestamp()) * 1_000_000


def stat_int64(raw):
    if raw is None or len(raw) != 8:
        return None
    return struct.unpack("<q", raw)[0]


def check_footer(meta, day):
    """Validate schema, codec and footer statistics; return (leaves, chunks, nulls)."""
    created = (meta.get(6) or b"").decode("utf-8", "replace")
    if not created.startswith("parquet-cpp-arrow"):
        raise BuildError(f"{day}: unexpected created_by {created!r}")
    leaves = P.schema_leaves(meta)
    got = [(el[4].decode(), el.get(1), el.get(3, 0)) for el in meta[2][1:]]
    if got != EXPECTED_SCHEMA:
        raise BuildError(f"{day}: schema mismatch {got}")
    lt = meta[2][1].get(10) or {}
    if 8 not in lt or 2 not in (lt[8].get(2) or {}):  # TIMESTAMP(MICROS)
        raise BuildError(f"{day}: timestamp is not TIMESTAMP(MICROS): {lt}")
    chunks = P.column_chunks(meta, COLUMNS)
    total = 0
    value_nulls = 0
    lo = day_start_us(day)
    hi = lo + DAY_US
    for i, (nrows, cols) in enumerate(chunks):
        total += nrows
        for name, info in cols.items():
            if info["codec"] not in (0, 6):
                raise BuildError(f"{day} rg{i} {name}: codec {info['codec']}")
            if info["num_values"] != nrows:
                raise BuildError(f"{day} rg{i} {name}: num_values != num_rows")
        value_nulls += cols["value"]["null_count"] or 0
    if total != meta[3]:
        raise BuildError(f"{day}: row-group rows {total} != file rows {meta[3]}")
    for i, rg in enumerate(meta[4]):
        for cc in rg[1]:
            md = cc[3]
            if md[3] == [b"timestamp"]:
                st = md.get(12) or {}
                mn, mx = stat_int64(st.get(6)), stat_int64(st.get(5))
                if mn is None or mx is None or mn < lo or mx >= hi:
                    raise BuildError(f"{day} rg{i}: timestamp stats {mn}..{mx} outside day")
    return leaves, chunks, value_nulls


def cmd_preflight(args):
    with open(args.file, "rb") as fh:
        meta = P.read_file_footer(fh)
    _leaves, chunks, nulls = check_footer(meta, args.day)
    print(f"preflight_ok day={args.day} rows={meta[3]} row_groups={len(chunks)} "
          f"value_nulls_in_footer={nulls} created_by={(meta.get(6) or b'').decode()}")


# ------------------------------------------------------------------ build --


def check_value(v, where):
    """Values must be integral degrees in 0..VALUE_MAX; anything else is fatal."""
    if v != v or v < 0 or v > VALUE_MAX or v != int(v):
        raise BuildError(f"{where}: value {v!r} is not an integer in 0..{VALUE_MAX}")
    return int(v)


def decode_day(path, day, stats):
    """Selective decode. Returns ({host: (ts array('q'), val array('B'))} in file
    order, per-day counters)."""
    per = {}
    lo = day_start_us(day)
    hi = lo + DAY_US
    c = Counter()
    all_hosts = set()
    with open(path, "rb") as fh:
        meta = P.read_file_footer(fh)
        leaves, chunks, footer_nulls = check_footer(meta, day)
        c["footer_value_nulls"] = footer_nulls
        for i, (nrows, cols) in enumerate(chunks):
            c["rows"] += nrows
            rows, _names = S.find_rows(P.read_chunk(fh, cols["name"]), cols["name"], TARGET_NAME, stats)
            hosts, hdict = S.select_values(P.read_chunk(fh, cols["host"]), cols["host"], 0, rows)
            all_hosts.update(hdict)
            if not rows:
                c["row_groups_without_target"] += 1
                continue
            units, _ = S.select_values(P.read_chunk(fh, cols["unit"]), cols["unit"], 0, rows)
            ts, _ = S.select_values(P.read_chunk(fh, cols["timestamp"]), cols["timestamp"], 0, rows)
            vals, _ = S.select_values(P.read_chunk(fh, cols["value"]), cols["value"], leaves["value"][1], rows)
            if not (len(hosts) == len(units) == len(ts) == len(vals) == len(rows)):
                raise BuildError(f"{day} rg{i}: selected column lengths disagree")
            c["name_rows"] += len(rows)
            for t, h, u, v in zip(ts, hosts, units, vals):
                if u != TARGET_UNIT:
                    c["name_rows_other_unit"] += 1
                    continue
                if v is None:
                    c["null_values_dropped"] += 1
                    continue
                if t < lo or t >= hi:
                    raise BuildError(f"{day} rg{i}: timestamp {t} outside the UTC day")
                a = per.get(h)
                if a is None:
                    a = per[h] = (array("q"), array("B"))
                a[0].append(t)
                a[1].append(check_value(v, f"{day} rg{i} {h!r}"))
            c["kept_rows"] = sum(len(a[0]) for a in per.values())
    out = {}
    for h, a in per.items():
        host = h.decode("ascii")
        if not HOST_OK.match(host):
            raise BuildError(f"unexpected host name {host!r}")
        out[host] = a
    c["hosts_in_file"] = len(all_hosts)
    hosts_without = sorted(x.decode("ascii", "replace") for x in all_hosts if x not in per)
    return out, c, hosts_without


def order_dedupe(ts, vals):
    """Stable timestamp sort; drop exact duplicate timestamps keeping the first
    row in file order. Returns (ts, vals, resorted, dups, dup_value_conflicts)."""
    n = len(ts)
    resorted = any(ts[j] > ts[j + 1] for j in range(n - 1))
    if resorted:
        idx = sorted(range(n), key=ts.__getitem__)
        ts = array("q", (ts[j] for j in idx))
        vals = array("B", (vals[j] for j in idx))
    ots, ovals = array("q"), array("B")
    dups = conflicts = 0
    prev = None
    for t, v in zip(ts, vals):
        if t == prev:
            dups += 1
            if v != ovals[-1]:
                conflicts += 1
            continue
        ots.append(t)
        ovals.append(v)
        prev = t
    return ots, ovals, resorted, dups, conflicts


def series_profile(ts, vals):
    n = len(vals)
    cnt = Counter(vals)
    mode_value, mode_n = max(cnt.items(), key=lambda kv: (kv[1], -kv[0]))
    steps = [ts[j + 1] - ts[j] for j in range(n - 1)]
    return {
        "rows": n,
        "mode_value": mode_value,
        "mode_fraction": mode_n / n,
        "distinct_values": len(cnt),
        "gaps_over_1p5s": sum(1 for s in steps if s > GAP_US),
        "max_step_us": max(steps, default=0),
    }


def exclusion_reason(prof):
    if prof["rows"] < MIN_ROWS:
        return "fewer_than_3600_rows"
    if prof["mode_fraction"] >= MAX_MODE_FRACTION:
        return "single_value_fills_99pct_or_more"
    return None


def fill_bin(f):
    lo = 0.0
    for b in FILL_BINS:
        if f < b:
            return f"[{lo:.2f},{b:.2f})"
        lo = b
    return f"[{lo:.2f},1.00]"


def cmd_build(args):
    resources = read_resources(args.resources)
    data_root = args.data_root
    out_root = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    index_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    stats_path = os.path.join(data_root, "filtered", DATASET_ID, "ingest_stats.json")
    for d in (os.path.dirname(index_path), os.path.dirname(stats_path)):
        os.makedirs(d, exist_ok=True)
    if os.path.isdir(out_root):
        for root, _dirs, files in os.walk(out_root):
            for f in files:
                if f.endswith(".bin"):
                    os.remove(os.path.join(root, f))
    rows_out = []
    stats = {"dataset_id": DATASET_ID, "days": {}, "decoder_stats": {}}
    for res in resources:
        day = res["day"]
        path = os.path.join(args.downloads, res["file"])
        if not os.path.isfile(path) or os.path.getsize(path) != res["size"]:
            raise BuildError(f"missing or wrong-size {path}; run download.sh")
        per, c, hosts_without = decode_day(path, day, stats["decoder_stats"])
        dstat = dict(c)
        dstat.update({"file": res["file"], "hosts_with_target": len(per),
                      "hosts_without_target": hosts_without, "emitted": 0, "excluded": [],
                      "resorted_hosts": 0, "duplicate_timestamps_dropped": 0,
                      "duplicate_value_conflicts": 0, "gaps_over_1p5s": 0})
        os.makedirs(os.path.join(out_root, day), exist_ok=True)
        for host in sorted(per):
            ts, vals, resorted, dups, conflicts = order_dedupe(*per[host])
            prof = series_profile(ts, vals)
            reason = exclusion_reason(prof)
            if reason:
                dstat["excluded"].append({"host": host, "reason": reason, "rows": prof["rows"],
                                          "mode_value": prof["mode_value"],
                                          "mode_fraction": round(prof["mode_fraction"], 6)})
                continue
            dstat["resorted_hosts"] += int(resorted)
            dstat["duplicate_timestamps_dropped"] += dups
            dstat["duplicate_value_conflicts"] += conflicts
            dstat["gaps_over_1p5s"] += prof["gaps_over_1p5s"]
            payload = vals.tobytes()
            rel = os.path.join("samples", DATASET_ID, SERIES_ID, day, f"{host}.bin")
            with open(os.path.join(data_root, rel), "wb") as fh:
                fh.write(payload)
            rows_out.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": len(payload),
                "value_count": len(vals),
                "day": day,
                "host": host,
                "first_timestamp_us": ts[0],
                "last_timestamp_us": ts[-1],
                "duplicate_timestamps_dropped": dups,
                "gaps_over_1p5s": prof["gaps_over_1p5s"],
                "max_step_us": prof["max_step_us"],
                "min": min(vals),
                "max": max(vals),
                "mode_value": prof["mode_value"],
                "mode_fraction": round(prof["mode_fraction"], 6),
                "distinct_values": prof["distinct_values"],
                "sha256": hashlib.sha256(payload).hexdigest(),
            })
            dstat["emitted"] += 1
        stats["days"][day] = dstat
        print(f"day={day} rows={c['rows']} name_rows={c['name_rows']} kept_rows={c['kept_rows']} "
              f"other_unit={c['name_rows_other_unit']} nulls_dropped={c['null_values_dropped']} "
              f"hosts={len(per)} without_target={hosts_without} emitted={dstat['emitted']} "
              f"excluded={[(e['host'], e['reason'], e['mode_fraction']) for e in dstat['excluded']]} "
              f"resorted={dstat['resorted_hosts']} dup_ts={dstat['duplicate_timestamps_dropped']} "
              f"dup_conflicts={dstat['duplicate_value_conflicts']} gaps={dstat['gaps_over_1p5s']}",
              flush=True)
        del per
    if not rows_out:
        raise BuildError("no samples emitted")
    with open(index_path + ".tmp", "w", encoding="utf-8") as fh:
        for r in rows_out:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(index_path + ".tmp", index_path)
    counts = sorted(r["value_count"] for r in rows_out)
    fills = Counter(fill_bin(r["mode_fraction"]) for r in rows_out)
    stats["totals"] = {
        "sample_count": len(rows_out),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows_out),
        "value_count": sum(counts),
        "median_value_count": counts[len(counts) // 2],
        "min_value_count": counts[0],
        "hosts": len({r["host"] for r in rows_out}),
        "value_min": min(r["min"] for r in rows_out),
        "value_max": max(r["max"] for r in rows_out),
        "mode_fraction_histogram": dict(sorted(fills.items())),
        "samples_mode_fraction_ge_0p8": sum(1 for r in rows_out if r["mode_fraction"] >= 0.8),
        "excluded_host_days": sum(len(d["excluded"]) for d in stats["days"].values()),
        "null_values_dropped": sum(d.get("null_values_dropped", 0) for d in stats["days"].values()),
    }
    with open(stats_path, "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    print("totals " + json.dumps(stats["totals"], sort_keys=True))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("preflight")
    p.add_argument("--file", required=True)
    p.add_argument("--day", required=True)
    b = sub.add_parser("build")
    b.add_argument("--resources", required=True)
    b.add_argument("--downloads", required=True)
    b.add_argument("--data-root", required=True)
    args = ap.parse_args()
    try:
        if args.cmd == "preflight":
            cmd_preflight(args)
        else:
            cmd_build(args)
    except (BuildError, P.ParquetError) as e:
        print(f"FATAL: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
