#!/usr/bin/env python3
"""Polymarket BTC 5-minute order-book deltas -> per-market float64 level sizes.

Subcommands (all local, stdlib only, Parquet via the vendored olmopq.py):

  preflight  validate the downloaded deltas.parquet / markets.parquet contract
             (magic, writer, exact schema, row and row-group counts, zero
             nulls, market spine) and decode-check the size column of the
             first and last row groups; used by download.sh
  build      decode market_id / platform_timestamp_ms / size of all 984 row
             groups, cut the stored row order at market_id changes and write
             one raw little-endian float64 sample of `size` per market plus
             the sample index
  verify     independently re-derive every sample (groupby run segmentation,
             decimal-string 2 dp check, byte comparison against the written
             files), recompute every index field from the stored bytes, and
             check manifest counts, stray files and degeneracy

The deltas `price` column is deliberately not emitted (about 99 distinct
values on the 0.01 lattice, a 7-bit code inside a double).
"""

import argparse
import hashlib
import itertools
import json
import math
import os
import shutil
import statistics
import sys
import time
import tomllib
from array import array
from collections import Counter
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import olmopq as P  # noqa: E402

DATASET_ID = "marketlens_polymarket_btc5m_lob_delta_size_price_f64"
SERIES_ID = "level_size_shares_f64"
DELTAS_REL = f"downloads/{DATASET_ID}/deltas.parquet"
MARKETS_REL = f"downloads/{DATASET_ID}/markets.parquet"
SAMPLES_REL = f"samples/{DATASET_ID}/{SERIES_ID}"
INDEX_REL = f"index/{DATASET_ID}/samples.jsonl"

EXPECTED_ROWS = 41_591_670
EXPECTED_ROW_GROUPS = 984
EXPECTED_MARKETS = 288
DELTAS_WRITER = b"parquet-cpp-arrow version 19.0.1"
MARKETS_WRITER = b"parquet-cpp-arrow version 19.0.1"
# (name, physical type, repetition) in file order; repetition 1 = OPTIONAL
DELTAS_SCHEMA = [
    ("market_id", P.BYTE_ARRAY, 1),
    ("snapshot_id", P.BYTE_ARRAY, 1),
    ("platform_timestamp_ms", P.INT64, 1),
    ("collected_at_ms", P.INT64, 1),
    ("price", P.DOUBLE, 1),
    ("size", P.DOUBLE, 1),
    ("side", P.BYTE_ARRAY, 1),
]
MARKETS_FLAT = {
    "market_id": P.BYTE_ARRAY,
    "question": P.BYTE_ARRAY,
    "open_time_ms": P.INT64,
    "close_time_ms": P.INT64,
    "resolved_at_ms": P.INT64,
    "winning_outcome": P.BYTE_ARRAY,
    "tick_size": P.DOUBLE,
}
DAY_START_MS = 1_781_481_600_000  # 2026-06-15T00:00:00Z
DAY_END_MS = DAY_START_MS + 86_400_000
MARKET_LIFE_MS = 300_000
SPAN_SLACK_MS = 6 * 3600 * 1000  # sanity bound around [open, resolved]
MAX_SIZE = 1e9  # shares; sanity bound (observed max ~1e6)
MIN_VALUES = 1_000
MIN_DISTINCT = 100
MAX_SINGLE_VALUE_SHARE = 0.8
LITTLE = sys.byteorder == "little"


def fatal(msg):
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def log(msg):
    print(f"[{datetime.now(timezone.utc).strftime('%H:%M:%S')}] {msg}", flush=True)


# ------------------------------------------------------------ contracts ----


def deltas_footer(path):
    with open(path, "rb") as fh:
        meta = P.read_file_footer(fh)
    if meta.get(6) != DELTAS_WRITER:
        fatal(f"deltas writer {meta.get(6)!r} != {DELTAS_WRITER!r}")
    schema = meta[2]
    if schema[0].get(5) != len(DELTAS_SCHEMA) or len(schema) != len(DELTAS_SCHEMA) + 1:
        fatal("deltas schema column count mismatch")
    got = [(el[4].decode(), el.get(1), el.get(3, 0)) for el in schema[1:]]
    if got != DELTAS_SCHEMA:
        fatal(f"deltas schema {got} != {DELTAS_SCHEMA}")
    if meta[3] != EXPECTED_ROWS:
        fatal(f"deltas num_rows {meta[3]} != {EXPECTED_ROWS}")
    if len(meta[4]) != EXPECTED_ROW_GROUPS:
        fatal(f"deltas row groups {len(meta[4])} != {EXPECTED_ROW_GROUPS}")
    names = [c[0] for c in DELTAS_SCHEMA]
    rgs = P.column_chunks(meta, names)
    if sum(n for n, _ in rgs) != EXPECTED_ROWS:
        fatal("row-group num_rows do not sum to the file num_rows")
    for g, (n, cols) in enumerate(rgs):
        for name, info in cols.items():
            if info["codec"] not in (0, 6):
                fatal(f"rg{g} {name}: codec {info['codec']} not ZSTD/uncompressed")
            if info["num_values"] != n:
                fatal(f"rg{g} {name}: num_values {info['num_values']} != rows {n}")
            if info["null_count"] != 0:
                fatal(f"rg{g} {name}: footer null_count {info['null_count']} != 0")
    return meta, rgs


def load_markets(path):
    """Return the market spine in file order: list of dicts."""
    with open(path, "rb") as fh:
        meta = P.read_file_footer(fh)
        if meta.get(6) != MARKETS_WRITER:
            fatal(f"markets writer {meta.get(6)!r} != {MARKETS_WRITER!r}")
        top = {}
        for el in meta[2][1:]:
            if el.get(1) is not None and el.get(3) == 1:
                top.setdefault(el[4].decode(), el.get(1))
        for name, t in MARKETS_FLAT.items():
            if top.get(name) != t:
                fatal(f"markets column {name} type {top.get(name)} != {t}")
        if meta[3] != EXPECTED_MARKETS:
            fatal(f"markets num_rows {meta[3]} != {EXPECTED_MARKETS}")
        want = ["market_id", "open_time_ms", "close_time_ms", "resolved_at_ms", "tick_size"]
        cols = {k: [] for k in want}
        for n, chunks in P.column_chunks(meta, want):
            for k in want:
                info = chunks[k]
                defs, vals = P.decode_chunk(P.read_chunk(fh, info), info, 1)
                if len(vals) != n or not all(defs):
                    fatal(f"markets column {k} has nulls")
                cols[k].extend(vals)
    out = []
    for i in range(meta[3]):
        out.append({
            "market_id": cols["market_id"][i].decode("ascii"),
            "open_time_ms": cols["open_time_ms"][i],
            "close_time_ms": cols["close_time_ms"][i],
            "resolved_at_ms": cols["resolved_at_ms"][i],
            "tick_size": cols["tick_size"][i],
        })
    ids = [m["market_id"] for m in out]
    if len(set(ids)) != len(ids):
        fatal("duplicate market_id in markets.parquet")
    prev = None
    for m in out:
        mid = m["market_id"]
        if not (mid.startswith("0x") and len(mid) == 66 and all(c in "0123456789abcdef" for c in mid[2:])):
            fatal(f"unexpected market_id form {mid!r}")
        if m["tick_size"] != 0.01:
            fatal(f"market {mid}: tick_size {m['tick_size']} != 0.01 (regime change)")
        if m["close_time_ms"] - m["open_time_ms"] != MARKET_LIFE_MS:
            fatal(f"market {mid}: not a 5-minute market")
        if not DAY_START_MS <= m["open_time_ms"] < DAY_END_MS:
            fatal(f"market {mid}: opens outside 2026-06-15 UTC")
        if prev is not None and m["open_time_ms"] <= prev:
            fatal("markets.parquet is not in strictly increasing open_time_ms order")
        prev = m["open_time_ms"]
    return out


def decode_rg(fh, cols, names):
    out = {}
    for name in names:
        info = cols[name]
        defs, vals = P.decode_chunk(P.read_chunk(fh, info), info, 1)
        if len(defs) != info["num_values"] or len(vals) != len(defs):
            fatal(f"{name}: decoded {len(vals)} values for {len(defs)} rows")
        if defs.count(0):
            fatal(f"{name}: {defs.count(0)} null rows (missing-value policy: fatal)")
        out[name] = vals
    return out


def sample_name(i, m):
    t = datetime.fromtimestamp(m["open_time_ms"] / 1000, tz=timezone.utc)
    return f"{i:03d}_{t:%Y%m%dT%H%MZ}_{m['market_id'][:18]}.bin"


def check_size_exact_2dp(x):
    """Build-side value check: finite, 0 <= x <= MAX_SIZE, exact 2 dp."""
    if not (0.0 <= x <= MAX_SIZE):  # also rejects NaN
        return False
    c = round(x * 100.0)
    return abs(x * 100.0 - c) < 1e-6 and c / 100.0 == x


# ------------------------------------------------------------ preflight ----


def cmd_preflight(args):
    deltas = os.path.join(args.data_root, DELTAS_REL)
    markets = os.path.join(args.data_root, MARKETS_REL)
    meta, rgs = deltas_footer(deltas)
    spine = load_markets(markets)
    with open(deltas, "rb") as fh:
        for g in (0, len(rgs) - 1):
            n, cols = rgs[g]
            d = decode_rg(fh, cols, ["market_id", "size"])
            bad = sum(1 for x in d["size"] if not check_size_exact_2dp(x))
            if bad:
                fatal(f"rg{g}: {bad} size values not finite / exact 2 dp / in range")
            known = {m["market_id"].encode() for m in spine}
            unknown = {x for x in set(d["market_id"]) if x not in known}
            if unknown:
                fatal(f"rg{g}: market_id values not in markets.parquet: {sorted(unknown)[:3]}")
            print(f"preflight rg{g} rows={n} markets={len(set(d['market_id']))} size_min={min(d['size'])} size_max={max(d['size'])}")
    print(f"preflight_ok rows={meta[3]} row_groups={len(rgs)} markets={len(spine)} writer={DELTAS_WRITER.decode()}")


# ---------------------------------------------------------------- build ----


def cmd_build(args):
    root = args.data_root
    t0 = time.time()
    spine = load_markets(os.path.join(root, MARKETS_REL))
    _, rgs = deltas_footer(os.path.join(root, DELTAS_REL))
    by_id = {m["market_id"].encode(): (i, m) for i, m in enumerate(spine)}
    out_dir = os.path.join(root, SAMPLES_REL)
    tmp_dir = out_dir + ".tmp"
    shutil.rmtree(tmp_dir, ignore_errors=True)
    os.makedirs(tmp_dir)

    order = []  # market indices in the order their blocks start
    stats = {}  # market index -> running stats
    cur = None  # (market index, file handle)
    zero_total = 0
    with open(os.path.join(root, DELTAS_REL), "rb") as fh:
        for g, (n, cols) in enumerate(rgs):
            d = decode_rg(fh, cols, ["market_id", "platform_timestamp_ms", "size"])
            mid, ts, size = d["market_id"], d["platform_timestamp_ms"], d["size"]
            # cut points: positions where market_id differs from previous row
            cuts = [0] + [k for k in range(1, n) if mid[k] is not mid[k - 1] and mid[k] != mid[k - 1]] + [n]
            for a, b in zip(cuts, cuts[1:]):
                key = mid[a]
                if key not in by_id:
                    fatal(f"rg{g}: market_id {key!r} not in markets.parquet")
                i, m = by_id[key]
                if cur is None or cur[0] != i:
                    if i in stats:
                        fatal(f"market {m['market_id']} reappears after another market (non-contiguous block)")
                    if cur is not None:
                        cur[1].close()
                    order.append(i)
                    stats[i] = {"n": 0, "first_ts": ts[a], "last_ts": ts[a], "zeros": 0}
                    cur = (i, open(os.path.join(tmp_dir, sample_name(i, m)), "wb"))
                st = stats[i]
                prev = st["last_ts"]
                for k in range(a, b):
                    t = ts[k]
                    if t < prev:
                        fatal(f"market {m['market_id']}: platform_timestamp_ms decreases ({prev} -> {t})")
                    prev = t
                st["last_ts"] = prev
                seg = size[a:b]
                for x in seg:
                    if not check_size_exact_2dp(x):
                        fatal(f"market {m['market_id']}: size {x!r} not finite / exact 2 dp / in [0, {MAX_SIZE}]")
                z = seg.count(0.0)
                st["zeros"] += z
                zero_total += z
                st["n"] += b - a
                if not LITTLE:
                    seg = array("d", seg)
                    seg.byteswap()
                cur[1].write(seg.tobytes())
            if g % 100 == 0 or g == len(rgs) - 1:
                log(f"rg{g} rows={n} markets_started={len(order)} elapsed={time.time() - t0:.0f}s")
    if cur is not None:
        cur[1].close()

    if order != list(range(len(spine))):
        missing = sorted(set(range(len(spine))) - set(order))
        fatal(f"deltas market blocks are not exactly the markets.parquet order (missing {len(missing)}: {missing[:5]})")

    rows = []
    hashes = set()
    total_values = 0
    lead_max = lag_max = 0
    for i in order:
        m = spine[i]
        st = stats[i]
        name = sample_name(i, m)
        path = os.path.join(tmp_dir, name)
        a = array("d")
        with open(path, "rb") as f:
            a.frombytes(f.read())
        if not LITTLE:
            a.byteswap()
        if len(a) != st["n"]:
            fatal(f"{name}: wrote {len(a)} values, expected {st['n']}")
        if st["first_ts"] < m["open_time_ms"] - SPAN_SLACK_MS or st["last_ts"] > max(m["close_time_ms"], m["resolved_at_ms"]) + SPAN_SLACK_MS:
            fatal(f"{name}: delta timestamps [{st['first_ts']}, {st['last_ts']}] far outside the market window")
        lead_max = max(lead_max, m["open_time_ms"] - st["first_ts"])
        lag_max = max(lag_max, st["last_ts"] - m["resolved_at_ms"])
        cnt = Counter(a)
        top_val, top_n = cnt.most_common(1)[0]
        row = summarize(a, path)
        degenerate(name, row, len(cnt), top_n)
        if row["sha256"] in hashes:
            fatal(f"{name}: duplicate sample payload")
        hashes.add(row["sha256"])
        total_values += len(a)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"{SAMPLES_REL}/{name}",
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(a) * 8,
            "value_count": len(a),
            "market_id": m["market_id"],
            "market_open_time_ms": m["open_time_ms"],
            "market_close_time_ms": m["close_time_ms"],
            "first_platform_timestamp_ms": st["first_ts"],
            "last_platform_timestamp_ms": st["last_ts"],
            "min_value": row["min_value"],
            "max_value": row["max_value"],
            "zero_count": row["zero_count"],
            "distinct_count": len(cnt),
            "top_value": top_val,
            "top_value_share": round(top_n / len(a), 6),
            "sha256": row["sha256"],
        })
    if total_values != EXPECTED_ROWS:
        fatal(f"emitted {total_values} values != {EXPECTED_ROWS} rows")
    med = statistics.median(r["value_count"] for r in rows)
    if med < MIN_VALUES:
        fatal(f"median sample size {med} < {MIN_VALUES}")

    shutil.rmtree(out_dir, ignore_errors=True)
    os.replace(tmp_dir, out_dir)
    idx = os.path.join(root, INDEX_REL)
    os.makedirs(os.path.dirname(idx), exist_ok=True)
    with open(idx + ".tmp", "w") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(idx + ".tmp", idx)
    counts = [r["value_count"] for r in rows]
    print(
        f"build_ok samples={len(rows)} values={total_values} bytes={total_values * 8} "
        f"median_values={med} min_values={min(counts)} max_values={max(counts)} "
        f"zero_share={zero_total / total_values:.5f} max_sample_zero_share={max(r['zero_count'] / r['value_count'] for r in rows):.5f} "
        f"max_top_value_share={max(r['top_value_share'] for r in rows):.5f} "
        f"max_lead_before_open_s={lead_max / 1000:.1f} max_lag_after_resolution_s={lag_max / 1000:.1f} "
        f"elapsed={time.time() - t0:.0f}s"
    )


def summarize(a, path):
    with open(path, "rb") as f:
        sha = hashlib.sha256(f.read()).hexdigest()
    return {"value_count": len(a), "min_value": min(a), "max_value": max(a), "zero_count": a.count(0.0), "sha256": sha}


def degenerate(name, row, distinct, top_n):
    n = row["value_count"]
    if row["max_value"] <= row["min_value"]:
        fatal(f"{name}: constant sample")
    if distinct < MIN_DISTINCT:
        fatal(f"{name}: only {distinct} distinct values")
    if n < MIN_VALUES:
        fatal(f"{name}: {n} values < {MIN_VALUES}")
    if top_n / n >= MAX_SINGLE_VALUE_SHARE:
        fatal(f"{name}: one value fills {top_n / n:.3f} of the sample")


# --------------------------------------------------------------- verify ----


def decimal_2dp(x):
    """Independent exactness check via the shortest round-trip repr."""
    r = repr(x)
    if "e" in r or "n" in r or r.startswith("-"):
        return False
    ip, _, fp = r.partition(".")
    return ip.isdigit() and len(fp) <= 2 and fp.isdigit()


def cmd_verify(args):
    root = args.data_root
    t0 = time.time()
    with open(args.manifest, "rb") as f:
        manifest = tomllib.load(f)
    spine = load_markets(os.path.join(root, MARKETS_REL))
    _, rgs = deltas_footer(os.path.join(root, DELTAS_REL))
    idx_path = os.path.join(root, INDEX_REL)
    with open(idx_path) as f:
        rows = [json.loads(line) for line in f if line.strip()]
    if len(rows) != len(spine):
        fatal(f"index has {len(rows)} rows, markets.parquet {len(spine)}")
    expect_names = [sample_name(i, m) for i, m in enumerate(spine)]
    for r, m, name in zip(rows, spine, expect_names):
        if r["market_id"] != m["market_id"] or r["sample_path"] != f"{SAMPLES_REL}/{name}":
            fatal(f"index row {r['sample_path']} out of markets.parquet order")
    on_disk = sorted(os.listdir(os.path.join(root, SAMPLES_REL)))
    if on_disk != sorted(expect_names):
        fatal(f"stray or missing sample files: {sorted(set(on_disk) ^ set(expect_names))[:5]}")

    # Pass 1: re-derive per-market blocks with itertools.groupby and compare
    # every block's bytes with the written file at the running offset.
    pos = {m["market_id"].encode(): 0 for m in spine}
    paths = {m["market_id"].encode(): os.path.join(root, SAMPLES_REL, name) for m, name in zip(spine, expect_names)}
    seen_order = []
    last_ts = {}
    bad_dp = 0
    with open(os.path.join(root, DELTAS_REL), "rb") as fh:
        for g, (n, cols) in enumerate(rgs):
            d = decode_rg(fh, cols, ["market_id", "platform_timestamp_ms", "size"])
            start = 0
            for key, grp in itertools.groupby(d["market_id"]):
                cnt = sum(1 for _ in grp)
                end = start + cnt
                if key not in pos:
                    fatal(f"rg{g}: unknown market_id {key!r}")
                if not seen_order or seen_order[-1] != key:
                    if key in seen_order:
                        fatal(f"market {key!r} block is not contiguous")
                    seen_order.append(key)
                tseg = d["platform_timestamp_ms"][start:end]
                if key in last_ts and tseg[0] < last_ts[key]:
                    fatal(f"market {key!r}: timestamps decrease across row groups")
                if any(b < a for a, b in zip(tseg, tseg[1:])):
                    fatal(f"market {key!r}: timestamps decrease")
                last_ts[key] = tseg[-1]
                sseg = d["size"][start:end]
                bad_dp += sum(1 for x in sseg if not decimal_2dp(x))
                packed = sseg.tobytes() if LITTLE else _swapped(sseg)
                with open(paths[key], "rb") as sf:
                    sf.seek(pos[key])
                    got = sf.read(len(packed))
                if got != packed:
                    fatal(f"{paths[key]}: bytes differ from re-derived rg{g} block at offset {pos[key]}")
                pos[key] += len(packed)
                start = end
            if start != n:
                fatal(f"rg{g}: groupby covered {start} of {n} rows")
            if g % 100 == 0 or g == len(rgs) - 1:
                log(f"verify rg{g} ok elapsed={time.time() - t0:.0f}s")
    if bad_dp:
        fatal(f"{bad_dp} size values are not non-negative decimals with at most 2 fraction digits")
    if seen_order != [m["market_id"].encode() for m in spine]:
        fatal("re-derived market block order differs from markets.parquet")
    for key, p in paths.items():
        if os.path.getsize(p) != pos[key]:
            fatal(f"{p}: file has {os.path.getsize(p)} bytes, re-derived {pos[key]}")

    # Pass 2: recompute every index field from the stored little-endian bytes.
    hashes = set()
    total_bytes = 0
    total_values = 0
    for r in rows:
        p = os.path.join(root, r["sample_path"])
        with open(p, "rb") as f:
            raw = f.read()
        if len(raw) % 8:
            fatal(f"{p}: size not a multiple of 8")
        a = array("d")
        a.frombytes(raw)
        if not LITTLE:
            a.byteswap()
        cnt = Counter(a)
        top_val, top_n = cnt.most_common(1)[0]
        recomputed = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(raw),
            "value_count": len(a),
            "min_value": min(a),
            "max_value": max(a),
            "zero_count": sum(1 for x in a if x == 0.0),
            "distinct_count": len(cnt),
            "top_value": top_val,
            "top_value_share": round(top_n / len(a), 6),
            "sha256": hashlib.sha256(raw).hexdigest(),
        }
        for k, v in recomputed.items():
            if r.get(k) != v:
                fatal(f"{p}: index field {k}={r.get(k)!r} != recomputed {v!r}")
        if not all(math.isfinite(x) for x in (recomputed["min_value"], recomputed["max_value"])):
            fatal(f"{p}: non-finite values")
        if recomputed["min_value"] < 0:
            fatal(f"{p}: negative size")
        if recomputed["max_value"] <= recomputed["min_value"] or len(cnt) < MIN_DISTINCT:
            fatal(f"{p}: degenerate sample")
        if len(a) < MIN_VALUES:
            fatal(f"{p}: only {len(a)} values")
        if top_n / len(a) >= MAX_SINGLE_VALUE_SHARE:
            fatal(f"{p}: single value share {top_n / len(a):.3f}")
        if r["sha256"] in hashes:
            fatal(f"{p}: duplicate payload")
        hashes.add(r["sha256"])
        total_bytes += len(raw)
        total_values += len(a)
    if total_values != EXPECTED_ROWS:
        fatal(f"total values {total_values} != {EXPECTED_ROWS}")
    med = statistics.median(r["value_count"] for r in rows)
    if med < MIN_VALUES:
        fatal(f"median {med} < {MIN_VALUES}")

    series = [s for s in manifest.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1:
        fatal(f"manifest must declare exactly one series {SERIES_ID}")
    s = series[0]
    if s.get("sample_count") != len(rows) or s.get("total_size_bytes") != total_bytes:
        fatal(f"manifest counts ({s.get('sample_count')}, {s.get('total_size_bytes')}) != realized ({len(rows)}, {total_bytes})")
    if len(manifest["series"]) != 1:
        fatal("manifest declares series this recipe does not emit")
    print(f"verify_ok samples={len(rows)} values={total_values} bytes={total_bytes} median_values={med} elapsed={time.time() - t0:.0f}s")


def _swapped(seg):
    b = array("d", seg)
    b.byteswap()
    return b.tobytes()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["preflight", "build", "verify"])
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest")
    args = ap.parse_args()
    try:
        if args.command == "preflight":
            cmd_preflight(args)
        elif args.command == "build":
            cmd_build(args)
        else:
            if not args.manifest:
                fatal("verify needs --manifest")
            cmd_verify(args)
    except P.ParquetError as exc:
        fatal(f"parquet: {exc}")


if __name__ == "__main__":
    main()
