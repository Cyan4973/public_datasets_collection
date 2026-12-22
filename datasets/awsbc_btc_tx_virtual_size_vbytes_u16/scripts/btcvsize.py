"""Bitcoin per-transaction virtual size (vbytes) samples from AWS Public Blockchain Data.

Subcommands (pure standard library; no network access):
  plan        <resources.tsv> <downloads> <date>   print the column-chunk ranges of one date
  check-date  <resources.tsv> <downloads> <date>   decode and validate one downloaded date
  build       --resources --downloads --data-root --index --stats --manifest
  verify      --resources --downloads --data-root --index --stats --manifest

One sample = one daily partition (every third UTC day of 2025): the
virtual_size of every transaction of that day's blocks, coinbase included, in
on-chain (block_number, index) order, as little-endian uint16 vbytes.
Transactions with virtual_size > 65535 are dropped and counted (never clipped).

The upstream partition files come in two layouts (most fully Spark-shuffled,
some block-contiguous with blocks permuted), so every day is re-sorted to
on-chain order. block_number and index are decoded to validate that every block
of the day is complete (indices exactly 0..n-1) and to define that order; the
file-order adjacent inversion count is recorded as a diagnostic only. They are
not emitted.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import btcpq  # noqa: E402

DATASET_ID = "awsbc_btc_tx_virtual_size_vbytes_u16"
SERIES_ID = "virtual_size"
COLUMNS = ["block_number", "index", "virtual_size"]
U16_MAX = 65535
MIN_VSIZE = 60  # no valid Bitcoin transaction is smaller than ~60 vbytes
MAX_NULL_FRACTION = 0.001  # null virtual_size rows are dropped+counted; more than 0.1% is fatal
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
    meta = btcpq.read_footer(tail)
    leaves = btcpq.schema_leaves(meta)
    for c in COLUMNS:
        if leaves.get(c) != (btcpq.INT64, 1):
            raise RecipeError(f"{res['date']}: column {c} is {leaves.get(c)}, expected optional INT64")
    if meta[3] != res["num_rows"]:
        raise RecipeError(f"{res['date']}: footer num_rows {meta[3]} != pinned {res['num_rows']}")
    rgs = btcpq.column_chunks(meta, COLUMNS)
    if len(rgs) != res["num_row_groups"]:
        raise RecipeError(f"{res['date']}: {len(rgs)} row groups != pinned {res['num_row_groups']}")
    if sum(n for n, _ in rgs) != res["num_rows"]:
        raise RecipeError(f"{res['date']}: row-group rows do not add up to num_rows")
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


def decode_date(res, downloads, page_stats=None):
    """Return ({column: values with 0 placeholders}, {column: null flags}) in file order.

    Each decoded chunk is cross-checked against the footer column statistics
    (min, max, null_count) when the writer recorded them.
    """
    rgs = read_plan(res, downloads)
    cols = {c: array("q") for c in COLUMNS}
    nulls = {c: bytearray() for c in COLUMNS}
    for i, (nrows, chunks) in enumerate(rgs):
        for c in COLUMNS:
            info = chunks[c]
            path = os.path.join(downloads, res["date"], chunk_name(i, c))
            with open(path, "rb") as fh:
                buf = fh.read()
            if len(buf) != info["length"]:
                raise RecipeError(f"{path}: {len(buf)} bytes != total_compressed_size {info['length']}")
            defs, vals = btcpq.decode_int64_chunk(buf, info, 1, page_stats)
            if len(defs) != nrows:
                raise RecipeError(f"{path}: {len(defs)} rows != row group rows {nrows}")
            nnull = nrows - len(vals)
            if info["stats_null_count"] is not None and info["stats_null_count"] != nnull:
                raise RecipeError(f"{path}: {nnull} nulls != footer null_count {info['stats_null_count']}")
            if vals:
                if info["stats_min"] is not None and min(vals) != info["stats_min"]:
                    raise RecipeError(f"{path}: decoded min {min(vals)} != footer statistics {info['stats_min']}")
                if info["stats_max"] is not None and max(vals) != info["stats_max"]:
                    raise RecipeError(f"{path}: decoded max {max(vals)} != footer statistics {info['stats_max']}")
            if nnull == 0:
                cols[c].extend(vals)
                nulls[c].extend(bytes(nrows))
            else:
                it = iter(vals)
                cols[c].extend(next(it) if d else 0 for d in defs)
                nulls[c].extend(0 if d else 1 for d in defs)
    return cols, nulls


def check_blocks(date, bn, ix):
    """Every block of the day must be complete: transaction indices exactly 0..n-1."""
    per_block = {}
    for b, t in zip(bn, ix):
        if b < 0 or t < 0:
            raise RecipeError(f"{date}: negative block_number/index {b}/{t}")
        s = per_block.get(b)
        if s is None:
            per_block[b] = s = [0, 0, 0]  # count, sum, max
        s[0] += 1
        s[1] += t
        if t > s[2]:
            s[2] = t
    seen = set()
    for b, t in zip(bn, ix):
        k = (b << 24) | t
        if k in seen:
            raise RecipeError(f"{date}: duplicate transaction (block {b}, index {t})")
        seen.add(k)
    for b, (n, sm, mx) in per_block.items():
        if mx != n - 1 or sm != n * (n - 1) // 2:
            raise RecipeError(f"{date}: block {b} incomplete ({n} rows, max index {mx})")
    lo, hi = min(per_block), max(per_block)
    return {
        "blocks": len(per_block),
        "first_block": lo,
        "last_block": hi,
        "missing_block_numbers_in_range": (hi - lo + 1) - len(per_block),
    }


def extract(res, downloads):
    """Apply the selection and validation rules to one date: (array('H'), stats)."""
    page_stats = {}
    cols, nulls = decode_date(res, downloads, page_stats)
    n = res["num_rows"]
    for c in COLUMNS:
        if len(cols[c]) != n:
            raise RecipeError(f"{res['date']}: column {c} has {len(cols[c])} rows, expected {n}")
    for c in ("block_number", "index"):
        if any(nulls[c]):
            raise RecipeError(f"{res['date']}: null {c}")
    bn, ix, vs, vn = cols["block_number"], cols["index"], cols["virtual_size"], nulls["virtual_size"]
    stats = check_blocks(res["date"], bn, ix)
    if max(ix) >= 1 << 24:
        raise RecipeError(f"{res['date']}: transaction index >= 2^24")
    keys = [(b << 24) | t for b, t in zip(bn, ix)]
    inversions = sum(1 for a, b in zip(keys, keys[1:]) if b < a)  # diagnostic only
    order = sorted(range(n), key=keys.__getitem__)  # on-chain (block_number, index) order
    out = array("H")
    null_rows = 0
    over = 0
    over_max = 0
    for k in order:
        v, isnull = vs[k], vn[k]
        if isnull:
            null_rows += 1
            continue
        if v < MIN_VSIZE:
            raise RecipeError(f"{res['date']}: implausible virtual_size {v} < {MIN_VSIZE}")
        if v > U16_MAX:
            over += 1
            if v > over_max:
                over_max = v
            continue
        out.append(v)
    if null_rows > MAX_NULL_FRACTION * n:
        raise RecipeError(f"{res['date']}: {null_rows} null virtual_size rows (> {MAX_NULL_FRACTION:.1%})")
    if len(out) < 1000:
        raise RecipeError(f"{res['date']}: only {len(out)} transactions kept")
    distinct = len(set(out))
    if distinct < 100:
        raise RecipeError(f"{res['date']}: degenerate sample, {distinct} distinct values")
    stats.update(
        {
            "date": res["date"],
            "rows": n,
            "kept": len(out),
            "dropped_null_virtual_size": null_rows,
            "dropped_above_65535": over,
            "max_dropped_virtual_size": over_max,
            "file_order_adjacent_inversions": inversions,
            "distinct_values": distinct,
            "min": min(out),
            "max": max(out),
            "above_255": sum(1 for v in out if v > 255),
            "above_1023": sum(1 for v in out if v > 1023),
            "page_stats": page_stats,
        }
    )
    return out, stats


def to_bytes(values):
    a = array("H", values)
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
        "numeric_kind": "uint",
        "bit_width": 16,
        "endianness": "little",
        "element_size_bytes": 2,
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
        f"check_date=ok date={res['date']} rows={stats['rows']} kept={stats['kept']} blocks={stats['blocks']} "
        f"dropped_gt65535={stats['dropped_above_65535']} nulls={stats['dropped_null_virtual_size']} "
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
            f"sample {res['date']} rows={stats['rows']} kept={stats['kept']} blocks={stats['blocks']} "
            f"missing_blocks_in_range={stats['missing_block_numbers_in_range']} "
            f"dropped_gt65535={stats['dropped_above_65535']} nulls={stats['dropped_null_virtual_size']} "
            f"inversions={stats['file_order_adjacent_inversions']} distinct={stats['distinct_values']} "
            f"min={stats['min']} max={stats['max']} gt255={stats['above_255'] / stats['kept']:.3f}",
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
        "dropped_above_65535": sum(s["dropped_above_65535"] for s in per_date),
        "dropped_null_virtual_size": sum(s["dropped_null_virtual_size"] for s in per_date),
        "per_date": per_date,
    }
    with open(args.stats, "w") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    ms = manifest_series(args.manifest)
    print(
        f"build_summary samples={len(rows)} values={total_vals} bytes={total_bytes} "
        f"rows_scanned={summary['rows_scanned']} dropped_gt65535={summary['dropped_above_65535']} "
        f"dropped_null={summary['dropped_null_virtual_size']}"
    )
    if ms["sample_count"] != len(rows) or ms["total_size_bytes"] != total_bytes:
        print(
            f"WARNING manifest sample_count/total_size_bytes ({ms['sample_count']}/{ms['total_size_bytes']}) "
            f"differ from realized ({len(rows)}/{total_bytes})"
        )


def cmd_verify(args):
    """Independent re-derivation (struct packing, separate filter loop) and byte compare."""
    resources = load_resources(args.resources)
    with open(args.index) as fh:
        idx = [json.loads(line) for line in fh if line.strip()]
    if [r["sample_path"] for r in idx] != [sample_rel(r["date"]) for r in resources]:
        raise RecipeError("index rows do not match resources.tsv dates")
    out_dir = os.path.join(args.data_root, f"samples/{DATASET_ID}/{SERIES_ID}")
    extra = set(os.listdir(out_dir)) - {f"{r['date']}.bin" for r in resources}
    if extra:
        raise RecipeError(f"stray files in sample dir: {sorted(extra)[:5]}")
    with open(args.stats) as fh:
        ingest = {s["date"]: s for s in json.load(fh)["per_date"]}
    total_vals = total_bytes = 0
    counts = []
    for res, row in zip(resources, idx):
        cols, nulls = decode_date(res, args.downloads)
        bn, ix, vs, vn = cols["block_number"], cols["index"], cols["virtual_size"], nulls["virtual_size"]
        if any(nulls["block_number"]) or any(nulls["index"]):
            raise RecipeError(f"{res['date']}: null block_number/index")
        # completeness re-check by direct placement (independent of check_blocks): each row
        # goes to slot [block][index]; every slot must be filled exactly once.
        sizes = {}
        for b, t in zip(bn, ix):
            sizes[b] = max(sizes.get(b, 0), t + 1)
        slots = {b: [None] * m for b, m in sizes.items()}
        for k, (b, t) in enumerate(zip(bn, ix)):
            if slots[b][t] is not None:
                raise RecipeError(f"{res['date']}: duplicate (block {b}, index {t})")
            slots[b][t] = k
        placed = 0
        for b in sorted(slots):
            if None in slots[b]:
                raise RecipeError(f"{res['date']}: block {b} has a missing index")
            placed += len(slots[b])
        if placed != len(vs):
            raise RecipeError(f"{res['date']}: blocks cover {placed} of {len(vs)} rows")
        # file-order inversion count: informational diagnostic, re-checked against ingest_stats
        inv = sum(1 for k in range(1, len(bn)) if (bn[k], ix[k]) < (bn[k - 1], ix[k - 1]))
        st0 = ingest.get(res["date"])
        if not st0 or st0["file_order_adjacent_inversions"] != inv:
            raise RecipeError(f"{res['date']}: file-order inversion count disagrees with ingest_stats")
        # expected sequence: on-chain order derived from the slot placement above
        # (blocks ascending, then index slots 0..n-1), independent of build's sort.
        kept = []
        n_null = n_over = 0
        for b in sorted(slots):
            for k in slots[b]:
                if vn[k]:
                    n_null += 1
                elif vs[k] < MIN_VSIZE:
                    raise RecipeError(f"{res['date']}: virtual_size {vs[k]} < {MIN_VSIZE}")
                elif vs[k] > U16_MAX:
                    n_over += 1
                else:
                    kept.append(vs[k])
        if n_null > MAX_NULL_FRACTION * len(vs):
            raise RecipeError(f"{res['date']}: too many null virtual_size rows ({n_null})")
        st = ingest.get(res["date"])
        if not st or st["dropped_above_65535"] != n_over or st["dropped_null_virtual_size"] != n_null:
            raise RecipeError(f"{res['date']}: ingest_stats drop counts disagree with re-derivation")
        expect = struct.pack(f"<{len(kept)}H", *kept)
        path = os.path.join(args.data_root, row["sample_path"])
        with open(path, "rb") as fh:
            data = fh.read()
        if data != expect:
            raise RecipeError(f"{path}: bytes differ from re-derived values")
        stored = struct.unpack(f"<{len(data) // 2}H", data)
        vmin, vmax = min(stored), max(stored)
        checks = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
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
        high = sum(1 for v in stored if v > 255) / len(stored)
        if high < 0.01:
            raise RecipeError(f"{path}: high byte nearly unused ({high:.4f} of values > 255)")
        total_vals += len(stored)
        total_bytes += len(data)
        counts.append(len(stored))
        print(
            f"verified {res['date']} values={len(stored)} distinct={distinct} min={vmin} max={vmax} "
            f"gt255={high:.3f} dropped_gt65535={n_over} nulls={n_null}",
            flush=True,
        )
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
    except (RecipeError, btcpq.ParquetError) as exc:
        raise SystemExit(f"ERROR: {exc}")


if __name__ == "__main__":
    main()
