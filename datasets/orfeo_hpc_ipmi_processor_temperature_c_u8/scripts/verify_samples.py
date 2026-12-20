#!/usr/bin/env python3
"""Independent re-derivation of every ORFEO Processor_1_Temp sample.

Unlike the build (selective decoding in ipmisel.py), this decodes every row of
every column with the generic full decoder orfeopq.decode_chunk, filters rows
by decoded name and unit strings, regroups by host with separately written
code, and then checks the sample bytes, every index field, the ingest stats
totals and the manifest counts. Days are processed in parallel worker
processes.
"""

import argparse
import hashlib
import json
import os
import re
import sys
import tomllib
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import orfeopq as P  # noqa: E402

DATASET_ID = "orfeo_hpc_ipmi_processor_temperature_c_u8"
SERIES_ID = "processor_1_temp_c_u8"
NAME = b"Processor_1_Temp"
UNIT = b"C"
MIN_ROWS = 3600
MAX_MODE_FRACTION = 0.99
DAY_US = 86_400_000_000
GAP_US = 1_500_000


def fail(msg):
    raise SystemExit(f"VERIFY FAILED: {msg}")


def rederive_day(args):
    day, path = args
    import datetime as dt
    lo = int(dt.datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=dt.timezone.utc).timestamp()) * 1_000_000
    cols = ["timestamp", "host", "name", "unit", "value"]
    groups = defaultdict(list)  # host -> [(ts, file_order, value)]
    nulls = other_unit = 0
    order = 0
    with open(path, "rb") as fh:
        meta = P.read_file_footer(fh)
        leaves = P.schema_leaves(meta)
        for nrows, chunks in P.column_chunks(meta, cols):
            dec = {}
            for c in cols:
                defs, vals = P.decode_chunk(P.read_chunk(fh, chunks[c]), chunks[c], leaves[c][1])
                if len(defs) != nrows:
                    fail(f"{day}: {c} has {len(defs)} levels for {nrows} rows")
                if len(vals) != nrows:
                    if c != "value":
                        fail(f"{day}: required column {c} has nulls")
                    it = iter(vals)
                    vals = [next(it) if d else None for d in defs]
                dec[c] = vals
            names = dec["name"]
            hit = [i for i, n in enumerate(names) if n == NAME]
            ts, hs, us, vs = dec["timestamp"], dec["host"], dec["unit"], dec["value"]
            for i in hit:
                if us[i] != UNIT:
                    other_unit += 1
                    continue
                v = vs[i]
                if v is None:
                    nulls += 1
                    continue
                if not (0 <= v <= 127) or v != round(v):
                    fail(f"{day}: non-integral or out-of-range value {v!r}")
                t = ts[i]
                if not (lo <= t < lo + DAY_US):
                    fail(f"{day}: timestamp {t} outside the day")
                groups[hs[i].decode("ascii")].append((t, order, int(v)))
                order += 1
    out = {}
    for host, recs in groups.items():
        recs.sort()  # by timestamp, then file order: first occurrence wins
        kept_t, kept_v = [], []
        for t, _o, v in recs:
            if kept_t and kept_t[-1] == t:
                continue
            kept_t.append(t)
            kept_v.append(v)
        out[host] = (kept_t, bytes(kept_v), len(recs) - len(kept_t))
    return day, out, nulls, other_unit


def expected_rows(day, host, ts, payload, dups):
    n = len(payload)
    cnt = Counter(payload)
    top = max(cnt.values())
    mode_value = min(v for v, k in cnt.items() if k == top)
    mode_fraction = top / n
    if n < MIN_ROWS or mode_fraction >= MAX_MODE_FRACTION:
        return None
    steps = [b - a for a, b in zip(ts, ts[1:])]
    if not steps or any(s <= 0 for s in steps):
        fail(f"{day} {host}: timestamps not strictly increasing after dedupe")
    if len(cnt) < 2:
        fail(f"{day} {host}: constant series")
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": os.path.join("samples", DATASET_ID, SERIES_ID, day, f"{host}.bin"),
        "numeric_kind": "uint",
        "bit_width": 8,
        "endianness": "little",
        "element_size_bytes": 1,
        "sample_size_bytes": n,
        "value_count": n,
        "day": day,
        "host": host,
        "first_timestamp_us": ts[0],
        "last_timestamp_us": ts[-1],
        "duplicate_timestamps_dropped": dups,
        "gaps_over_1p5s": sum(1 for s in steps if s > GAP_US),
        "max_step_us": max(steps),
        "min": min(payload),
        "max": max(payload),
        "mode_value": mode_value,
        "mode_fraction": round(mode_fraction, 6),
        "distinct_values": len(cnt),
        "sha256": hashlib.sha256(payload).hexdigest(),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--resources", required=True)
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()

    days = []
    with open(args.resources, encoding="utf-8") as fh:
        next(fh)
        for line in fh:
            if line.strip():
                day, name, _size, _sha = line.rstrip("\n").split("\t")
                days.append((day, os.path.join(args.downloads, name)))

    index_path = os.path.join(args.data_root, "index", DATASET_ID, "samples.jsonl")
    with open(index_path, encoding="utf-8") as fh:
        index = [json.loads(line) for line in fh if line.strip()]
    by_path = {}
    for r in index:
        if r["sample_path"] in by_path:
            fail(f"duplicate index path {r['sample_path']}")
        by_path[r["sample_path"]] = r

    workers = max(1, min(len(days), os.cpu_count() or 1, 9))
    expected = []
    day_info = {}
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for day, groups, nulls, other_unit in ex.map(rederive_day, days):
            day_info[day] = (nulls, other_unit, len(groups))
            for host in sorted(groups):
                ts, payload, dups = groups[host]
                row = expected_rows(day, host, ts, payload, dups)
                if row is not None:
                    expected.append((row, payload))
            print(f"rederived day={day} hosts={len(groups)} nulls={nulls} other_unit={other_unit}", flush=True)
    expected.sort(key=lambda rp: (rp[0]["day"], rp[0]["host"]))

    if len(expected) != len(index):
        fail(f"index has {len(index)} rows, re-derivation gives {len(expected)}")
    if [r["sample_path"] for r, _ in expected] != [r["sample_path"] for r in index]:
        fail("index order or sample set differs from the re-derivation")
    for row, payload in expected:
        got = by_path[row["sample_path"]]
        for k, v in row.items():
            if got.get(k) != v:
                fail(f"{row['sample_path']}: index field {k} = {got.get(k)!r}, expected {v!r}")
        with open(os.path.join(args.data_root, row["sample_path"]), "rb") as fh:
            disk = fh.read()
        if disk != payload:
            fail(f"{row['sample_path']}: sample bytes differ from re-derivation")

    # no stray sample files
    sample_root = os.path.join(args.data_root, "samples", DATASET_ID)
    on_disk = set()
    for root, _dirs, files in os.walk(sample_root):
        for f in files:
            on_disk.add(os.path.relpath(os.path.join(root, f), args.data_root))
    if on_disk != set(by_path):
        fail(f"sample directory and index disagree ({len(on_disk)} files vs {len(by_path)} rows)")

    # ingest stats
    stats_path = os.path.join(args.data_root, "filtered", DATASET_ID, "ingest_stats.json")
    with open(stats_path, encoding="utf-8") as fh:
        stats = json.load(fh)
    total_bytes = sum(r["sample_size_bytes"] for r in index)
    tot = stats["totals"]
    if tot["sample_count"] != len(index) or tot["total_size_bytes"] != total_bytes:
        fail("ingest_stats totals disagree with the index")
    for day, (nulls, other_unit, nhosts) in day_info.items():
        d = stats["days"][day]
        if d.get("null_values_dropped", 0) != nulls or d.get("name_rows_other_unit", 0) != other_unit:
            fail(f"{day}: null/unit counters disagree with ingest_stats")
        if d["hosts_with_target"] != nhosts:
            fail(f"{day}: host count disagrees with ingest_stats")

    # manifest
    with open(args.manifest, "rb") as fh:
        man = tomllib.load(fh)
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    s = series[0]
    if s["sample_count"] != len(index) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest counts {s['sample_count']}/{s['total_size_bytes']} != realized {len(index)}/{total_bytes}")
    if s["numeric_kind"] != "uint" or s["bit_width"] != 8 or s["endianness"] != "little":
        fail("manifest numeric type mismatch")
    if any(r["numeric_kind"] != "uint" or r["bit_width"] != 8 for r in index):
        fail("index numeric type mismatch")
    print(f"verify_samples ok samples={len(index)} bytes={total_bytes} "
          f"values={sum(r['value_count'] for r in index)} hosts={len({r['host'] for r in index})}")


if __name__ == "__main__":
    main()
