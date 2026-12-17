#!/usr/bin/env python3
"""Build little-endian uint32 time_firstbyte samples (integer microseconds).

Usage: build_samples.py <DATA_ROOT>

One sample per day file cache-t-NN.gz, values in source row order (request
time order). Conversion: Decimal(token) scaled by 10**6 under a context that
traps Inexact; the result must be integral, >= 0 and < 2**32, otherwise the
build fails. Missing tokens ('', '-', NaN, null, \\N) and non-finite values
are fatal too: no row is ever skipped.
"""

import array
import decimal
import gzip
import hashlib
import io
import json
import os
import sys
import multiprocessing

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from days import (  # noqa: E402
    DATASET_ID, DAYS, HEADER, SECONDS_PER_DAY, SERIES_ID, file_name,
)

MISSING_TOKENS = {b"", b"-", b"NaN", b"nan", b"null", b"NULL", b"\\N"}
U32_LIMIT = 1 << 32
CACHE_LIMIT = 1_500_000


class WorkerError(RuntimeError):
    pass


def convert_day(args):
    # SystemExit inside a Pool worker would kill it and hang the pool;
    # re-raise as an ordinary exception so the parent fails loudly.
    try:
        return _convert_day(args)
    except SystemExit as exc:
        raise WorkerError(str(exc)) from None


def _convert_day(args):
    data_root, day, size = args
    src = os.path.join(data_root, "downloads", DATASET_ID, file_name(day))
    if os.path.getsize(src) != size:
        raise SystemExit(f"{src}: size {os.path.getsize(src)} != pinned {size}")
    ctx = decimal.Context(prec=60, traps=[decimal.Inexact, decimal.InvalidOperation, decimal.Overflow])
    day_start = int(day) * SECONDS_PER_DAY
    values = array.array("I")
    append = values.append
    cache = {}
    rows = 0
    rel_min = rel_max = prev_rel = None
    inversions = 0
    out_of_day = 0
    with gzip.open(src, "rb") as gz:
        reader = io.BufferedReader(gz, buffer_size=1 << 20)
        header = reader.readline().rstrip(b"\n")
        if header != HEADER:
            raise SystemExit(f"{src}: unexpected header {header[:200]!r}")
        for line in reader:
            rows += 1
            parts = line.rstrip(b"\n").split(b"\t")
            if len(parts) != 4:
                raise SystemExit(f"{src}: row {rows} has {len(parts)} fields: {line[:200]!r}")
            rel = int(parts[0])
            if prev_rel is None:
                rel_min = rel_max = rel
            else:
                if rel < prev_rel:
                    inversions += 1
                if rel < rel_min:
                    rel_min = rel
                elif rel > rel_max:
                    rel_max = rel
            prev_rel = rel
            if not (day_start <= rel < day_start + SECONDS_PER_DAY):
                out_of_day += 1
            tok = parts[3]
            v = cache.get(tok)
            if v is None:
                if tok in MISSING_TOKENS:
                    raise SystemExit(f"{src}: row {rows}: missing time_firstbyte {tok!r}")
                try:
                    d = decimal.Decimal(tok.decode("ascii"))
                except (UnicodeDecodeError, decimal.InvalidOperation):
                    raise SystemExit(f"{src}: row {rows}: unparseable time_firstbyte {tok!r}")
                if not d.is_finite():
                    raise SystemExit(f"{src}: row {rows}: non-finite time_firstbyte {tok!r}")
                try:
                    scaled = ctx.multiply(d, decimal.Decimal(1_000_000))
                    integral = ctx.to_integral_exact(scaled)
                except decimal.Inexact:
                    raise SystemExit(f"{src}: row {rows}: time_firstbyte {tok!r} is not integral in microseconds")
                if integral != scaled:
                    raise SystemExit(f"{src}: row {rows}: time_firstbyte {tok!r} is not integral in microseconds")
                v = int(integral)
                if v < 0:
                    raise SystemExit(f"{src}: row {rows}: negative time_firstbyte {tok!r}")
                if v >= U32_LIMIT:
                    raise SystemExit(f"{src}: row {rows}: time_firstbyte {tok!r} = {v} us does not fit uint32")
                if len(cache) >= CACHE_LIMIT:
                    cache.clear()
                cache[tok] = v
            append(v)
    if rows == 0 or len(values) != rows:
        raise SystemExit(f"{src}: kept {len(values)} of {rows} rows; every row must convert")
    if sys.byteorder != "little":
        values.byteswap()
    raw = values.tobytes()
    if sys.byteorder != "little":
        values.byteswap()
    out_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    out_name = f"cache-t-{day}.bin"
    tmp = os.path.join(out_dir, out_name + ".tmp")
    with open(tmp, "wb") as fh:
        fh.write(raw)
    os.replace(tmp, os.path.join(out_dir, out_name))
    distinct = len(set(values))
    return {
        "day": day,
        "source_file": file_name(day),
        "sample_file": out_name,
        "rows": rows,
        "kept": len(values),
        "skipped_rows": rows - len(values),
        "relative_unix_min": rel_min,
        "relative_unix_max": rel_max,
        "relative_unix_inversions": inversions,
        "relative_unix_outside_day": out_of_day,
        "min": min(values),
        "max": max(values),
        "distinct_values": distinct,
        "values_above_65535": sum(1 for x in values if x > 65535),
        "sample_size_bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


def main() -> int:
    data_root = sys.argv[1]
    out_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    index_dir = os.path.join(data_root, "index", DATASET_ID)
    filtered_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (out_dir, index_dir, filtered_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(out_dir):
        os.remove(os.path.join(out_dir, name))

    jobs = [(data_root, day, size) for day, size, _etag in DAYS]
    workers = max(1, min(len(jobs), (os.cpu_count() or 1), 7))
    with multiprocessing.get_context("fork").Pool(workers) as pool:
        stats = pool.map(convert_day, jobs, chunksize=1)

    total_bytes = sum(s["sample_size_bytes"] for s in stats)
    if total_bytes > 1_000_000_000:
        raise SystemExit(f"primary output {total_bytes} bytes exceeds the 1,000,000,000-byte cap")

    index_rows = []
    for s in stats:
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{s['sample_file']}",
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": s["sample_size_bytes"],
            "value_count": s["kept"],
            "source_file": s["source_file"],
            "min": s["min"],
            "max": s["max"],
            "sha256": s["sha256"],
        })
        print(f"{s['source_file']}: rows={s['rows']} kept={s['kept']} skipped={s['skipped_rows']} "
              f"min={s['min']} max={s['max']} distinct={s['distinct_values']} "
              f">65535={s['values_above_65535']} rel=[{s['relative_unix_min']},{s['relative_unix_max']}] "
              f"inversions={s['relative_unix_inversions']} outside_day={s['relative_unix_outside_day']}")
    with open(os.path.join(index_dir, "samples.jsonl.tmp"), "w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(os.path.join(index_dir, "samples.jsonl.tmp"), os.path.join(index_dir, "samples.jsonl"))
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(stats),
        "total_values": sum(s["kept"] for s in stats),
        "total_size_bytes": total_bytes,
        "total_rows": sum(s["rows"] for s in stats),
        "total_skipped_rows": sum(s["skipped_rows"] for s in stats),
        "days": stats,
    }
    with open(os.path.join(filtered_dir, "build_stats.json"), "w") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
        fh.write("\n")
    print(f"samples={summary['sample_count']} values={summary['total_values']} bytes={total_bytes} "
          f"rows={summary['total_rows']} skipped={summary['total_skipped_rows']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
