#!/usr/bin/env python3
"""Yambda-50M listen timestamps: footer validation, chunk check, build, verify.

Subcommands (all local, no network):
  footer       validate the fetched parquet footer against the pins and print
               "<absolute start>\t<length>" of the timestamp column chunk
  check-chunk  page-walk and fully decode a fetched timestamp chunk, enforcing
               the value policy (used by download.sh)
  build        write one little-endian uint32 sample per user + samples.jsonl
  verify       re-decode independently (liblz4 when installed), compare every
               sample byte-for-byte, re-check index fields, policy and manifest

Source: https://huggingface.co/datasets/yandex/yambda at commit
4dcfdd370180347ac75f6ece07d76cac196e3da4, file sequential/50m/listens.parquet
(one row per user; column `timestamp` is List[uint32], seconds on the
dataset's shared anonymised clock, binned to 5 s).
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import operator
import os
import shutil
import statistics
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import yambdapq as pq  # noqa: E402

DATASET_ID = "hf_yandex_yambda50m_listen_timestamp_s_u32"
SERIES_ID = "listen_timestamp_s_u32"
FILE_SIZE = 426248769
FOOTER_LEN = 2102
FOOTER_SHA256 = "bef2f764b9f019a4372d7ec5e6c231d45cc8f9d58828862380b3b8df896512e3"
COLUMN = "timestamp.list.element"
OTHER_COLUMNS = {"uid", "item_id.list.element", "is_organic.list.element",
                 "played_ratio_pct.list.element", "track_length_seconds.list.element"}
EXPECT_ROWS = 9238
EXPECT_VALUES = 46467212
EXPECT_START = 37183
EXPECT_LENGTH = 161358069
EXPECT_MIN = 0
EXPECT_MAX = 26000000
LATTICE = 5
MIN_SAMPLE_VALUES = 1  # natural records are kept whatever their length; empty/null lists are skipped
MAX_CONSTANT_FRACTION = 0.01

if sys.byteorder != "little":
    raise SystemExit("this script assumes a little-endian host for array('I') views")
if array.array("I").itemsize != 4:
    raise SystemExit("array('I') is not 4 bytes on this host")


def fail(msg):
    raise SystemExit(f"ERROR: {msg}")


# ----------------------------------------------------------------- footer --


def load_footer(path):
    tail = open(path, "rb").read()
    if len(tail) != FOOTER_LEN + 8:
        fail(f"footer file holds {len(tail)} bytes, expected {FOOTER_LEN + 8}")
    sha = hashlib.sha256(tail).hexdigest()
    if sha != FOOTER_SHA256:
        fail(f"footer sha256 {sha} != pinned {FOOTER_SHA256}")
    meta, footer_start = pq.read_footer(tail, FILE_SIZE)
    if meta[3] != EXPECT_ROWS:
        fail(f"footer num_rows {meta[3]} != {EXPECT_ROWS}")
    rgs = pq.row_groups(meta)
    if len(rgs) != 1:
        fail(f"expected one row group, found {len(rgs)}")
    leaves = pq.schema_leaves(meta)
    if set(leaves) != OTHER_COLUMNS | {COLUMN}:
        fail(f"unexpected schema leaves {sorted(leaves)}")
    leaf = leaves[COLUMN]
    # timestamp: optional list<optional uint32>, max def 3, max rep 1, INT32 + UINT_32 (converted 13)
    if (leaf["type"], leaf["converted"], leaf["max_def"], leaf["max_rep"]) != (1, 13, 3, 1):
        fail(f"timestamp leaf changed: {leaf}")
    if leaf["logical"] != {10: {1: 32, 2: False}}:
        fail(f"timestamp logical type is not unsigned 32-bit integer: {leaf['logical']}")
    col = rgs[0]["columns"][COLUMN]
    if col["path"] != COLUMN or col["type"] != 1:
        fail(f"column chunk path/type mismatch: {col['path']} {col['type']}")
    if col["codec"] != pq.CODEC_LZ4_RAW:
        fail(f"timestamp codec {col['codec']} is not LZ4_RAW (7)")
    if set(col["encodings"]) - {0, 2, 3, 8}:
        fail(f"timestamp column uses unsupported encodings {col['encodings']}")
    if col["num_values"] != EXPECT_VALUES:
        fail(f"timestamp num_values {col['num_values']} != {EXPECT_VALUES}")
    start, length = pq.chunk_range(col)
    if (start, length) != (EXPECT_START, EXPECT_LENGTH):
        fail(f"timestamp chunk range ({start}, {length}) != pinned ({EXPECT_START}, {EXPECT_LENGTH})")
    if start + length > footer_start:
        fail("timestamp chunk overlaps the footer")
    st = col["statistics"]
    smax = int.from_bytes(st.get(5, b""), "little") if st.get(5) else None
    smin = int.from_bytes(st.get(6, b""), "little") if st.get(6) else None
    if (smin, smax, st.get(3)) != (EXPECT_MIN, EXPECT_MAX, 0):
        fail(f"timestamp statistics changed: min={smin} max={smax} null_count={st.get(3)}")
    return {"meta": meta, "leaf": leaf, "col": col, "start": start, "length": length,
            "stat_min": smin, "stat_max": smax, "rows": meta[3]}


def load_chunk(path, info):
    data = open(path, "rb").read()
    if len(data) != info["length"]:
        fail(f"chunk {path} holds {len(data)} bytes, expected {info['length']}")
    return data


# ------------------------------------------------------------- decoding ----


def decode_users(info, chunk, lz4, page_stats=None):
    """Return ([(row_index, value_bytes)], skipped) for the users with listens."""
    pq.walk_pages(chunk, info["col"])
    reps, defs, vals = pq.read_u32_list_chunk(chunk, info["col"], info["leaf"], lz4=lz4, stats=page_stats)
    users = []
    skipped = {"null": 0, "empty": 0}
    nrows = 0
    for row, kind, b in pq.split_lists(reps, defs, vals, info["leaf"]["max_def"]):
        nrows += 1
        if kind == "values":
            users.append((row, b))
        else:
            skipped[kind] += 1
    if nrows != info["rows"]:
        fail(f"split {nrows} rows, footer says {info['rows']}")
    return users, skipped


def sample_policy(a, info, where):
    """Enforce the value policy on one user's uint32 array; return derived stats."""
    n = len(a)
    if n < MIN_SAMPLE_VALUES:
        fail(f"{where}: empty sample")
    if n > 1 and not all(map(operator.le, a, a[1:])):
        fail(f"{where}: timestamps decrease")
    if any(map(LATTICE.__rmod__, a)):
        fail(f"{where}: value not on the {LATTICE}-s lattice")
    lo, hi = a[0], a[-1]
    if lo < info["stat_min"] or hi > info["stat_max"]:
        fail(f"{where}: value outside footer statistics [{info['stat_min']}, {info['stat_max']}]")
    zero = sum(map(operator.eq, a, a[1:])) if n > 1 else 0
    return {"min": lo, "max": hi, "zero_deltas": zero}


def sample_relpath(row):
    return f"samples/{DATASET_ID}/{SERIES_ID}/user_row_{row:05d}.bin"


def manifest_series(path):
    with open(path, "rb") as fh:
        man = tomllib.load(fh)
    for s in man.get("series", []):
        if s.get("id") == SERIES_ID:
            return man, s
    fail(f"manifest has no series {SERIES_ID}")


# ---------------------------------------------------------------- commands --


def cmd_footer(args):
    info = load_footer(args.footer)
    print(f"{info['start']}\t{info['length']}")


def cmd_check_chunk(args):
    info = load_footer(args.footer)
    chunk = load_chunk(args.chunk, info)
    stats = {}
    users, skipped = decode_users(info, chunk, pq.lz4_block_decode, stats)
    total = 0
    gmin, gmax = None, None
    for row, b in users:
        a = array.array("I", b)
        s = sample_policy(a, info, f"row {row}")
        total += len(a)
        gmin = s["min"] if gmin is None else min(gmin, s["min"])
        gmax = s["max"] if gmax is None else max(gmax, s["max"])
    if (gmin, gmax) != (info["stat_min"], info["stat_max"]):
        fail(f"decoded range [{gmin}, {gmax}] differs from footer statistics")
    print(f"chunk_check=ok pages={stats} users={len(users)} skipped={skipped} values={total} min={gmin} max={gmax}")


def cmd_build(args):
    info = load_footer(args.footer)
    chunk = load_chunk(args.chunk, info)
    page_stats = {}
    users, skipped = decode_users(info, chunk, pq.lz4_block_decode, page_stats)
    out_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    os.makedirs(out_dir)
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    rows_out = []
    lengths = []
    constant = 0
    zero_total = 0
    gmin, gmax = None, None
    tmp_index = args.index + ".part"
    with open(tmp_index, "w", encoding="utf-8") as idx:
        for row, b in users:
            a = array.array("I", b)
            s = sample_policy(a, info, f"row {row}")
            rel = sample_relpath(row)
            with open(os.path.join(args.data_root, rel), "wb") as fh:
                fh.write(b)
            n = len(a)
            lengths.append(n)
            constant += s["min"] == s["max"]
            zero_total += s["zero_deltas"]
            gmin = s["min"] if gmin is None else min(gmin, s["min"])
            gmax = s["max"] if gmax is None else max(gmax, s["max"])
            rec = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "uint",
                "bit_width": 32,
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(b),
                "value_count": n,
                "source_row_index": row,
                "min_value": s["min"],
                "max_value": s["max"],
                "zero_delta_fraction": round(s["zero_deltas"] / (n - 1), 6) if n > 1 else 0.0,
                "sha256": hashlib.sha256(b).hexdigest(),
            }
            idx.write(json.dumps(rec, sort_keys=True) + "\n")
            rows_out.append(rec)
    os.replace(tmp_index, args.index)
    total_values = sum(lengths)
    if constant > MAX_CONSTANT_FRACTION * len(lengths):
        fail(f"{constant} constant samples out of {len(lengths)}")
    if (gmin, gmax) != (info["stat_min"], info["stat_max"]):
        fail(f"decoded range [{gmin}, {gmax}] differs from footer statistics")
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "pages": page_stats,
        "footer_rows": info["rows"],
        "skipped_rows": skipped,
        "sample_count": len(lengths),
        "total_values": total_values,
        "total_size_bytes": 4 * total_values,
        "min_sample_values": min(lengths),
        "median_sample_values": statistics.median(lengths),
        "max_sample_values": max(lengths),
        "constant_samples": constant,
        "zero_delta_fraction": round(zero_total / max(1, total_values - len(lengths)), 6),
        "min_value": gmin,
        "max_value": gmax,
    }
    with open(args.stats, "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=2, sort_keys=True)
        fh.write("\n")
    print("build_stats=" + json.dumps(stats, sort_keys=True))
    _, ser = manifest_series(args.manifest)
    if ser.get("sample_count") != len(lengths) or ser.get("total_size_bytes") != 4 * total_values:
        print(f"WARNING: manifest sample_count/total_size_bytes ({ser.get('sample_count')}, "
              f"{ser.get('total_size_bytes')}) differ from realized ({len(lengths)}, {4 * total_values})")


def cmd_verify(args):
    info = load_footer(args.footer)
    chunk = load_chunk(args.chunk, info)
    lib = pq.liblz4()
    lz4 = pq.lz4_block_decode_lib if lib is not None else pq.lz4_block_decode
    print(f"verify_lz4_decoder={'liblz4' if lib is not None else 'pure-python'}")
    users, skipped = decode_users(info, chunk, lz4)
    expected = {sample_relpath(row): (row, b) for row, b in users}

    with open(args.index, encoding="utf-8") as fh:
        recs = [json.loads(line) for line in fh if line.strip()]
    if len(recs) != len(expected):
        fail(f"index has {len(recs)} rows, decoded {len(expected)} users with listens")
    seen = set()
    lengths = []
    constant = 0
    distinct_global_sample = set()
    gmin, gmax = None, None
    for rec in recs:
        rel = rec["sample_path"]
        if rel in seen:
            fail(f"duplicate index row {rel}")
        seen.add(rel)
        if rel not in expected:
            fail(f"index row {rel} does not correspond to a decoded user")
        row, b = expected[rel]
        path = os.path.join(args.data_root, rel)
        data = open(path, "rb").read()
        if data != b:
            fail(f"{rel}: bytes differ from the re-decoded user")
        a = array.array("I", data)
        s = sample_policy(a, info, rel)
        n = len(a)
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 32,
            "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": len(data),
            "value_count": n, "source_row_index": row, "min_value": s["min"], "max_value": s["max"],
            "zero_delta_fraction": round(s["zero_deltas"] / (n - 1), 6) if n > 1 else 0.0,
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        for k, v in want.items():
            if rec.get(k) != v:
                fail(f"{rel}: index field {k}={rec.get(k)!r}, expected {v!r}")
        lengths.append(n)
        constant += s["min"] == s["max"]
        if len(distinct_global_sample) < 100000:
            distinct_global_sample.update(a[:: max(1, n // 50)])
        gmin = s["min"] if gmin is None else min(gmin, s["min"])
        gmax = s["max"] if gmax is None else max(gmax, s["max"])

    series_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{f}" for f in os.listdir(series_dir)}
    if on_disk != seen:
        fail(f"sample directory holds {len(on_disk - seen)} unindexed / {len(seen - on_disk)} missing files")

    total = sum(lengths)
    if total + skipped["null"] + skipped["empty"] != info["col"]["num_values"]:
        fail(f"values {total} + skipped slots != footer num_values {info['col']['num_values']}")
    if len(lengths) + skipped["null"] + skipped["empty"] != info["rows"]:
        fail("sample count + skipped rows != footer rows")
    if (gmin, gmax) != (info["stat_min"], info["stat_max"]):
        fail(f"range [{gmin}, {gmax}] differs from footer statistics")
    if constant > MAX_CONSTANT_FRACTION * len(lengths):
        fail(f"{constant} constant samples out of {len(lengths)}")
    if len(distinct_global_sample) < 1000:
        fail("series is degenerate: fewer than 1000 distinct values in a strided sample")
    if total < 10000 or statistics.median(lengths) < 1000:
        fail(f"below floor: total {total}, median {statistics.median(lengths)}")
    if 4 * total > 1_000_000_000:
        fail("primary output exceeds 1 GB")

    _, ser = manifest_series(args.manifest)
    if ser.get("sample_count") != len(lengths):
        fail(f"manifest sample_count {ser.get('sample_count')} != {len(lengths)}")
    if ser.get("total_size_bytes") != 4 * total:
        fail(f"manifest total_size_bytes {ser.get('total_size_bytes')} != {4 * total}")
    for k, v in (("numeric_kind", "uint"), ("bit_width", 32), ("endianness", "little"), ("role", "primary")):
        if ser.get(k) != v:
            fail(f"manifest series {k}={ser.get(k)!r}, expected {v!r}")
    print(f"verify=ok samples={len(lengths)} values={total} bytes={4 * total} "
          f"median={statistics.median(lengths)} min_len={min(lengths)} max_len={max(lengths)} "
          f"constant={constant} skipped={skipped} range=[{gmin},{gmax}]")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("footer")
    p.add_argument("--footer", required=True)
    p = sub.add_parser("check-chunk")
    p.add_argument("--footer", required=True)
    p.add_argument("--chunk", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--footer", required=True)
        p.add_argument("--chunk", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    {"footer": cmd_footer, "check-chunk": cmd_check_chunk, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
