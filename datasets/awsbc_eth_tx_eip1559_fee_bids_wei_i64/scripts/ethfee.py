"""Ethereum EIP-1559 max_priority_fee_per_gas samples from AWS Public Blockchain Data.

Subcommands (pure standard library; no network access):
  plan        <resources.tsv> <downloads> <date>   print the column-chunk ranges of one date
  check-date  <resources.tsv> <downloads> <date>   decode and validate one downloaded date
  build       --resources --downloads --data-root --index --stats --manifest
  verify      --resources --downloads --data-root --index --stats --manifest

One sample = one daily partition (the 1st of each month): the
max_priority_fee_per_gas of every EIP-1559-style transaction (transaction_type
2, 3 or 4) of that UTC day, in on-chain order (block_number, then
transaction_index), as little-endian int64 wei per gas.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ethpq  # noqa: E402

DATASET_ID = "awsbc_eth_tx_eip1559_fee_bids_wei_i64"
SERIES_ID = "max_priority_fee_per_gas"
COLUMNS = ["block_number", "transaction_index", "transaction_type", "max_fee_per_gas", "max_priority_fee_per_gas"]
KEPT_TYPES = (2, 3, 4)  # EIP-1559 dynamic fee, EIP-4844 blob, EIP-7702 set-code
LEGACY_TYPES = (0, 1)  # legacy and EIP-2930 access-list transactions: no fee bid fields
INT64_MAX = (1 << 63) - 1
LITTLE = sys.byteorder == "little"


class RecipeError(RuntimeError):
    pass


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
    meta = ethpq.read_footer(tail)
    leaves = ethpq.schema_leaves(meta)
    for c in COLUMNS:
        if leaves.get(c) != (ethpq.INT64, 1):
            raise RecipeError(f"{res['date']}: column {c} is {leaves.get(c)}, expected optional INT64")
    if meta[3] != res["num_rows"]:
        raise RecipeError(f"{res['date']}: footer num_rows {meta[3]} != pinned {res['num_rows']}")
    rgs = ethpq.column_chunks(meta, COLUMNS)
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


def decode_date(res, downloads, stats=None):
    """Return per-column row arrays for one date (all row groups, file order).

    Every column is declared optional; a null anywhere in these five columns
    is fatal for the key/type columns and for fee columns of kept types.
    """
    rgs = read_plan(res, downloads)
    cols = {c: array("q") for c in COLUMNS}
    nulls = {c: array("b") for c in COLUMNS}
    page_stats = {}
    for i, (nrows, chunks) in enumerate(rgs):
        for c in COLUMNS:
            info = chunks[c]
            path = os.path.join(downloads, res["date"], chunk_name(i, c))
            with open(path, "rb") as fh:
                buf = fh.read()
            if len(buf) != info["length"]:
                raise RecipeError(f"{path}: {len(buf)} bytes != total_compressed_size {info['length']}")
            defs, vals = ethpq.decode_int64_chunk(buf, info, 1, page_stats)
            if len(defs) != nrows:
                raise RecipeError(f"{path}: {len(defs)} rows != row group rows {nrows}")
            if len(vals) == nrows:
                cols[c].extend(vals)
                nulls[c].extend(bytes(nrows))
            else:  # expand with a 0 placeholder and remember the null
                it = iter(vals)
                cols[c].extend(next(it) if d else 0 for d in defs)
                nulls[c].extend(0 if d else 1 for d in defs)
    if stats is not None:
        stats["page_stats"] = page_stats
    return cols, nulls


def extract(res, downloads):
    """Apply the selection, ordering and validation rules to one date.

    Returns (values: array('q'), stats: dict).
    """
    cols, nulls = decode_date(res, downloads, stats := {})
    n = res["num_rows"]
    for c in COLUMNS:
        if len(cols[c]) != n:
            raise RecipeError(f"{res['date']}: column {c} has {len(cols[c])} rows, expected {n}")
    for c in ("block_number", "transaction_index", "transaction_type"):
        if any(nulls[c]):
            raise RecipeError(f"{res['date']}: null {c}")
    bn, ti, ty = cols["block_number"], cols["transaction_index"], cols["transaction_type"]
    mf, pf = cols["max_fee_per_gas"], cols["max_priority_fee_per_gas"]
    mfn, pfn = nulls["max_fee_per_gas"], nulls["max_priority_fee_per_gas"]

    keys = array("q")
    for b, t in zip(bn, ti):
        if b < 0 or not 0 <= t < (1 << 20):
            raise RecipeError(f"{res['date']}: block {b} / transaction_index {t} out of range")
        keys.append((b << 20) | t)
    inversions = sum(1 for a, b in zip(keys, keys[1:]) if b < a)
    order = sorted(range(n), key=keys.__getitem__)
    type_counts = {}
    legacy_nonzero = 0
    out = array("q")
    zeros = 0
    above_max = 0
    prev = -1
    blocks = 0
    gap_blocks = 0
    cur_block = None
    expect_idx = 0
    for i in order:
        k = keys[i]
        if k == prev:
            raise RecipeError(f"{res['date']}: duplicate (block_number, transaction_index) {bn[i]}/{ti[i]}")
        prev = k
        if bn[i] != cur_block:
            cur_block = bn[i]
            blocks += 1
            if ti[i] != 0:
                gap_blocks += 1
            expect_idx = ti[i] + 1
        else:
            if ti[i] != expect_idx:
                gap_blocks += 1
            expect_idx = ti[i] + 1
        t = ty[i]
        type_counts[t] = type_counts.get(t, 0) + 1
        if t in KEPT_TYPES:
            if pfn[i] or mfn[i]:
                raise RecipeError(f"{res['date']}: null fee bid on a type-{t} transaction")
            p, m = pf[i], mf[i]
            if p < 0 or m < 0:
                raise RecipeError(f"{res['date']}: negative fee bid {p}/{m}")
            if p > m:
                above_max += 1
            if p == 0:
                zeros += 1
            out.append(p)
        elif t in LEGACY_TYPES:
            if not pfn[i] and pf[i] != 0:
                legacy_nonzero += 1
        else:
            raise RecipeError(f"{res['date']}: unexpected transaction_type {t}")
    if gap_blocks:
        raise RecipeError(f"{res['date']}: {gap_blocks} blocks with missing transaction_index values (incomplete day)")
    if above_max:
        raise RecipeError(f"{res['date']}: {above_max} transactions with max_priority_fee_per_gas > max_fee_per_gas")
    if legacy_nonzero:
        raise RecipeError(f"{res['date']}: {legacy_nonzero} legacy transactions carry a non-zero priority fee")
    if len(out) < 1000:
        raise RecipeError(f"{res['date']}: only {len(out)} EIP-1559 transactions")
    distinct = len(set(out))
    if distinct < 100:
        raise RecipeError(f"{res['date']}: degenerate sample, {distinct} distinct values")
    stats.update(
        {
            "date": res["date"],
            "rows": n,
            "kept": len(out),
            "dropped_legacy": sum(v for t, v in type_counts.items() if t in LEGACY_TYPES),
            "type_counts": {str(t): v for t, v in sorted(type_counts.items())},
            "file_order_adjacent_inversions": inversions,
            "blocks": blocks,
            "blocks_with_transaction_index_gaps": gap_blocks,
            "first_block": bn[order[0]],
            "last_block": bn[order[-1]],
            "zero_tips": zeros,
            "distinct_values": distinct,
            "min": min(out),
            "max": max(out),
            "above_1e13": sum(1 for v in out if v > 10**13),
        }
    )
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
    values, stats = extract(res, args.downloads)
    print(
        f"check_date=ok date={res['date']} rows={stats['rows']} kept={stats['kept']} "
        f"distinct={stats['distinct_values']} min={stats['min']} max={stats['max']}"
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
            f"sample {res['date']} rows={stats['rows']} kept={stats['kept']} legacy_dropped={stats['dropped_legacy']} "
            f"types={stats['type_counts']} inversions={stats['file_order_adjacent_inversions']} "
            f"gap_blocks={stats['blocks_with_transaction_index_gaps']} distinct={stats['distinct_values']} "
            f"min={stats['min']} max={stats['max']}",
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
        "legacy_dropped": sum(s["dropped_legacy"] for s in per_date),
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


def cmd_verify(args):
    """Independent re-derivation: tuple sort instead of key-index sort, byte compare."""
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
        cols, nulls = decode_date(res, args.downloads)
        bn, ti, tys = cols["block_number"], cols["transaction_index"], cols["transaction_type"]
        pf, mf = cols["max_priority_fee_per_gas"], cols["max_fee_per_gas"]
        pfn, mfn = nulls["max_priority_fee_per_gas"], nulls["max_fee_per_gas"]
        if any(nulls["block_number"]) or any(nulls["transaction_index"]) or any(nulls["transaction_type"]):
            raise RecipeError(f"{res['date']}: null key or type column")
        order = sorted(range(len(bn)), key=lambda i: (bn[i], ti[i]))
        for a, b in zip(order, order[1:]):
            if bn[a] == bn[b] and ti[a] == ti[b]:
                raise RecipeError(f"{res['date']}: duplicate transaction key")
        expect = array("q")
        for i in order:
            b, t, ty, p, m, pn, mn = bn[i], ti[i], tys[i], pf[i], mf[i], pfn[i], mfn[i]
            if ty in KEPT_TYPES:
                if pn or mn or p < 0 or p > m:
                    raise RecipeError(f"{res['date']}: invalid fee bid in block {b} index {t}")
                expect.append(p)
            elif ty not in LEGACY_TYPES:
                raise RecipeError(f"{res['date']}: unexpected transaction_type {ty}")
            elif not pn and p != 0:
                raise RecipeError(f"{res['date']}: legacy transaction with non-zero priority fee")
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
        if vmin < 0 or vmax > INT64_MAX:
            raise RecipeError(f"{path}: value out of range")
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
    except (RecipeError, ethpq.ParquetError) as exc:
        raise SystemExit(f"ERROR: {exc}")


if __name__ == "__main__":
    main()
