#!/usr/bin/env python3
"""Build one little-endian uint32 response-size sample per WorldCup98 day file.

Input: the pinned wc_dayX_1.gz binary logs (gzip of big-endian 20-byte
`struct request {uint32 timestamp, clientID, objectID, size; uint8 method,
status, type, server}` records, timestamp-sorted). Output: the `size` field of
every record, in file order, as raw little-endian uint32. NO_SIZE
(0xFFFFFFFF, the publisher's "no size" marker, printed as '-' in Common Log
Format) is kept unchanged. No record is dropped.

Decoding path (verify_days.py uses a different one): gzip.GzipFile ->
array('I') -> byteswap -> stride-5 slice at word offset 3.
Pure standard library.
"""
from __future__ import annotations

import argparse
import array
import gzip
import hashlib
import json
import os
import sys
from datetime import date, timedelta
from pathlib import Path

RECORD = 20
WORDS = 5
NO_SIZE = 0xFFFFFFFF
CHUNK_RECORDS = 1 << 16
SERIES_ID = "response_size_u32"
DAY1 = date(1998, 4, 26)  # wc_day1 = 26 April 1998 (Paris local day)


def load_reference(path: Path) -> list[dict]:
    rows = []
    header = None
    for line in path.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        fields = line.split("\t")
        if header is None:
            header = fields
            continue
        row = dict(zip(header, fields))
        for key in header:
            if key not in ("file", "last_modified"):
                row[key] = int(row[key])
        rows.append(row)
    return rows


def decode_sizes(path: Path, out_handle) -> dict:
    """Stream one gzip log; write sizes as LE uint32; return statistics."""
    host_little = sys.byteorder == "little"
    assert array.array("I").itemsize == 4, "array('I') must be 4 bytes"
    n = 0
    no_size = zeros = gt16 = gt24 = 0
    total_bytes = 0
    min_size = None
    max_size = None
    min_time = None
    max_time = None
    last_time = -1
    out_of_order = 0
    distinct: set[int] = set()
    sha = hashlib.sha256()
    with gzip.open(path, "rb") as handle:
        while True:
            chunk = handle.read(RECORD * CHUNK_RECORDS)
            if not chunk:
                break
            if len(chunk) % RECORD:
                extra = handle.read(RECORD - len(chunk) % RECORD)
                chunk += extra
                if len(chunk) % RECORD:
                    raise SystemExit(f"FATAL: {path.name}: decompressed length not a multiple of 20")
            words = array.array("I")
            words.frombytes(chunk)
            if host_little:
                words.byteswap()  # big-endian file words -> host values
            sizes = words[3::WORDS]
            times = words[0::WORDS]
            k = len(sizes)
            n += k
            # timestamps: min / max / order
            if times[0] < last_time:
                out_of_order += 1
            for a, b in zip(times, times[1:]):
                if b < a:
                    out_of_order += 1
            last_time = times[-1]
            tmin, tmax = min(times), max(times)
            min_time = tmin if min_time is None else min(min_time, tmin)
            max_time = tmax if max_time is None else max(max_time, tmax)
            # sizes
            cnt_no = sizes.count(NO_SIZE)
            no_size += cnt_no
            zeros += sizes.count(0)
            real = [v for v in sizes if v != NO_SIZE] if cnt_no else sizes
            if real:
                total_bytes += sum(real)
                rmin, rmax = min(real), max(real)
                min_size = rmin if min_size is None else min(min_size, rmin)
                max_size = rmax if max_size is None else max(max_size, rmax)
                gt16 += sum(1 for v in real if v > 0xFFFF)
                gt24 += sum(1 for v in real if v > 0xFFFFFF)
            distinct.update(sizes)
            if not host_little:
                sizes.byteswap()
            raw = sizes.tobytes()
            sha.update(raw)
            out_handle.write(raw)
    return {
        "records": n,
        "no_size_count": no_size,
        "zero_count": zeros,
        "gt_u16_count": gt16,
        "gt_u24_count": gt24,
        "total_bytes_excl_no_size": total_bytes,
        "min_size_excl_no_size": min_size,
        "max_size_excl_no_size": max_size,
        "min_time": min_time,
        "max_time": max_time,
        "out_of_order": out_of_order,
        "distinct_values": len(distinct),
        "sha256": sha.hexdigest(),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset-id", required=True)
    ap.add_argument("--data-root", required=True, type=Path)
    ap.add_argument("--reference", required=True, type=Path)
    args = ap.parse_args()

    ds = args.dataset_id
    root = args.data_root
    dl = root / "downloads" / ds
    sample_dir = root / "samples" / ds / SERIES_ID
    index_dir = root / "index" / ds
    filt_dir = root / "filtered" / ds
    for d in (sample_dir, index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)

    ref = load_reference(args.reference)
    expected_names = {f"wc_day{r['day']}_1.u32" for r in ref}
    for stale in sample_dir.iterdir():
        if stale.name not in expected_names:
            print(f"removing stale {stale}")
            stale.unlink()

    rows = []
    totals = {"samples": 0, "values": 0, "bytes": 0, "no_size": 0, "zeros": 0, "gt_u16": 0, "gt_u24": 0}
    for r in ref:
        src = dl / r["file"]
        if not src.is_file() or src.stat().st_size != r["gz_bytes"]:
            raise SystemExit(f"FATAL: missing or wrong-size {src} (run download.sh)")
        out = sample_dir / f"wc_day{r['day']}_1.u32"
        tmp = out.with_suffix(".u32.tmp")
        with open(tmp, "wb") as handle:
            st = decode_sizes(src, handle)
        checks = [
            ("total_requests", st["records"]),
            ("total_bytes", st["total_bytes_excl_no_size"]),
            ("min_size", st["min_size_excl_no_size"]),
            ("max_size", st["max_size_excl_no_size"]),
            ("min_time", st["min_time"]),
            ("max_time", st["max_time"]),
        ]
        for key, got in checks:
            if got != r[key]:
                tmp.unlink()
                raise SystemExit(f"FATAL: {r['file']}: {key}={got} but publisher check says {r[key]}")
        if st["out_of_order"]:
            tmp.unlink()
            raise SystemExit(f"FATAL: {r['file']}: {st['out_of_order']} timestamp decreases")
        if st["no_size_count"] * 2 >= st["records"]:
            tmp.unlink()
            raise SystemExit(f"FATAL: {r['file']}: NO_SIZE share >= 50%")
        os.replace(tmp, out)
        size_bytes = out.stat().st_size
        assert size_bytes == 4 * st["records"]
        stored_min = 0 if st["zero_count"] else st["min_size_excl_no_size"]
        stored_max = NO_SIZE if st["no_size_count"] else st["max_size_excl_no_size"]
        local_day = DAY1 + timedelta(days=r["day"] - 1)
        row = {
            "dataset_id": ds,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(root)),
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": size_bytes,
            "value_count": st["records"],
            "source_file": r["file"],
            "day": r["day"],
            "paris_local_date": local_day.isoformat(),
            "min": stored_min,
            "max": stored_max,
            "no_size_count": st["no_size_count"],
            "zero_count": st["zero_count"],
            "gt_u16_count": st["gt_u16_count"],
            "gt_u24_count": st["gt_u24_count"],
            "gt_u16_share_excl_no_size": round(st["gt_u16_count"] / (st["records"] - st["no_size_count"]), 6),
            "min_size_excl_no_size": st["min_size_excl_no_size"],
            "max_size_excl_no_size": st["max_size_excl_no_size"],
            "total_bytes_excl_no_size": st["total_bytes_excl_no_size"],
            "distinct_values": st["distinct_values"],
            "min_time": st["min_time"],
            "max_time": st["max_time"],
            "sha256": st["sha256"],
        }
        rows.append(row)
        totals["samples"] += 1
        totals["values"] += st["records"]
        totals["bytes"] += size_bytes
        totals["no_size"] += st["no_size_count"]
        totals["zeros"] += st["zero_count"]
        totals["gt_u16"] += st["gt_u16_count"]
        totals["gt_u24"] += st["gt_u24_count"]
        print(f"{r['file']}: values={st['records']} no_size={st['no_size_count']} zeros={st['zero_count']} "
              f">u16={st['gt_u16_count']} distinct={st['distinct_values']} ok(publisher check)")

    with open(index_dir / "samples.jsonl.tmp", "w") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(index_dir / "samples.jsonl.tmp", index_dir / "samples.jsonl")
    (filt_dir / "build_stats.json").write_text(json.dumps(totals, indent=2, sort_keys=True) + "\n")
    print("totals " + json.dumps(totals, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
