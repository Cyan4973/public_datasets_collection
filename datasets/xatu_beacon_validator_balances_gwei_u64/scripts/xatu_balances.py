#!/usr/bin/env python3
"""Xatu canonical_beacon_validators -> per-epoch validator balance vectors (<u8, gwei).

Subcommands
  plan      parse a footer file, print the target epoch / row groups / byte ranges (JSON)
  check     decode one downloaded column chunk and compare it with the footer metadata
  build     decode every pinned month, filter, sort, write samples + index + stats
  verify    independently re-derive every sample and check index, manifest and stats

Selection rule (identical for every month):
  file    = <YYYY>/<M>/1/0.parquet (hour 00 UTC of the 1st of the month)
  epoch   = the smallest epoch in the file (row-group epoch statistics), i.e. the first
            epoch whose start time falls in 00:00-00:59 UTC on the 1st
  groups  = every row group whose epoch [min, max] statistics contain that epoch
  rows    = rows with epoch == target; their validator indices must be unique and
            contiguous 0..N-1 (the complete validator registry at that epoch)
  kept    = rows whose balance is non-NULL and non-zero (NULL = exited/withdrawn in the
            exports up to 2026-06, explicit 0 = the same state in exports from 2026-07)
  output  = kept balances sorted by validator index, raw little-endian uint64 gwei
"""

from __future__ import annotations

import argparse
import array
import hashlib
import json
import os
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import xpq  # noqa: E402

DATASET_ID = "xatu_beacon_validator_balances_gwei_u64"
SERIES_ID = "balance_gwei_u64"
COLUMNS = ("epoch", "index", "balance")
EXPECTED = {  # column -> (physical type, max_def, converted type UINT_32/UINT_64)
    "epoch": (1, 0, 13),
    "index": (1, 0, 13),
    "balance": (2, 1, 14),
}
MONTHS_FIELDS = (
    "month", "path", "size", "etag", "last_modified", "footer_bytes", "footer_sha256",
    "n_row_groups", "file_rows", "target_epoch", "row_groups", "chunk_bytes",
)
SINCE = "2021-01"


def load_months(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if not line.strip() or line.startswith("#"):
                continue
            f = line.rstrip("\n").split("\t")
            if len(f) != len(MONTHS_FIELDS):
                raise SystemExit(f"months.tsv: bad line {line!r}")
            r = dict(zip(MONTHS_FIELDS, f))
            for k in ("size", "footer_bytes", "n_row_groups", "file_rows", "target_epoch", "chunk_bytes"):
                r[k] = int(r[k])
            r["row_groups"] = [int(x) for x in r["row_groups"].split(",")]
            rows.append(r)
    return rows


def check_schema(meta):
    leaves = xpq.schema_leaves(meta)
    for c, (t, d, conv) in EXPECTED.items():
        leaf = leaves.get(c)
        if leaf is None or (leaf["type"], leaf["max_def"], leaf["max_rep"], leaf["converted"]) != (t, d, 0, conv):
            raise SystemExit(f"unexpected schema for column {c}: {leaf}")
    return leaves


def plan_from_footer(footer: bytes, file_size: int):
    meta = xpq.read_footer(footer)
    if len(footer) != xpq.footer_length(footer[-8:]) + 8:
        raise SystemExit("footer file is not exactly FileMetaData + 8 bytes")
    leaves = check_schema(meta)
    rgs = xpq.row_groups(meta)
    if sum(rg["num_rows"] for rg in rgs) != meta[3]:
        raise SystemExit("row-group row counts do not add up to file rows")
    for rg in rgs:
        for c in COLUMNS:
            col = rg["columns"][c]
            if col["codec"] not in (0, 6) or col["min"] is None or col["max"] is None:
                raise SystemExit(f"column {c}: codec {col['codec']} or missing statistics")
            if col["end"] > file_size - len(footer):
                raise SystemExit(f"column {c} chunk lies outside the data region")
    target = min(rg["columns"]["epoch"]["min"] for rg in rgs)
    sel = [i for i, rg in enumerate(rgs) if rg["columns"]["epoch"]["min"] <= target <= rg["columns"]["epoch"]["max"]]
    ranges = []
    for i in sel:
        for c in COLUMNS:
            col = rgs[i]["columns"][c]
            ranges.append({"rg": i, "column": c, "start": col["start"], "end": col["end"]})
    return {
        "meta": meta,
        "leaves": leaves,
        "rgs": rgs,
        "target_epoch": target,
        "row_groups": sel,
        "ranges": ranges,
        "file_rows": meta[3],
        "n_row_groups": len(rgs),
        "chunk_bytes": sum(r["end"] - r["start"] for r in ranges),
        "epoch_min_max": [(rg["columns"]["epoch"]["min"], rg["columns"]["epoch"]["max"]) for rg in rgs],
    }


def chunk_path(month_dir, rg, column):
    return os.path.join(month_dir, f"rg{rg:02d}_{column}.bin")


def decode_column(month_dir, plan, rg, column, stats=None):
    col = plan["rgs"][rg]["columns"][column]
    with open(chunk_path(month_dir, rg, column), "rb") as fh:
        buf = fh.read()
    defs, vals = xpq.decode_chunk(buf, col["start"], col, plan["leaves"][column], stats)
    arr = array.array("I" if col["type"] == 1 else "Q")
    if arr.itemsize != xpq.FIXED_WIDTH[col["type"]]:
        raise SystemExit("platform array item size mismatch")
    arr.frombytes(vals)
    if sys.byteorder != "little":
        arr.byteswap()
    return defs, arr


def check_chunk(month_dir, plan, rg, column):
    """Semantic validation of one downloaded chunk against the footer (used by download.sh)."""
    col = plan["rgs"][rg]["columns"][column]
    nrows = plan["rgs"][rg]["num_rows"]
    defs, arr = decode_column(month_dir, plan, rg, column)
    if len(defs) != nrows or col["num_values"] != nrows:
        raise SystemExit(f"rg{rg} {column}: {len(defs)} rows decoded, footer says {nrows}")
    nulls = len(defs) - len(arr)
    if col["null_count"] is not None and nulls != col["null_count"]:
        raise SystemExit(f"rg{rg} {column}: {nulls} nulls decoded, footer says {col['null_count']}")
    if len(arr) and (min(arr) != col["min"] or max(arr) != col["max"]):
        raise SystemExit(f"rg{rg} {column}: decoded min/max {min(arr)}/{max(arr)} != stats {col['min']}/{col['max']}")
    return nrows, nulls


def read_footer_file(month_dir):
    with open(os.path.join(month_dir, "footer.bin"), "rb") as fh:
        return fh.read()


def check_month_pin(m, plan, footer):
    if hashlib.sha256(footer).hexdigest() != m["footer_sha256"] or len(footer) != m["footer_bytes"]:
        raise SystemExit(f"{m['month']}: footer differs from the pinned sha256/length")
    got = (plan["target_epoch"], plan["row_groups"], plan["file_rows"], plan["n_row_groups"], plan["chunk_bytes"])
    want = (m["target_epoch"], m["row_groups"], m["file_rows"], m["n_row_groups"], m["chunk_bytes"])
    if got != want:
        raise SystemExit(f"{m['month']}: plan {got} != pinned {want}")


# ------------------------------------------------------------------ build --


def extract_month(month_dir, plan, page_stats):
    """Fast path: (sorted balance array, counts dict)."""
    target = plan["target_epoch"]
    idx_all = array.array("I")
    bal_all = []  # list of (index, balance) for non-null rows of the target epoch
    epoch_rows = 0
    nulls = zeros = 0
    for rg in plan["row_groups"]:
        _, ep = decode_column(month_dir, plan, rg, "epoch", page_stats)
        _, ix = decode_column(month_dir, plan, rg, "index", page_stats)
        defs, bal = decode_column(month_dir, plan, rg, "balance", page_stats)
        n = plan["rgs"][rg]["num_rows"]
        if not (len(ep) == len(ix) == len(defs) == n):
            raise SystemExit("column row counts disagree inside a row group")
        is_t = bytes(1 if e == target else 0 for e in ep)
        idx_all.extend(i for i, t in zip(ix, is_t) if t)
        epoch_rows += is_t.count(1)
        # non-null rows, in row order, aligned with bal
        nn_t = [t for t, d in zip(is_t, defs) if d]
        nn_ix = [i for i, d in zip(ix, defs) if d]
        if len(nn_t) != len(bal):
            raise SystemExit("non-null row count does not match decoded balances")
        nulls += sum(1 for t, d in zip(is_t, defs) if t and not d)
        for t, i, b in zip(nn_t, nn_ix, bal):
            if t:
                if b == 0:
                    zeros += 1
                else:
                    bal_all.append((i, b))
    n = len(idx_all)
    if n == 0:
        raise SystemExit("target epoch has no rows")
    if len(set(idx_all)) != n:
        raise SystemExit(f"duplicate validator indices in target epoch ({n - len(set(idx_all))})")
    if min(idx_all) != 0 or max(idx_all) != n - 1:
        raise SystemExit(f"validator indices are not contiguous 0..{n - 1}: min {min(idx_all)} max {max(idx_all)}")
    bal_all.sort()
    out = array.array("Q", (b for _, b in bal_all))
    counts = {
        "epoch_rows": n,
        "null_balance": nulls,
        "zero_balance": zeros,
        "kept": len(out),
    }
    if counts["kept"] + nulls + zeros != n:
        raise SystemExit("row accounting mismatch")
    return out, counts


def sample_rel(m):
    return f"samples/{DATASET_ID}/{SERIES_ID}/{m['month']}_epoch{m['target_epoch']}.bin"


def series_stats(arr):
    vals = sorted(arr)
    n = len(vals)
    return {
        "min": vals[0],
        "max": vals[-1],
        "median": vals[n // 2],
        "distinct": len(set(vals)),
        "top_value_fraction": max_fraction(vals),
        "max_bit_length": vals[-1].bit_length(),
    }


def max_fraction(sorted_vals):
    best = run = 1
    for a, b in zip(sorted_vals, sorted_vals[1:]):
        run = run + 1 if a == b else 1
        best = max(best, run)
    return best / len(sorted_vals)


def to_le_bytes(arr):
    a = array.array("Q", arr)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def cmd_build(args):
    months = load_months(args.months)
    if months[0]["month"] != SINCE:
        raise SystemExit("months.tsv must start at " + SINCE)
    out_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    expected_files = {os.path.basename(sample_rel(m)) for m in months}
    for name in os.listdir(out_dir):
        if name not in expected_files:
            os.remove(os.path.join(out_dir, name))
    rows, per_month = [], []
    page_stats = {}
    total_bytes = total_values = 0
    for m in months:
        month_dir = os.path.join(args.downloads, m["month"])
        footer = read_footer_file(month_dir)
        plan = plan_from_footer(footer, m["size"])
        check_month_pin(m, plan, footer)
        arr, counts = extract_month(month_dir, plan, page_stats)
        data = to_le_bytes(arr)
        rel = sample_rel(m)
        tmp = os.path.join(args.data_root, rel + ".part")
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, os.path.join(args.data_root, rel))
        st = series_stats(arr)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 64,
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(data),
            "value_count": len(arr),
            "month": m["month"],
            "epoch": m["target_epoch"],
            "source_url": f"https://data.ethpandaops.io/xatu/mainnet/databases/default/canonical_beacon_validators/{m['path']}.parquet",
            "sha256": hashlib.sha256(data).hexdigest(),
            "min": st["min"],
            "max": st["max"],
        })
        per_month.append({"month": m["month"], "epoch": m["target_epoch"], **counts, **st})
        total_bytes += len(data)
        total_values += len(arr)
        print(
            f"{m['month']} epoch={m['target_epoch']} rows={counts['epoch_rows']} null={counts['null_balance']} "
            f"zero={counts['zero_balance']} kept={counts['kept']} distinct={st['distinct']} "
            f"median={st['median']} max={st['max']} top_frac={st['top_value_fraction']:.4f}",
            flush=True,
        )
    with open(args.index + ".part", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(args.index + ".part", args.index)
    agg = hashlib.sha256()
    for r in rows:
        agg.update(bytes.fromhex(r["sha256"]))
    summary = {
        "dataset_id": DATASET_ID,
        "samples": len(rows),
        "total_values": total_values,
        "total_bytes": total_bytes,
        "median_values": sorted(r["value_count"] for r in rows)[len(rows) // 2],
        "aggregate_sha256_of_sample_sha256s": agg.hexdigest(),
        "null_balance_total": sum(p["null_balance"] for p in per_month),
        "zero_balance_total": sum(p["zero_balance"] for p in per_month),
        "page_kinds": page_stats,
        "months": per_month,
    }
    with open(args.stats, "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    print(json.dumps({k: v for k, v in summary.items() if k != "months"}, sort_keys=True))


# ----------------------------------------------------------------- verify --


def rederive_month(month_dir, plan):
    """Independent slow path: explicit per-row loop with a dict keyed by validator index."""
    target = plan["target_epoch"]
    by_index = {}
    for rg in plan["row_groups"]:
        _, ep = decode_column(month_dir, plan, rg, "epoch")
        _, ix = decode_column(month_dir, plan, rg, "index")
        defs, bal = decode_column(month_dir, plan, rg, "balance")
        j = 0
        for r in range(len(defs)):
            b = None
            if defs[r]:
                b = bal[j]
                j += 1
            if ep[r] != target:
                continue
            if ix[r] in by_index:
                raise SystemExit(f"duplicate validator index {ix[r]}")
            by_index[ix[r]] = b
        if j != len(bal):
            raise SystemExit("balance values not fully consumed")
    n = len(by_index)
    for k in range(n):
        if k not in by_index:
            raise SystemExit(f"validator index {k} missing from target epoch")
    kept = [by_index[k] for k in range(n) if by_index[k]]  # None and 0 dropped alike
    nulls = sum(1 for v in by_index.values() if v is None)
    zeros = sum(1 for v in by_index.values() if v == 0)
    return kept, n, nulls, zeros


def cmd_verify(args):
    months = load_months(args.months)
    with open(args.manifest, "rb") as fh:
        manifest = tomllib.load(fh)
    with open(args.index, encoding="utf-8") as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
    with open(args.stats, encoding="utf-8") as fh:
        stats = json.load(fh)
    if len(rows) != len(months):
        raise SystemExit(f"index has {len(rows)} rows, months.tsv has {len(months)}")
    by_month = {p["month"]: p for p in stats["months"]}
    total_bytes = total_values = 0
    prev_n = 0
    for m, r in zip(months, rows):
        rel = sample_rel(m)
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("sample_path", rel),
                     ("numeric_kind", "uint"), ("bit_width", 64), ("endianness", "little"),
                     ("element_size_bytes", 8)):
            if r.get(k) != v:
                raise SystemExit(f"{m['month']}: index field {k}={r.get(k)!r}, expected {v!r}")
        month_dir = os.path.join(args.downloads, m["month"])
        footer = read_footer_file(month_dir)
        plan = plan_from_footer(footer, m["size"])
        check_month_pin(m, plan, footer)
        kept, n, nulls, zeros = rederive_month(month_dir, plan)
        with open(os.path.join(args.data_root, rel), "rb") as fh:
            data = fh.read()
        if data != to_le_bytes(kept):
            raise SystemExit(f"{m['month']}: sample bytes differ from the independent re-derivation")
        if r["sample_size_bytes"] != len(data) or r["value_count"] != len(kept) or len(data) != 8 * len(kept):
            raise SystemExit(f"{m['month']}: index size/count mismatch")
        if r["sha256"] != hashlib.sha256(data).hexdigest():
            raise SystemExit(f"{m['month']}: index sha256 mismatch")
        p = by_month[m["month"]]
        if (p["epoch_rows"], p["null_balance"], p["zero_balance"], p["kept"]) != (n, nulls, zeros, len(kept)):
            raise SystemExit(f"{m['month']}: stats counts differ from re-derivation")
        # degeneracy / plausibility checks
        if len(kept) < 1000:
            raise SystemExit(f"{m['month']}: only {len(kept)} values")
        mn, mx = min(kept), max(kept)
        if r["min"] != mn or r["max"] != mx:
            raise SystemExit(f"{m['month']}: index min/max mismatch")
        distinct = len(set(kept))
        if distinct < len(kept) // 20:
            raise SystemExit(f"{m['month']}: only {distinct} distinct values for {len(kept)}")
        top = max_fraction(sorted(kept))
        if top >= 0.8:
            raise SystemExit(f"{m['month']}: one value fills {top:.2%}")
        med = sorted(kept)[len(kept) // 2]
        if not (31_000_000_000 <= med <= 2_048_000_000_000):
            raise SystemExit(f"{m['month']}: implausible median balance {med} gwei")
        if mx.bit_length() <= 32:
            raise SystemExit(f"{m['month']}: values fit in 32 bits; not a genuine 64-bit series")
        if n < prev_n:
            raise SystemExit(f"{m['month']}: validator registry shrank ({n} < {prev_n})")
        prev_n = n
        total_bytes += len(data)
        total_values += len(kept)
        print(f"ok {m['month']} epoch={m['target_epoch']} registry={n} null={nulls} zero={zeros} kept={len(kept)} distinct={distinct} top={top:.4f}", flush=True)
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        raise SystemExit("manifest must declare exactly the one primary series")
    s = series[0]
    if (s["sample_count"], s["total_size_bytes"]) != (len(rows), total_bytes):
        raise SystemExit(
            f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
            f"!= realized {len(rows)}/{total_bytes}"
        )
    for k in ("role", "representation_class", "natural_record_kind", "source_format", "source_field"):
        if not s.get(k):
            raise SystemExit(f"manifest series lacks {k}")
    if total_bytes > 1_000_000_000:
        raise SystemExit("primary output exceeds 1 GB")
    print(f"verify ok samples={len(rows)} values={total_values} bytes={total_bytes}")


# ------------------------------------------------------------------- main --


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("footer")
    p.add_argument("size", type=int)
    c = sub.add_parser("check")
    c.add_argument("--months", required=True)
    c.add_argument("--month", required=True)
    c.add_argument("--month-dir", required=True)
    for name in ("build", "verify"):
        b = sub.add_parser(name)
        b.add_argument("--months", required=True)
        b.add_argument("--downloads", required=True)
        b.add_argument("--data-root", required=True)
        b.add_argument("--index", required=True)
        b.add_argument("--stats", required=True)
        b.add_argument("--manifest", required=True)
    args = ap.parse_args()
    if args.cmd == "plan":
        with open(args.footer, "rb") as fh:
            footer = fh.read()
        if xpq.read_footer(footer)[3] == 0:
            print(json.dumps({"empty": True}))
            return
        plan = plan_from_footer(footer, args.size)
        print(json.dumps({
            "target_epoch": plan["target_epoch"],
            "row_groups": plan["row_groups"],
            "file_rows": plan["file_rows"],
            "n_row_groups": plan["n_row_groups"],
            "chunk_bytes": plan["chunk_bytes"],
            "ranges": plan["ranges"],
        }))
    elif args.cmd == "check":
        m = [x for x in load_months(args.months) if x["month"] == args.month]
        if len(m) != 1:
            raise SystemExit(f"month {args.month} not pinned")
        footer = read_footer_file(args.month_dir)
        plan = plan_from_footer(footer, m[0]["size"])
        check_month_pin(m[0], plan, footer)
        for r in plan["ranges"]:
            nrows, nulls = check_chunk(args.month_dir, plan, r["rg"], r["column"])
        print(f"chunk_validation=ok month={args.month} epoch={plan['target_epoch']} row_groups={plan['row_groups']}")
    elif args.cmd == "build":
        cmd_build(args)
    else:
        cmd_verify(args)


if __name__ == "__main__":
    main()
