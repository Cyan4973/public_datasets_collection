#!/usr/bin/env python3
"""Independent verifier: re-inflate every fetched member in one buffer
(bbzip.inflate_member, CRC32-checked), parse it fully with csv.reader, recompute
each (model, attribute, day) sample under the same missing-value policy, and
compare byte-for-byte with the emitted files, the index, and the manifest."""
import argparse
import csv
import io
import json
import os
import struct
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bbzip  # noqa: E402

DATASET_ID = "backblaze_drivestats_seagate_smart_lba_counters_u64"
SERIES = {
    "lba_written_st12000nm0008": ("ST12000NM0008", "smart_241_raw"),
    "lba_read_st12000nm0008": ("ST12000NM0008", "smart_242_raw"),
    "lba_written_st16000nm001g": ("ST16000NM001G", "smart_241_raw"),
    "lba_read_st16000nm001g": ("ST16000NM001G", "smart_242_raw"),
}
MIN_VALUES = 1000
LIMIT = 1 << 48
REQ = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
       "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg):
    raise SystemExit(f"VERIFY FAIL: {msg}")


def expected(raw: bytes):
    rdr = csv.reader(io.StringIO(raw.decode("utf-8"), newline=""))
    header = next(rdr)
    mi = header.index("model")
    ci = {c: header.index(c) for c in ("smart_241_raw", "smart_242_raw")}
    out = {sid: [] for sid in SERIES}
    for row in rdr:
        if not row:
            continue
        if len(row) != len(header):
            fail("ragged CSV row")
        m = row[mi].strip()
        for sid, (model, col) in SERIES.items():
            if m != model:
                continue
            cell = row[ci[col]].strip()
            if cell == "" or not cell.isdigit() or not cell.isascii():
                continue
            v = int(cell)
            if v < LIMIT:
                out[sid].append(v)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--members", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    root = a.data_root
    _h, members = bbzip.read_members_tsv(a.members)
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(l) for l in open(idx_path, encoding="utf-8") if l.strip()]
    by_key = {}
    for r in rows:
        for k in REQ:
            if k not in r:
                fail(f"index row missing {k}")
        if (r["dataset_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"]) != (DATASET_ID, "uint", 64, "little", 8):
            fail(f"bad type fields in {r['sample_path']}")
        if r["series_id"] not in SERIES:
            fail(f"unknown series {r['series_id']}")
        key = (r["series_id"], r["snapshot_date"])
        if key in by_key:
            fail(f"duplicate index row {key}")
        by_key[key] = r
    # every sample file on disk must be indexed
    sdir = os.path.join(root, "samples", DATASET_ID)
    on_disk = set()
    for sid in os.listdir(sdir):
        for fn in os.listdir(os.path.join(sdir, sid)):
            on_disk.add(f"samples/{DATASET_ID}/{sid}/{fn}")
    if on_disk != {r["sample_path"] for r in rows}:
        fail("sample files on disk differ from index")

    seen = set()
    for date in sorted(members):
        e = members[date]
        blob = open(os.path.join(root, "downloads", DATASET_ID, f"{date}.member"), "rb").read()
        raw = bbzip.inflate_member(blob, dict(name=e["zip_member"], method=e["method"],
                                              crc=e["crc"], csize=e["csize"], usize=e["usize"]))
        exp = expected(raw)
        del raw
        for sid, vals in exp.items():
            key = (sid, date)
            if len(vals) < MIN_VALUES:
                if key in by_key:
                    fail(f"{key} emitted with only {len(vals)} values")
                continue
            r = by_key.get(key)
            if r is None:
                fail(f"{key} missing ({len(vals)} values expected)")
            data = open(os.path.join(root, r["sample_path"]), "rb").read()
            if data != struct.pack(f"<{len(vals)}Q", *vals):
                fail(f"{key} bytes differ from re-derivation")
            if r["value_count"] != len(vals) or r["sample_size_bytes"] != 8 * len(vals):
                fail(f"{key} index counts wrong")
            if r["min"] != min(vals) or r["max"] != max(vals):
                fail(f"{key} min/max wrong")
            distinct = len(set(vals))
            if distinct < 0.5 * len(vals) or min(vals) == max(vals):
                fail(f"{key} degenerate: {distinct} distinct of {len(vals)}")
            seen.add(key)
        print(f"{date} ok", flush=True)
    if seen != set(by_key):
        fail("index rows without a pinned member")

    man = tomllib.load(open(a.manifest, "rb"))
    total_n = total_b = 0
    for s in man["series"]:
        if s.get("role") != "primary":
            continue
        rs = [r for r in rows if r["series_id"] == s["id"]]
        n, b = len(rs), sum(r["sample_size_bytes"] for r in rs)
        if s["sample_count"] != n or s["total_size_bytes"] != b:
            fail(f"manifest {s['id']}: declared {s['sample_count']}/{s['total_size_bytes']}, "
                 f"realized {n}/{b}")
        if n < 5:
            fail(f"series {s['id']} has only {n} samples")
        total_n += n
        total_b += b
    vc = sorted(r["value_count"] for r in rows)
    median = vc[len(vc) // 2] if len(vc) % 2 else (vc[len(vc) // 2 - 1] + vc[len(vc) // 2]) / 2
    if median < 1000 or total_b > 1_000_000_000:
        fail(f"floor/cap: median={median} bytes={total_b}")
    print(f"VERIFY OK samples={total_n} bytes={total_b} values={sum(vc)} median_values={median}")


if __name__ == "__main__":
    main()
