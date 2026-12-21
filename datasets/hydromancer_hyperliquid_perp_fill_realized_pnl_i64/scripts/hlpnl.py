"""hydromancer_hyperliquid_perp_fill_realized_pnl_i64: plan / check / build / verify.

Commands:
  plan        --resources --downloads --date      print the realized_pnl chunk byte ranges
  check-date  --resources --downloads --date      decode + validate one downloaded day
  build       --resources --downloads --data-root --index --stats --manifest
  verify      --resources --downloads --data-root --index --stats --manifest

Each pinned venue-day file fills_perp/hyperliquid/fills_perp_hyperliquid_<date>.parquet
becomes one sample: the realized_pnl column (FIXED_LEN_BYTE_ARRAY(9),
DECIMAL(20,10), REQUIRED) of every row, row groups in file order and rows in
file order, written as the DECIMAL unscaled integer (USDC x 1e10) in
little-endian int64.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hlpq  # noqa: E402

DATASET_ID = "hydromancer_hyperliquid_perp_fill_realized_pnl_i64"
SERIES_ID = "realized_pnl"
COLUMN = "realized_pnl"
WIDTH = 9
PINNED_SCHEMA = {
    "physical_type": 7,  # FIXED_LEN_BYTE_ARRAY
    "type_length": 9,
    "repetition": 0,  # REQUIRED
    "converted_type": 5,  # DECIMAL
    "scale": 10,
    "precision": 20,
    "logical_decimal_scale": 10,
    "logical_decimal_precision": 20,
}
MIN_VALUES = 1000
MIN_DISTINCT = 100
DISTINCT_CAP = 200_000
ZERO_WARN = 0.70
ZERO_FILL_FLAG = 0.80
CAP_BYTES = 1_000_000_000
LITTLE = sys.byteorder == "little"


class RecipeError(RuntimeError):
    pass


# -------------------------------------------------------------- resources ----

FIELDS = ["date", "path", "size", "xet_hash", "lfs_sha256", "footer_len", "footer_sha256", "num_rows",
          "row_groups", "chunk_bytes"]
INT_FIELDS = {"size", "footer_len", "num_rows", "row_groups", "chunk_bytes"}


def load_resources(path):
    out = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) != len(FIELDS):
                raise RecipeError(f"resources.tsv: bad line {line!r}")
            rec = dict(zip(FIELDS, parts))
            for k in INT_FIELDS:
                rec[k] = int(rec[k])
            out.append(rec)
    if not out:
        raise RecipeError("resources.tsv is empty")
    dates = [r["date"] for r in out]
    if dates != sorted(set(dates)):
        raise RecipeError("resources.tsv dates must be unique and ascending")
    return out


def resource_for(resources, date):
    for r in resources:
        if r["date"] == date:
            return r
    raise RecipeError(f"date {date} is not pinned in resources.tsv")


def chunk_name(i):
    return f"rg{i:03d}.{COLUMN}.bin"


def read_plan(res, downloads):
    """Parse the local footer, assert the pinned schema/shape, return [(rows, info)]."""
    ddir = os.path.join(downloads, res["date"])
    with open(os.path.join(ddir, "footer.bin"), "rb") as fh:
        footer = fh.read()
    if len(footer) != res["footer_len"] + 8:
        raise RecipeError(f"{res['date']}: footer is {len(footer)} bytes, pinned {res['footer_len'] + 8}")
    if hashlib.sha256(footer).hexdigest() != res["footer_sha256"]:
        raise RecipeError(f"{res['date']}: footer sha256 differs from the pin")
    meta = hlpq.read_footer(footer)
    schema = hlpq.decimal_schema(meta, COLUMN)
    if schema != PINNED_SCHEMA:
        raise RecipeError(f"{res['date']}: {COLUMN} schema {schema} != pinned {PINNED_SCHEMA}")
    if meta[3] != res["num_rows"]:
        raise RecipeError(f"{res['date']}: footer num_rows {meta[3]} != pinned {res['num_rows']}")
    plan = hlpq.column_chunks(meta, COLUMN)
    if len(plan) != res["row_groups"]:
        raise RecipeError(f"{res['date']}: {len(plan)} row groups, pinned {res['row_groups']}")
    if sum(n for n, _ in plan) != meta[3]:
        raise RecipeError(f"{res['date']}: row-group rows do not sum to num_rows")
    total = 0
    prev_end = 0
    for n, info in plan:
        if info["type"] != hlpq.FIXED_LEN_BYTE_ARRAY or info["codec"] not in (0, 1):
            raise RecipeError(f"{res['date']}: unexpected chunk type/codec {info['type']}/{info['codec']}")
        if info["num_values"] != n:
            raise RecipeError(f"{res['date']}: chunk num_values {info['num_values']} != row-group rows {n}")
        if info["start"] < prev_end or info["start"] + info["length"] > res["size"] - res["footer_len"] - 8:
            raise RecipeError(f"{res['date']}: chunk range out of order or outside the data area")
        prev_end = info["start"] + info["length"]
        total += info["length"]
    if total != res["chunk_bytes"]:
        raise RecipeError(f"{res['date']}: chunk bytes {total} != pinned {res['chunk_bytes']}")
    return plan


def decode_day(res, downloads, convert=None, page_stats=None):
    """Decode every realized_pnl chunk of one day into one array('q') in file order."""
    plan = read_plan(res, downloads)
    ddir = os.path.join(downloads, res["date"])
    values = array("q")
    for i, (n, info) in enumerate(plan):
        with open(os.path.join(ddir, chunk_name(i)), "rb") as fh:
            buf = fh.read()
        try:
            vals = hlpq.decode_flba_decimal_chunk(buf, info, WIDTH, page_stats, convert)
        except hlpq.ParquetError as exc:
            raise RecipeError(f"{res['date']} row group {i}: {exc}") from exc
        if len(vals) != n:
            raise RecipeError(f"{res['date']} row group {i}: decoded {len(vals)} values, expected {n}")
        values.extend(vals)
    if len(values) != res["num_rows"]:
        raise RecipeError(f"{res['date']}: decoded {len(values)} values != footer num_rows {res['num_rows']}")
    return values


def to_le_bytes(values):
    a = array("q", values)
    if not LITTLE:
        a.byteswap()
    return a.tobytes()


def describe(values):
    n = len(values)
    zeros = neg = m4 = m6 = big = 0
    distinct = set()
    for v in values:
        if v == 0:
            zeros += 1
            continue
        if v < 0:
            neg += 1
        if v % 10_000 == 0:
            m4 += 1
        if v % 1_000_000 == 0:
            m6 += 1
        if v >= 1 << 31 or v < -(1 << 31):
            big += 1
        if len(distinct) < DISTINCT_CAP:
            distinct.add(v)
    vmin = min(values)
    vmax = max(values)
    nz = n - zeros
    return {
        "values": n,
        "zero_count": zeros,
        "zero_share": round(zeros / n, 6),
        "negative_share_of_nonzero": round(neg / nz, 6) if nz else 0.0,
        "nonzero_multiple_of_1e4_share": round(m4 / nz, 6) if nz else 0.0,
        "nonzero_multiple_of_1e6_share": round(m6 / nz, 6) if nz else 0.0,
        "nonzero_abs_ge_2p31_share": round(big / nz, 6) if nz else 0.0,
        "distinct_nonzero_capped": len(distinct),
        "min": vmin,
        "max": vmax,
    }


def check_stats(date, st):
    if st["values"] < MIN_VALUES:
        raise RecipeError(f"{date}: only {st['values']} values")
    if st["min"] == st["max"]:
        raise RecipeError(f"{date}: constant sample")
    if st["distinct_nonzero_capped"] < MIN_DISTINCT:
        raise RecipeError(f"{date}: only {st['distinct_nonzero_capped']} distinct nonzero values (degenerate)")
    if st["zero_count"] == st["values"]:
        raise RecipeError(f"{date}: all-zero sample")
    if st["zero_share"] >= ZERO_FILL_FLAG:
        print(f"WARNING {date}: zero share {st['zero_share']} >= {ZERO_FILL_FLAG} (single-value fill)")
    elif st["zero_share"] >= ZERO_WARN:
        print(f"WARNING {date}: zero share {st['zero_share']} approaching {ZERO_FILL_FLAG}")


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
        "natural_record": f"fills_perp_hyperliquid_{date}.parquet",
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
    for i, (_, info) in enumerate(read_plan(res, args.downloads)):
        print(f"{chunk_name(i)}\t{info['start']}\t{info['start'] + info['length'] - 1}\t{info['length']}")


def cmd_check_date(args):
    res = resource_for(load_resources(args.resources), args.date)
    values = decode_day(res, args.downloads)
    st = describe(values)
    check_stats(res["date"], st)
    print(f"check_date=ok date={res['date']} values={st['values']} zero_share={st['zero_share']} "
          f"min={st['min']} max={st['max']}")


def cmd_build(args):
    resources = load_resources(args.resources)
    out_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    keep = {f"{r['date']}.bin" for r in resources}
    for name in os.listdir(out_dir):
        if name not in keep:
            os.remove(os.path.join(out_dir, name))
    rows = []
    stats = {}
    total_bytes = 0
    total_values = 0
    for res in resources:
        pstats = {}
        values = decode_day(res, args.downloads, page_stats=pstats)
        st = describe(values)
        check_stats(res["date"], st)
        data = to_le_bytes(values)
        sha = hashlib.sha256(data).hexdigest()
        path = os.path.join(args.data_root, sample_rel(res["date"]))
        with open(path + ".tmp", "wb") as fh:
            fh.write(data)
        os.replace(path + ".tmp", path)
        rows.append(index_row(res["date"], len(data), len(values), st["min"], st["max"], sha))
        st["row_groups"] = res["row_groups"]
        st["pages"] = pstats
        st["sha256"] = sha
        stats[res["date"]] = st
        total_bytes += len(data)
        total_values += len(values)
        print(f"sample date={res['date']} values={st['values']} zero_share={st['zero_share']} "
              f"neg_nz={st['negative_share_of_nonzero']} lattice1e4_nz={st['nonzero_multiple_of_1e4_share']} "
              f"min={st['min']} max={st['max']} pages={pstats}")
    with open(args.index + ".tmp", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(args.index + ".tmp", args.index)
    summary = {
        "dataset_id": DATASET_ID,
        "samples": len(rows),
        "total_values": total_values,
        "total_bytes": total_bytes,
        "zero_share_min": min(s["zero_share"] for s in stats.values()),
        "zero_share_max": max(s["zero_share"] for s in stats.values()),
        "per_date": stats,
    }
    with open(args.stats + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    os.replace(args.stats + ".tmp", args.stats)
    print(f"build_summary samples={len(rows)} values={total_values} bytes={total_bytes} "
          f"zero_share_range={summary['zero_share_min']}..{summary['zero_share_max']}")
    ms = manifest_series(args.manifest)
    if ms.get("sample_count") != len(rows) or ms.get("total_size_bytes") != total_bytes:
        print(f"WARNING manifest sample_count/total_size_bytes ({ms.get('sample_count')}/{ms.get('total_size_bytes')}) "
              f"!= realized ({len(rows)}/{total_bytes})")


def alt_convert(data, pos, end, width):
    """Independent conversion for verify: unsigned big-endian, then two's-complement fix."""
    span = 1 << (8 * width)
    half = span >> 1
    frm = int.from_bytes
    out = [frm(data[i : i + width], "big") for i in range(pos, end, width)]
    return [u - span if u >= half else u for u in out]


def cmd_verify(args):
    resources = load_resources(args.resources)
    with open(args.index, encoding="utf-8") as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
    if [r["sample_path"] for r in rows] != [sample_rel(r["date"]) for r in resources]:
        raise RecipeError("index rows do not match resources.tsv dates")
    with open(args.stats, encoding="utf-8") as fh:
        stats = json.load(fh)
    total_bytes = 0
    total_values = 0
    counts = []
    for res, row in zip(resources, rows):
        values = decode_day(res, args.downloads, convert=alt_convert)
        expect = to_le_bytes(values)
        path = os.path.join(args.data_root, row["sample_path"])
        with open(path, "rb") as fh:
            got = fh.read()
        if got != expect:
            raise RecipeError(f"{path}: bytes differ from the independent re-derivation")
        stored = array("q")
        stored.frombytes(got)
        if not LITTLE:
            stored.byteswap()
        st = describe(stored)
        check_stats(res["date"], st)
        want = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "numeric_kind": "int",
            "bit_width": 64,
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(got),
            "value_count": len(stored),
            "role": "primary",
            "min": st["min"],
            "max": st["max"],
            "sha256": hashlib.sha256(got).hexdigest(),
        }
        for k, v in want.items():
            if row.get(k) != v:
                raise RecipeError(f"{path}: index field {k}={row.get(k)!r} != {v!r}")
        if len(stored) != res["num_rows"] or len(got) != 8 * res["num_rows"]:
            raise RecipeError(f"{path}: value count differs from footer num_rows")
        sd = stats["per_date"][res["date"]]
        for k in ("zero_share", "zero_count", "min", "max", "values"):
            if sd[k] != st[k]:
                raise RecipeError(f"{res['date']}: ingest_stats {k}={sd[k]} != recomputed {st[k]}")
        total_bytes += len(got)
        total_values += len(stored)
        counts.append(len(stored))
        print(f"verified date={res['date']} values={len(stored)} zero_share={st['zero_share']} "
              f"lattice1e4_nz={st['nonzero_multiple_of_1e4_share']} min={st['min']} max={st['max']}")
    out_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    extra = sorted(set(os.listdir(out_dir)) - {f"{r['date']}.bin" for r in resources})
    if extra:
        raise RecipeError(f"unexpected files in {out_dir}: {extra[:5]}")
    ms = manifest_series(args.manifest)
    if ms.get("sample_count") != len(rows) or ms.get("total_size_bytes") != total_bytes:
        raise RecipeError(
            f"manifest sample_count/total_size_bytes {ms.get('sample_count')}/{ms.get('total_size_bytes')} "
            f"!= realized {len(rows)}/{total_bytes}"
        )
    if total_bytes > CAP_BYTES:
        raise RecipeError(f"primary output {total_bytes} exceeds the 1 GB cap")
    counts.sort()
    median = counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
    if not (total_values >= 10_000 or total_bytes >= 100_000) or median < 1000:
        raise RecipeError("acceptance floors not met")
    print(f"verify_summary samples={len(rows)} values={total_values} bytes={total_bytes} median_values={median}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("plan", "check-date"):
        p = sub.add_parser(name)
        p.add_argument("--resources", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--date", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        for opt in ("--resources", "--downloads", "--data-root", "--index", "--stats", "--manifest"):
            p.add_argument(opt, required=True)
    args = ap.parse_args()
    try:
        {"plan": cmd_plan, "check-date": cmd_check_date, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)
    except (RecipeError, hlpq.ParquetError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
