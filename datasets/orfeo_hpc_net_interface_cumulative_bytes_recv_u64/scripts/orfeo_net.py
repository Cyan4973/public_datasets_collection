#!/usr/bin/env python3
"""ORFEO HPC net table: per (host, interface) x day bytes_recv counter samples.

Subcommands:
  preflight  validate one downloaded day file (footer, schema, statistics)
  build      decode the pinned day files and emit little-endian uint64 samples
             plus samples.jsonl and ingest_stats.json

The independent re-derivation lives in verify_samples.py.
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

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import orfeopq as P  # noqa: E402

DATASET_ID = "orfeo_hpc_net_interface_cumulative_bytes_recv_u64"
SERIES_ID = "interface_bytes_recv_u64"
COLUMNS = ["timestamp", "host", "interface", "bytes_recv"]
EXPECTED_SCHEMA = [
    ("timestamp", P.INT64, 0),
    ("host", P.BYTE_ARRAY, 0),
    ("interface", P.BYTE_ARRAY, 0),
    ("bytes_sent", P.INT64, 1),
    ("bytes_recv", P.INT64, 1),
    ("packets_sent", P.INT64, 1),
    ("packets_recv", P.INT64, 1),
]
# Selection rules (mirrored in verify_samples.py)
INTERFACE_ALLOW = re.compile(r"^(bond[0-9]+|ib[a-z0-9]+|eth[0-9]+|en[a-z0-9]+)$")
HOST_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]*$")
MIN_ROWS = 1000
MIN_CHANGED_FRACTION = 0.10
GAP_US = 1_500_000
DAY_US = 86_400_000_000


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
    """Validate schema, codec and footer statistics; return chunk table."""
    created = (meta.get(6) or b"").decode("utf-8", "replace")
    if not created.startswith("parquet-cpp-arrow"):
        raise BuildError(f"{day}: unexpected created_by {created!r}")
    leaves = P.schema_leaves(meta)
    got = [(el[4].decode(), el.get(1), el.get(3, 0)) for el in meta[2][1:]]
    if got != EXPECTED_SCHEMA:
        raise BuildError(f"{day}: schema mismatch {got}")
    ts_el = meta[2][1]
    lt = ts_el.get(10) or {}
    if 8 not in lt or 2 not in (lt[8].get(2) or {}):  # TIMESTAMP(MICROS)
        raise BuildError(f"{day}: timestamp is not TIMESTAMP(MICROS): {lt}")
    chunks = P.column_chunks(meta, COLUMNS)
    total = 0
    lo = day_start_us(day)
    hi = lo + DAY_US
    for i, (nrows, cols) in enumerate(chunks):
        total += nrows
        for name, info in cols.items():
            if info["codec"] not in (0, 6):
                raise BuildError(f"{day} rg{i} {name}: codec {info['codec']}")
            if info["num_values"] != nrows:
                raise BuildError(f"{day} rg{i} {name}: num_values != num_rows")
        if cols["bytes_recv"]["null_count"] not in (0, None):
            raise BuildError(f"{day} rg{i}: bytes_recv has {cols['bytes_recv']['null_count']} nulls")
    if total != meta[3]:
        raise BuildError(f"{day}: row-group rows {total} != file rows {meta[3]}")
    # timestamp statistics must lie inside the UTC day
    for i, rg in enumerate(meta[4]):
        for cc in rg[1]:
            md = cc[3]
            if md[3] == [b"timestamp"]:
                st = md.get(12) or {}
                mn, mx = stat_int64(st.get(6)), stat_int64(st.get(5))
                if mn is None or mx is None or mn < lo or mx >= hi:
                    raise BuildError(f"{day} rg{i}: timestamp stats {mn}..{mx} outside day")
            if md[3] == [b"bytes_recv"]:
                st = md.get(12) or {}
                mn = stat_int64(st.get(6))
                if mn is None or mn < 0:
                    raise BuildError(f"{day} rg{i}: bytes_recv min stat {mn}")
    return leaves, chunks


def footer_stats(meta, rg_index, name):
    for cc in meta[4][rg_index][1]:
        md = cc[3]
        if md[3] == [name.encode()]:
            st = md.get(12) or {}
            return stat_int64(st.get(6)), stat_int64(st.get(5)), st.get(3)
    raise BuildError(f"missing column {name}")


def cmd_preflight(args):
    with open(args.file, "rb") as fh:
        meta = P.read_file_footer(fh)
    leaves, chunks = check_footer(meta, args.day)
    print(f"preflight_ok day={args.day} rows={meta[3]} row_groups={len(chunks)} "
          f"created_by={(meta.get(6) or b'').decode()}")


# ------------------------------------------------------------------ build --


def decode_day(path, day, page_stats):
    """Return {(host, iface): (ts array('q'), recv array('q'))} in file order,
    plus the number of rows."""
    per = {}
    lo = day_start_us(day)
    hi = lo + DAY_US
    with open(path, "rb") as fh:
        meta = P.read_file_footer(fh)
        leaves, chunks = check_footer(meta, day)
        for i, (nrows, cols) in enumerate(chunks):
            dec = {}
            for name in COLUMNS:
                defs, vals = P.decode_chunk(P.read_chunk(fh, cols[name]), cols[name], leaves[name][1], page_stats)
                if len(defs) != nrows or len(vals) != nrows:
                    raise BuildError(f"{day} rg{i} {name}: {len(vals)} present values for {nrows} rows (nulls are fatal)")
                dec[name] = vals
            ts, recv = dec["timestamp"], dec["bytes_recv"]
            # cross-check the decoder against the writer's footer statistics
            for name, vals in (("timestamp", ts), ("bytes_recv", recv)):
                mn, mx, nulls = footer_stats(meta, i, name)
                if (min(vals), max(vals)) != (mn, mx) or nulls not in (0, None):
                    raise BuildError(f"{day} rg{i} {name}: decoded range {min(vals)}..{max(vals)} != footer {mn}..{mx}")
            if min(ts) < lo or max(ts) >= hi:
                raise BuildError(f"{day} rg{i}: timestamp outside the UTC day")
            if min(recv) < 0:
                raise BuildError(f"{day} rg{i}: negative bytes_recv")
            keycache = {}
            for t, h, f, v in zip(ts, dec["host"], dec["interface"], recv):
                k = keycache.get((h, f))
                if k is None:
                    k = (h.decode("ascii"), f.decode("ascii"))
                    keycache[(h, f)] = k
                    if k not in per:
                        per[k] = (array("q"), array("q"))
                a = per[k]
                a[0].append(t)
                a[1].append(v)
    return per, meta[3]


def order_series(ts, vals):
    """Timestamp order (stable on ties). Returns (ts, vals, resorted)."""
    if all(ts[j] <= ts[j + 1] for j in range(len(ts) - 1)):
        return ts, vals, False
    idx = sorted(range(len(ts)), key=ts.__getitem__)
    return array("q", (ts[j] for j in idx)), array("q", (vals[j] for j in idx)), True


def series_profile(ts, vals):
    n = len(vals)
    changed = sum(1 for j in range(n - 1) if vals[j + 1] != vals[j])
    return {
        "rows": n,
        "changed_fraction": changed / (n - 1) if n > 1 else 0.0,
        "counter_decreases": sum(1 for j in range(n - 1) if vals[j + 1] < vals[j]),
        "duplicate_timestamps": sum(1 for j in range(n - 1) if ts[j + 1] == ts[j]),
        "gaps_over_1p5s": sum(1 for j in range(n - 1) if ts[j + 1] - ts[j] > GAP_US),
        "max_step_us": max((ts[j + 1] - ts[j] for j in range(n - 1)), default=0),
    }


def exclusion_reason(host, iface, prof):
    if not HOST_OK.match(host):
        raise BuildError(f"unexpected host name {host!r}")
    if not INTERFACE_ALLOW.match(iface):
        return "virtual_or_loopback_interface"
    if prof["rows"] < MIN_ROWS:
        return "fewer_than_1000_rows"
    if prof["changed_fraction"] < MIN_CHANGED_FRACTION:
        return "idle_counter_changed_in_under_10pct_of_steps"
    return None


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
    stats = {"dataset_id": DATASET_ID, "days": {}, "page_stats": {}}
    for res in resources:
        day = res["day"]
        path = os.path.join(args.downloads, res["file"])
        if not os.path.isfile(path) or os.path.getsize(path) != res["size"]:
            raise BuildError(f"missing or wrong-size {path}; run download.sh")
        per, nrows = decode_day(path, day, stats["page_stats"])
        dstat = {"file": res["file"], "rows": nrows, "keys": len(per), "emitted": 0, "excluded": {},
                 "resorted_keys": 0, "duplicate_timestamps": 0, "gaps_over_1p5s": 0, "counter_decreases": 0}
        os.makedirs(os.path.join(out_root, day), exist_ok=True)
        for (host, iface) in sorted(per):
            ts, vals = per[(host, iface)]
            ts, vals, resorted = order_series(ts, vals)
            prof = series_profile(ts, vals)
            reason = exclusion_reason(host, iface, prof)
            if reason:
                dstat["excluded"].setdefault(reason, []).append(
                    {"host": host, "interface": iface, "rows": prof["rows"],
                     "changed_fraction": round(prof["changed_fraction"], 6)})
                continue
            dstat["resorted_keys"] += int(resorted)
            for k in ("duplicate_timestamps", "gaps_over_1p5s", "counter_decreases"):
                dstat[k] += prof[k]
            out = array("Q", vals)
            if sys.byteorder != "little":
                out.byteswap()
            payload = out.tobytes()
            rel = os.path.join("samples", DATASET_ID, SERIES_ID, day, f"{host}__{iface}.bin")
            with open(os.path.join(data_root, rel), "wb") as fh:
                fh.write(payload)
            rows_out.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "uint",
                "bit_width": 64,
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(payload),
                "value_count": len(vals),
                "day": day,
                "host": host,
                "interface": iface,
                "first_timestamp_us": ts[0],
                "last_timestamp_us": ts[-1],
                "duplicate_timestamps": prof["duplicate_timestamps"],
                "gaps_over_1p5s": prof["gaps_over_1p5s"],
                "max_step_us": prof["max_step_us"],
                "counter_decreases": prof["counter_decreases"],
                "changed_fraction": round(prof["changed_fraction"], 6),
                "min": min(vals),
                "max": max(vals),
                "sha256": hashlib.sha256(payload).hexdigest(),
            })
            dstat["emitted"] += 1
        stats["days"][day] = dstat
        excl = {k: len(v) for k, v in dstat["excluded"].items()}
        print(f"day={day} rows={nrows} keys={len(per)} emitted={dstat['emitted']} excluded={excl} "
              f"resorted={dstat['resorted_keys']} dup_ts={dstat['duplicate_timestamps']} "
              f"gaps={dstat['gaps_over_1p5s']} decreases={dstat['counter_decreases']}", flush=True)
        del per
    if not rows_out:
        raise BuildError("no samples emitted")
    with open(index_path + ".tmp", "w", encoding="utf-8") as fh:
        for r in rows_out:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(index_path + ".tmp", index_path)
    counts = sorted(r["value_count"] for r in rows_out)
    stats["totals"] = {
        "sample_count": len(rows_out),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows_out),
        "value_count": sum(counts),
        "median_value_count": counts[len(counts) // 2],
        "interfaces": sorted({r["interface"] for r in rows_out}),
        "hosts": len({r["host"] for r in rows_out}),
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
