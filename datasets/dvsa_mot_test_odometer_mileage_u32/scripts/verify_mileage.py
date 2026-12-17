#!/usr/bin/env python3
"""Independently re-derive every per-day test_mileage sample and check it.

Separate decoder from the build: raw zlib streaming over all gzip members
(no gzip module), manual chunk/line splitting, struct '<I' packing. Requires
byte equality with every sample file, the same missing-value policy (empty
test_mileage dropped and counted, every integer kept), date order (no
regression, no date in two runs), index counters, no stray files, floors,
non-constant samples and manifest sample_count/total_size_bytes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import struct
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "dvsa_mot_test_odometer_mileage_u32"
SERIES_ID = "test_mileage_u32"
HEADER = (
    b"test_id|vehicle_id|test_date|test_class_id|test_type|test_result|test_mileage|"
    b"postcode_area|make|model|colour|fuel_type|cylinder_capacity|first_use_date"
)


def iter_lines(path: Path, chunk: int = 1 << 22):
    """Yield LF-terminated lines (without the LF) from a possibly multi-member gzip."""
    pending = b""
    with open(path, "rb") as fh:
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        while True:
            raw = fh.read(chunk)
            if not raw:
                break
            while raw:
                out = d.decompress(raw)
                if out:
                    buf = pending + out
                    parts = buf.split(b"\n")
                    pending = parts.pop()
                    yield from parts
                if d.eof:
                    raw = d.unused_data
                    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
                else:
                    raw = b""
        tail = d.flush()
        if tail:
            pending += tail
    if pending:
        yield pending


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--year", required=True)
    args = ap.parse_args()

    data_root = Path(args.data_root)
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(x) for x in index_path.read_text(encoding="utf-8").splitlines() if x.strip()]
    by_date = {r["test_date"]: r for r in rows}
    if len(by_date) != len(rows):
        raise SystemExit("FATAL: duplicate test_date in index")
    year_prefix = args.year.encode() + b"-"

    lines = iter_lines(Path(args.input))
    first = next(lines).rstrip(b"\r")
    if first != HEADER:
        raise SystemExit(f"FATAL: header mismatch {first!r}")

    seen: list[str] = []
    seen_set: set[bytes] = set()
    rows_total = empty_total = values_total = 0
    zero_total = big_total = 0
    cur = None
    vals: list[int] = []
    n_rows = n_empty = 0

    def check_day() -> None:
        nonlocal values_total, zero_total, big_total
        key = cur.decode()
        r = by_date.get(key)
        if r is None:
            raise SystemExit(f"FATAL: test day {key} missing from index")
        payload = struct.pack(f"<{len(vals)}I", *vals)
        path = data_root / r["sample_path"]
        if path.parent != sample_dir or path.name != key + ".u32":
            raise SystemExit(f"FATAL: unexpected sample_path {r['sample_path']}")
        if path.read_bytes() != payload:
            raise SystemExit(f"FATAL: sample bytes differ for {key}")
        distinct = len(set(vals))
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
            "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
            "sample_size_bytes": len(payload), "value_count": len(vals),
            "source_rows": n_rows, "empty_mileage_rows": n_empty,
            "zero_values": vals.count(0), "value_999999": vals.count(999999),
            "min": min(vals), "max": max(vals), "distinct": distinct,
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        for k, v in expect.items():
            if r.get(k) != v:
                raise SystemExit(f"FATAL: index {key} field {k}: {r.get(k)!r} != {v!r}")
        if len(vals) > 1 and distinct < 2:
            raise SystemExit(f"FATAL: constant sample {key}")
        values_total += len(vals)
        zero_total += expect["zero_values"]
        big_total += sum(1 for v in vals if v > 65535)
        seen.append(key)

    for line in lines:
        line = line.rstrip(b"\r")
        if not line:
            raise SystemExit("FATAL: blank line in body")
        f = line.split(b"|")
        if len(f) != 14:
            raise SystemExit(f"FATAL: row with {len(f)} fields")
        d = f[2]
        if d != cur:
            if len(d) != 10 or not d.startswith(year_prefix):
                raise SystemExit(f"FATAL: test_date {d!r} outside {args.year}")
            if cur is not None:
                if d < cur:
                    raise SystemExit(f"FATAL: date regresses {cur!r} -> {d!r}")
                check_day()
            if d in seen_set:
                raise SystemExit(f"FATAL: date {d!r} in two runs")
            seen_set.add(d)
            cur, vals, n_rows, n_empty = d, [], 0, 0
        rows_total += 1
        n_rows += 1
        m = f[6]
        if not m:
            empty_total += 1
            n_empty += 1
            continue
        try:
            v = int(m)
        except ValueError:
            raise SystemExit(f"FATAL: non-integer mileage {m!r}")
        if v < 0 or v > 0xFFFFFFFF or not m.isdigit():
            raise SystemExit(f"FATAL: mileage {m!r} not a uint32 decimal")
        vals.append(v)
    if cur is not None:
        check_day()

    if seen != [r["test_date"] for r in rows]:
        raise SystemExit("FATAL: index order / day set differs from source run order")
    files = sorted(p.name for p in sample_dir.iterdir())
    if files != sorted(k + ".u32" for k in seen):
        raise SystemExit("FATAL: stray or missing sample files")
    if values_total + empty_total != rows_total:
        raise SystemExit("FATAL: row accounting does not close")

    counts = sorted(r["value_count"] for r in rows)
    n = len(counts)
    median = counts[n // 2] if n % 2 else (counts[n // 2 - 1] + counts[n // 2]) / 2
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    if median < 1000 or values_total < 10000 or total_bytes > 1_000_000_000:
        raise SystemExit(f"FATAL: floors/cap violated median={median} values={values_total} bytes={total_bytes}")

    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    for k, v in (("rows", rows_total), ("empty_mileage_rows", empty_total), ("values", values_total),
                 ("days", n), ("zero_values", zero_total), ("values_gt_65535", big_total),
                 ("total_size_bytes", total_bytes)):
        if stats.get(k) != v:
            raise SystemExit(f"FATAL: ingest_stats {k}={stats.get(k)!r} != {v!r}")

    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    ser = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        raise SystemExit("FATAL: manifest series missing")
    if ser[0]["sample_count"] != n or ser[0]["total_size_bytes"] != total_bytes:
        raise SystemExit(
            f"FATAL: manifest sample_count/total_size_bytes {ser[0]['sample_count']}/{ser[0]['total_size_bytes']} "
            f"!= realized {n}/{total_bytes}")

    print(json.dumps({
        "verify": "ok", "days": n, "rows": rows_total, "empty_mileage_rows": empty_total,
        "values": values_total, "zero_values": zero_total, "values_gt_65535": big_total,
        "fraction_gt_65535": round(big_total / values_total, 4),
        "median_values_per_day": median, "min_values_per_day": counts[0],
        "max_values_per_day": counts[-1], "total_size_bytes": total_bytes,
        "first_date": seen[0], "last_date": seen[-1],
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
