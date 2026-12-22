#!/usr/bin/env python3
"""Build one little-endian uint32 sample per FAOSTAT reference year.

Streams the CSV member of the local pinned zip (zipfile + csv, latin-1, no
extraction), keeps element 5111 'Stocks' rows in head ('An') for the 10
live-animal species, applies the row policy in policy.select (aggregate items,
regions, missing values, composite/former parent areas), groups by Year in
file order and writes samples + samples.jsonl + ingest stats.
"""
import argparse
import collections
import csv
import hashlib
import io
import json
import os
import statistics
import struct
import sys
import zipfile

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import policy as P  # noqa: E402


def read_records(zip_path):
    recs = []
    with zipfile.ZipFile(zip_path) as zf:
        info = zf.getinfo(P.CSV_MEMBER)
        if info.CRC != P.CSV_CRC32 or info.file_size != P.CSV_USIZE:
            raise SystemExit("CSV member CRC/size drift")
        with zf.open(P.CSV_MEMBER) as fh:
            rd = csv.reader(io.TextIOWrapper(fh, encoding=P.CSV_ENCODING, newline=""))
            if next(rd) != P.HEADER:
                raise SystemExit("unexpected header")
            for ln, f in enumerate(rd, 2):
                if len(f) != 14:
                    raise SystemExit(f"line {ln}: {len(f)} fields")
                if f[6] != P.ELEMENT_CODE:
                    continue
                if f[7] != P.ELEMENT_NAME or f[10] != P.UNIT:
                    raise SystemExit(f"line {ln}: 5111 with element={f[7]!r} unit={f[10]!r}")
                try:
                    v = None if f[11] == "" else P.parse_value(f[11])
                except ValueError as e:
                    raise SystemExit(f"line {ln}: {e}")
                recs.append({"area": f[0], "area_name": f[2], "item": f[3],
                             "year": f[9], "value": v, "flag": f[12], "line": ln})
    return recs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--zip", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()

    recs = read_records(a.zip)
    kept, stats = P.select(recs)

    by_year = collections.OrderedDict((str(y), []) for y in range(P.FIRST_YEAR, P.LAST_YEAR + 1))
    for r in kept:
        if r["year"] not in by_year:
            raise SystemExit(f"unexpected year {r['year']}")
        by_year[r["year"]].append(r)

    out_dir = os.path.join(a.data_root, "samples", P.DATASET_ID, P.SERIES_ID)
    idx_dir = os.path.join(a.data_root, "index", P.DATASET_ID)
    flt_dir = os.path.join(a.data_root, "filtered", P.DATASET_ID)
    for d in (out_dir, idx_dir, flt_dir):
        os.makedirs(d, exist_ok=True)
    for fn in os.listdir(out_dir):
        if fn.endswith(".u32le.bin"):
            os.remove(os.path.join(out_dir, fn))

    rows = []
    for year, rs in by_year.items():
        if not rs:
            raise SystemExit(f"year {year}: no values")
        vals = [r["value"] for r in rs]
        blob = struct.pack(f"<{len(vals)}I", *vals)
        name = P.sample_name(year)
        with open(os.path.join(out_dir, name), "wb") as fh:
            fh.write(blob)
        flags = collections.Counter(r["flag"] for r in rs)
        rows.append({
            "dataset_id": P.DATASET_ID,
            "series_id": P.SERIES_ID,
            "sample_path": f"samples/{P.DATASET_ID}/{P.SERIES_ID}/{name}",
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(blob),
            "value_count": len(vals),
            "year": int(year),
            "areas": len({r["area"] for r in rs}),
            "items": len({r["item"] for r in rs}),
            "min": min(vals),
            "max": max(vals),
            "zeros": sum(1 for v in vals if v == 0),
            "gt_65535": sum(1 for v in vals if v > 0xFFFF),
            "distinct": len(set(vals)),
            "flags": dict(sorted(flags.items())),
            "sha256": hashlib.sha256(blob).hexdigest(),
        })
    with open(os.path.join(idx_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")

    counts = [r["value_count"] for r in rows]
    allv = [r["value"] for r in kept]
    stats.update({
        "samples": len(rows),
        "values": sum(counts),
        "bytes": 4 * sum(counts),
        "per_sample_min": min(counts),
        "per_sample_median": statistics.median(counts),
        "per_sample_max": max(counts),
        "first_years_counts": {r["year"]: r["value_count"] for r in rows[:10]},
        "value_max": max(allv),
        "zeros": sum(1 for v in allv if v == 0),
        "gt_65535": sum(1 for v in allv if v > 0xFFFF),
        "gt_2p24": sum(1 for v in allv if v >= 1 << 24),
        "flags": dict(collections.Counter(r["flag"] for r in kept)),
        "items": {P.KEPT_ITEMS[k]: v for k, v in collections.Counter(r["item"] for r in kept).items()},
    })
    with open(os.path.join(flt_dir, "ingest_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    print(json.dumps(stats, sort_keys=True))


if __name__ == "__main__":
    main()
