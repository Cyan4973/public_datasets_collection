#!/usr/bin/env python3
"""Build the single uint32 series file_offset_u32 from the local Thesios shards.

file_offset_u32: per row, int(file_offset); every row kept, in upstream file
order (request arrival order). One sample per shard. Any value above 2**32-1,
a negative/non-decimal field or a row with a field count other than 17 is
fatal.

disk_time is still parsed (exact integer ns) only as an input-integrity
cross-check against op_type/cache_hit; it is NOT emitted (it was dropped as a
Strict v2 clone of an existing corpus family).
"""
import argparse
import array
import collections
import csv
import hashlib
import json
import os
import re
import shutil
import sys

U32_MAX = 2**32 - 1
DEC_SECONDS = re.compile(r"^([0-9]+)\.([0-9]{1,9})$")
SERIES = ("file_offset_u32",)
DROPPED_SERIES = ("disk_time_ns_u32",)
MAX_FLAG_MISMATCH = 0.0001


def ns(text: str) -> int:
    m = DEC_SECONDS.match(text)
    if not m:
        raise SystemExit(f"malformed decimal seconds {text!r}")
    return int(m.group(1)) * 10**9 + int(m.group(2).ljust(9, "0"))


def stats(values: array.array) -> dict:
    c = collections.Counter(values)
    mode_value, mode_count = c.most_common(1)[0]
    return {
        "min": min(values),
        "max": max(values),
        "distinct": len(c),
        "mode_value": mode_value,
        "mode_share": round(mode_count / len(values), 6),
        "zero_count": c.get(0, 0),
        "above_65535": sum(1 for v in values if v > 65535),
        "above_16777215": sum(1 for v in values if v > 16777215),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset-id", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--shards-tsv", required=True)
    a = ap.parse_args()

    root = a.data_root
    shard_dir = os.path.join(root, "downloads", a.dataset_id, "shards")
    for s in DROPPED_SERIES:
        shutil.rmtree(os.path.join(root, "samples", a.dataset_id, s), ignore_errors=True)
    out_dirs = {s: os.path.join(root, "samples", a.dataset_id, s) for s in SERIES}
    for d in out_dirs.values():
        os.makedirs(d, exist_ok=True)
        for f in os.listdir(d):
            os.remove(os.path.join(d, f))
    index_dir = os.path.join(root, "index", a.dataset_id)
    filt_dir = os.path.join(root, "filtered", a.dataset_id)
    os.makedirs(index_dir, exist_ok=True)
    os.makedirs(filt_dir, exist_ok=True)

    with open(a.shards_tsv, newline="") as fh:
        shards = list(csv.DictReader(fh, delimiter="\t"))
    if len(shards) != 62:
        raise SystemExit(f"expected 62 shards, got {len(shards)}")

    index_rows = []
    ingest = []
    for sh in shards:
        name = f"{sh['cluster']}_{sh['day']}_{sh['shard']}"
        src = os.path.join(shard_dir, name + ".csv")
        dt = array.array("I")
        fo = array.array("I")
        rows = 0
        st_prev = None
        st_decreases = 0
        nz_not_miss_read = 0
        miss_read_zero = 0
        st_first = st_last = None
        with open(src, newline="", encoding="ascii") as fh:
            rd = csv.reader(fh)
            header = next(rd)
            ix = {k: i for i, k in enumerate(header)}
            i_fo, i_dt, i_op, i_ch, i_st = (ix[k] for k in ("file_offset", "disk_time", "op_type", "cache_hit", "start_time"))
            for rec in rd:
                rows += 1
                if len(rec) != 17:
                    raise SystemExit(f"{name}: row {rows} has {len(rec)} fields")
                s = rec[i_fo]
                if not s.isdigit():
                    raise SystemExit(f"{name}: row {rows} bad file_offset {s!r}")
                v = int(s)
                if v > U32_MAX:
                    raise SystemExit(f"{name}: row {rows} file_offset {v} exceeds 2^32-1")
                fo.append(v)
                d = ns(rec[i_dt])
                miss_read = rec[i_op] == "READ" and rec[i_ch] == "0"
                if d > 0:
                    if d > U32_MAX:
                        raise SystemExit(f"{name}: row {rows} disk_time {d} ns exceeds 2^32-1")
                    dt.append(d)
                    if not miss_read:
                        nz_not_miss_read += 1
                elif miss_read:
                    miss_read_zero += 1
                st = ns(rec[i_st])
                if st_prev is not None and st < st_prev:
                    st_decreases += 1
                st_prev = st
                if st_first is None:
                    st_first = rec[i_st]
                st_last = rec[i_st]
        if nz_not_miss_read > MAX_FLAG_MISMATCH * rows or miss_read_zero > MAX_FLAG_MISMATCH * rows:
            raise SystemExit(f"{name}: disk_time/cache_hit inconsistency nz_not_miss_read={nz_not_miss_read} miss_read_zero={miss_read_zero}")
        if len(fo) < 1000:
            raise SystemExit(f"{name}: too few values file_offset={len(fo)}")
        ingest.append({
            "shard": name, "object": sh["object"], "rows": rows,
            "disk_time_nonzero_not_emitted": len(dt), "disk_time_zero": rows - len(dt),
            "nonzero_not_cache_miss_read": nz_not_miss_read, "cache_miss_read_zero": miss_read_zero,
            "start_time_first": st_first, "start_time_last": st_last, "start_time_decreases": st_decreases,
        })
        for series, vals in (("file_offset_u32", fo),):
            if sys.byteorder != "little":
                vals.byteswap()
            raw = vals.tobytes()
            if sys.byteorder != "little":
                vals.byteswap()
            rel = os.path.join("samples", a.dataset_id, series, name + ".u32")
            with open(os.path.join(root, rel), "wb") as out:
                out.write(raw)
            row = {
                "dataset_id": a.dataset_id,
                "series_id": series,
                "sample_path": rel,
                "numeric_kind": "uint",
                "bit_width": 32,
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(raw),
                "value_count": len(vals),
                "cluster": sh["cluster"],
                "day": sh["day"],
                "shard": sh["shard"],
                "source_object": sh["object"],
                "source_rows": rows,
                "sha256": hashlib.sha256(raw).hexdigest(),
            }
            row.update(stats(vals))
            index_rows.append(row)
        print(f"built {name} rows={rows} file_offset={len(fo)} max_fo={max(fo)} (disk_time checked, not emitted)")

    with open(os.path.join(index_dir, "samples.jsonl"), "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w") as fh:
        json.dump(ingest, fh, indent=1)
    for s in SERIES:
        rs = [r for r in index_rows if r["series_id"] == s]
        print(f"series {s} samples={len(rs)} values={sum(r['value_count'] for r in rs)} bytes={sum(r['sample_size_bytes'] for r in rs)}")


if __name__ == "__main__":
    main()
