"""Lighter perpetual-futures trade notionals (usdc_amount) from AWS Public Blockchain Data.

Subcommands (pure standard library + the zstd CLI; no network access):
  plan        <resources.tsv> <downloads> <date>   print the column-chunk ranges of one date
  check-date  <resources.tsv> <downloads> <date>   decode and validate one downloaded date
  build       --resources --downloads --data-root --index --stats --manifest
  verify      --resources --downloads --data-root --index --stats --manifest

One sample = one daily partition (the 1st of each month): the usdc_amount
(trade notional in 1e-6 USDC) of every perpetual-futures fill of that UTC day
(market_id < 1000; trade_type trade or liquidation), in native
file order, as little-endian int64.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lighterpq as pq  # noqa: E402

DATASET_ID = "awsbc_lighter_perp_trade_usdc_notional_i64"
SERIES_ID = "usdc_amount"
# Columns fetched per row group. Only usdc_amount is emitted; market_id and
# trade_type select the rows, size and price check usdc_amount == size * price.
COLUMNS = ["usdc_amount", "size", "price", "market_id", "trade_type"]
SCHEMA = {
    "usdc_amount": (pq.INT64, 1),
    "size": (pq.INT64, 1),
    "price": (pq.INT64, 1),
    "market_id": (pq.INT32, 1),
    "trade_type": (pq.BYTE_ARRAY, 1),
}
# Lighter internal market index ranges (observed in this table, 2025-01..2026-12):
#   0..999      perpetual futures (ids 0..234 seen; every id seen in 2026-12 maps
#               to market_type "perp" in the Lighter orderBooks API via
#               public_market_index)
#   1000..2047  short-lived expiring outcome markets (ids 1000-1441 seen in
#               2026-11/12, no longer listed by the API; settled through
#               "market-settlement" rows at price 0/100, where usdc_amount !=
#               size * price) -> dropped
#   2048..4095  spot markets (ETH/USDC, LIT/USDC, ...; since 2026-01) -> dropped
# An id in PERP_GUARD..999 is fatal: it would mean the id layout has changed
# and the perp/outcome boundary must be re-checked.
PERP_MAX_ID = 999
PERP_GUARD = 500
OUTCOME_IDS = range(1000, 2048)
SPOT_IDS = range(2048, 4096)
# Kept: order-book fills (regular trades and liquidation orders filled against
# the book), for which usdc_amount == size * price exactly (checked per row).
KEPT_TYPES = (b"trade", b"liquidation")
# Dropped: auto-deleverage position transfers (price stored as 0, usdc_amount at
# the bankruptcy quote; 0-16 rows/day) and outcome-market settlements.
DROPPED_TYPES = (b"deleverage", b"market-settlement")
LITTLE = sys.byteorder == "little"


class RecipeError(RuntimeError):
    pass


def check_schema(leaves, date):
    for c, want in SCHEMA.items():
        if leaves.get(c) != want:
            raise RecipeError(f"{date}: column {c} is {leaves.get(c)}, expected {want}")


def load_resources(path):
    rows = []
    with open(path) as fh:
        for line in fh:
            if not line.strip() or line.startswith("#"):
                continue
            f = line.rstrip("\n").split("\t")
            rows.append(
                {
                    "date": f[0],
                    "key": f[1],
                    "size": int(f[2]),
                    "etag": f[3],
                    "footer_len": int(f[4]),
                    "footer_sha256": f[5],
                    "num_rows": int(f[6]),
                    "num_row_groups": int(f[7]),
                    "chunk_bytes": int(f[8]),
                }
            )
    return rows


def resource_for(resources, date):
    for r in resources:
        if r["date"] == date:
            return r
    raise RecipeError(f"date {date} not in resources.tsv")


def chunk_name(rg, col):
    return f"rg{rg:02d}.{col}.bin"


def read_plan(res, downloads):
    """Validate the footer of one date and return its column-chunk plan."""
    path = os.path.join(downloads, res["date"], "footer.bin")
    with open(path, "rb") as fh:
        tail = fh.read()
    if len(tail) != res["footer_len"] + 8:
        raise RecipeError(f"{res['date']}: footer.bin has {len(tail)} bytes, expected {res['footer_len'] + 8}")
    if hashlib.sha256(tail).hexdigest() != res["footer_sha256"]:
        raise RecipeError(f"{res['date']}: footer sha256 mismatch")
    meta = pq.read_footer(tail)
    check_schema(pq.schema_leaves(meta), res["date"])
    if meta[3] != res["num_rows"]:
        raise RecipeError(f"{res['date']}: footer num_rows {meta[3]} != pinned {res['num_rows']}")
    rgs = pq.column_chunks(meta, COLUMNS)
    if len(rgs) != res["num_row_groups"]:
        raise RecipeError(f"{res['date']}: {len(rgs)} row groups != pinned {res['num_row_groups']}")
    data_end = res["size"] - 8 - res["footer_len"]
    total = 0
    for nrows, cols in rgs:
        for c in cols.values():
            if c["num_values"] != nrows:
                raise RecipeError(f"{res['date']}: column chunk num_values != row group rows")
            if c["start"] < 4 or c["start"] + c["length"] > data_end:
                raise RecipeError(f"{res['date']}: column chunk outside the data region")
            total += c["length"]
    if total != res["chunk_bytes"]:
        raise RecipeError(f"{res['date']}: chunk bytes {total} != pinned {res['chunk_bytes']}")
    return rgs


def decode_rowgroup(res, downloads, i, nrows, chunks, page_stats=None):
    """Decode the five columns of one row group; any null is fatal."""
    out = {}
    for c in COLUMNS:
        info = chunks[c]
        path = os.path.join(downloads, res["date"], chunk_name(i, c))
        with open(path, "rb") as fh:
            buf = fh.read()
        if len(buf) != info["length"]:
            raise RecipeError(f"{path}: {len(buf)} bytes != total_compressed_size {info['length']}")
        defs, vals = pq.decode_chunk(buf, info, 1, page_stats)
        if len(defs) != nrows:
            raise RecipeError(f"{path}: {len(defs)} rows != row group rows {nrows}")
        if len(vals) != nrows:
            raise RecipeError(f"{res['date']} rg{i}: {nrows - len(vals)} null {c} values (nulls are fatal)")
        out[c] = vals
    return out


def market_class(mid):
    if PERP_GUARD <= mid <= PERP_MAX_ID:
        raise RecipeError(f"market_id {mid} in the unassigned range {PERP_GUARD}..{PERP_MAX_ID}")
    if 0 <= mid <= PERP_MAX_ID:
        return "perp"
    if mid in OUTCOME_IDS:
        return "outcome"
    if mid in SPOT_IDS:
        return "spot"
    raise RecipeError(f"market_id {mid} outside the known perp/outcome/spot ranges")


def extract(res, downloads):
    """Apply the selection and validation rules to one date.

    Returns (values: array('q'), stats: dict).
    """
    rgs = read_plan(res, downloads)
    out = array("q")
    page_stats = {}
    type_counts = {}
    class_counts = {}
    dropped = {"outcome_market": 0, "spot_market": 0, "perp_deleverage": 0, "perp_market_settlement": 0}
    perp_markets = set()
    zeros = 0
    nrows_total = 0
    for i, (nrows, chunks) in enumerate(rgs):
        cols = decode_rowgroup(res, downloads, i, nrows, chunks, page_stats)
        nrows_total += nrows
        u, s, p, m, t = (cols[c] for c in COLUMNS)
        for k in range(nrows):
            tt = t[k]
            type_counts[tt] = type_counts.get(tt, 0) + 1
            cls = market_class(m[k])
            class_counts[cls] = class_counts.get(cls, 0) + 1
            if tt not in KEPT_TYPES and tt not in DROPPED_TYPES:
                raise RecipeError(f"{res['date']}: unknown trade_type {tt!r}")
            if cls == "outcome":
                dropped["outcome_market"] += 1
                continue
            if cls == "spot":
                dropped["spot_market"] += 1
                continue
            if tt == b"deleverage":
                dropped["perp_deleverage"] += 1
                continue
            if tt in DROPPED_TYPES:
                dropped["perp_market_settlement"] += 1
                continue
            v = u[k]
            if s[k] <= 0 or p[k] < 0:
                raise RecipeError(f"{res['date']}: perp fill with size {s[k]} / price {p[k]}")
            if v != s[k] * p[k]:
                raise RecipeError(
                    f"{res['date']}: perp fill usdc_amount {v} != size {s[k]} * price {p[k]} (market {m[k]}, {tt!r})"
                )
            if v == 0:
                zeros += 1
            perp_markets.add(m[k])
            out.append(v)
    if nrows_total != res["num_rows"]:
        raise RecipeError(f"{res['date']}: decoded {nrows_total} rows, pinned {res['num_rows']}")
    if len(out) < 1000:
        raise RecipeError(f"{res['date']}: only {len(out)} perp fills")
    distinct = len(set(out))
    if distinct < 100:
        raise RecipeError(f"{res['date']}: degenerate sample, {distinct} distinct values")
    if zeros:
        raise RecipeError(f"{res['date']}: {zeros} perp fills with usdc_amount 0 (price 0)")
    stats = {
        "date": res["date"],
        "rows": nrows_total,
        "kept": len(out),
        "dropped": dropped,
        "trade_type_counts": {k.decode(): v for k, v in sorted(type_counts.items())},
        "market_class_counts": dict(sorted(class_counts.items())),
        "perp_markets": len(perp_markets),
        "perp_market_id_max": max(perp_markets),
        "distinct_values": distinct,
        "min": min(out),
        "max": max(out),
        "above_2p32": sum(1 for v in out if v >= 1 << 32),
        "page_stats": page_stats,
    }
    return out, stats


def to_bytes(values):
    a = array("q", values)
    if not LITTLE:
        a.byteswap()
    return a.tobytes()


def sample_rel(date):
    return f"samples/{DATASET_ID}/{SERIES_ID}/{date}.bin"


def index_row(date, nbytes, count, vmin, vmax, sha):
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": sample_rel(date),
        "numeric_kind": "int",
        "bit_width": 64,
        "endianness": "little",
        "element_size_bytes": 8,
        "sample_size_bytes": nbytes,
        "value_count": count,
        "role": "primary",
        "natural_record": f"date={date}",
        "min": vmin,
        "max": vmax,
        "sha256": sha,
    }


def manifest_series(manifest_path):
    import tomllib

    with open(manifest_path, "rb") as fh:
        man = tomllib.load(fh)
    for s in man["series"]:
        if s["id"] == SERIES_ID:
            return s
    raise RecipeError("manifest lacks the primary series")


# --------------------------------------------------------------- commands ----


def cmd_plan(args):
    res = resource_for(load_resources(args.resources), args.date)
    for i, (_, chunks) in enumerate(read_plan(res, args.downloads)):
        for c in COLUMNS:
            info = chunks[c]
            print(f"{chunk_name(i, c)}\t{info['start']}\t{info['start'] + info['length'] - 1}\t{info['length']}")


def cmd_check_date(args):
    res = resource_for(load_resources(args.resources), args.date)
    _, stats = extract(res, args.downloads)
    print(
        f"check_date=ok date={res['date']} rows={stats['rows']} kept={stats['kept']} dropped={stats['dropped']} "
        f"types={stats['trade_type_counts']} distinct={stats['distinct_values']} min={stats['min']} max={stats['max']}"
    )


def cmd_build(args):
    resources = load_resources(args.resources)
    out_dir = os.path.join(args.data_root, f"samples/{DATASET_ID}/{SERIES_ID}")
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    keep = {f"{r['date']}.bin" for r in resources}
    for name in os.listdir(out_dir):
        if name not in keep:
            os.remove(os.path.join(out_dir, name))
    rows, per_date = [], []
    for res in resources:
        values, stats = extract(res, args.downloads)
        data = to_bytes(values)
        path = os.path.join(args.data_root, sample_rel(res["date"]))
        with open(path + ".tmp", "wb") as fh:
            fh.write(data)
        os.replace(path + ".tmp", path)
        sha = hashlib.sha256(data).hexdigest()
        rows.append(index_row(res["date"], len(data), len(values), stats["min"], stats["max"], sha))
        per_date.append(stats)
        print(
            f"sample {res['date']} rows={stats['rows']} kept={stats['kept']} dropped={stats['dropped']} "
            f"types={stats['trade_type_counts']} perp_markets={stats['perp_markets']} "
            f"distinct={stats['distinct_values']} min={stats['min']} max={stats['max']} "
            f"above_2p32={stats['above_2p32']}",
            flush=True,
        )
    with open(args.index + ".tmp", "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(args.index + ".tmp", args.index)
    total_vals = sum(r["value_count"] for r in rows)
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    summary = {
        "dataset_id": DATASET_ID,
        "samples": len(rows),
        "values": total_vals,
        "bytes": total_bytes,
        "rows_scanned": sum(s["rows"] for s in per_date),
        "per_date": per_date,
    }
    with open(args.stats, "w") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    ms = manifest_series(args.manifest)
    print(f"build_summary samples={len(rows)} values={total_vals} bytes={total_bytes}")
    if ms["sample_count"] != len(rows) or ms["total_size_bytes"] != total_bytes:
        print(
            f"WARNING manifest sample_count/total_size_bytes ({ms['sample_count']}/{ms['total_size_bytes']}) "
            f"differ from realized ({len(rows)}/{total_bytes})"
        )


def rederive(res, downloads):
    """Independent re-derivation for verify: column-wise filter masks per row group."""
    rgs = read_plan(res, downloads)
    expect = array("q")
    for i, (nrows, chunks) in enumerate(rgs):
        cols = decode_rowgroup(res, downloads, i, nrows, chunks)
        u, s, p, m, t = (cols[c] for c in COLUMNS)
        bad_type = set(t) - set(KEPT_TYPES) - set(DROPPED_TYPES)
        if bad_type:
            raise RecipeError(f"{res['date']}: unknown trade_type {sorted(bad_type)}")
        bad_mid = [x for x in set(m) if not (0 <= x < 500 or 1000 <= x < 4096)]
        if bad_mid:
            raise RecipeError(f"{res['date']}: market_id outside 0..499 / 1000..4095: {sorted(bad_mid)[:5]}")
        keep = [mm < 1000 and tt in KEPT_TYPES for mm, tt in zip(m, t)]
        kept = [x for x, k in zip(u, keep) if k]
        prod = [a * b for a, b, k in zip(s, p, keep) if k]
        if kept != prod:
            raise RecipeError(f"{res['date']} rg{i}: usdc_amount != size * price on a kept row")
        if any(a <= 0 for a, k in zip(s, keep) if k):
            raise RecipeError(f"{res['date']} rg{i}: non-positive size on a kept row")
        expect.extend(kept)
    return expect


def cmd_verify(args):
    resources = load_resources(args.resources)
    with open(args.index) as fh:
        idx = [json.loads(line) for line in fh if line.strip()]
    if [r["sample_path"] for r in idx] != [sample_rel(r["date"]) for r in resources]:
        raise RecipeError("index rows do not match resources.tsv dates")
    out_dir = os.path.join(args.data_root, f"samples/{DATASET_ID}/{SERIES_ID}")
    extra = set(os.listdir(out_dir)) - {f"{r['date']}.bin" for r in resources}
    if extra:
        raise RecipeError(f"stray files in sample dir: {sorted(extra)[:5]}")
    total_vals = total_bytes = 0
    counts = []
    for res, row in zip(resources, idx):
        expect = rederive(res, args.downloads)
        path = os.path.join(args.data_root, row["sample_path"])
        with open(path, "rb") as fh:
            data = fh.read()
        if data != to_bytes(expect):
            raise RecipeError(f"{path}: bytes differ from re-derived values")
        stored = array("q")
        stored.frombytes(data)
        if not LITTLE:
            stored.byteswap()
        vmin, vmax = min(stored), max(stored)
        checks = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "numeric_kind": "int",
            "bit_width": 64,
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(data),
            "value_count": len(stored),
            "min": vmin,
            "max": vmax,
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        for k, v in checks.items():
            if row.get(k) != v:
                raise RecipeError(f"{path}: index field {k}={row.get(k)!r} != {v!r}")
        distinct = len(set(stored))
        if vmin == vmax or distinct < 100 or len(stored) < 1000:
            raise RecipeError(f"{path}: degenerate sample ({len(stored)} values, {distinct} distinct)")
        if vmin <= 0:
            raise RecipeError(f"{path}: non-positive notional {vmin}")
        total_vals += len(stored)
        total_bytes += len(data)
        counts.append(len(stored))
        print(f"verified {res['date']} values={len(stored)} distinct={distinct} min={vmin} max={vmax}", flush=True)
    ms = manifest_series(args.manifest)
    if ms["sample_count"] != len(idx) or ms["total_size_bytes"] != total_bytes:
        raise RecipeError(
            f"manifest sample_count/total_size_bytes {ms['sample_count']}/{ms['total_size_bytes']} "
            f"!= realized {len(idx)}/{total_bytes}"
        )
    if total_bytes > 1_000_000_000:
        raise RecipeError("primary output exceeds 1,000,000,000 bytes")
    counts.sort()
    median = counts[len(counts) // 2]
    if total_vals < 10_000 or median < 1000:
        raise RecipeError("below acceptance floor")
    print(f"verify_summary samples={len(idx)} values={total_vals} bytes={total_bytes} median_values={median}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("plan", "check-date"):
        p = sub.add_parser(name)
        p.add_argument("resources")
        p.add_argument("downloads")
        p.add_argument("date")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        for opt in ("--resources", "--downloads", "--data-root", "--index", "--stats", "--manifest"):
            p.add_argument(opt, required=True)
    args = ap.parse_args()
    try:
        {"plan": cmd_plan, "check-date": cmd_check_date, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)
    except (RecipeError, pq.ParquetError) as exc:
        raise SystemExit(f"ERROR: {exc}")


if __name__ == "__main__":
    main()
