#!/usr/bin/env python3
"""Independent verification of the S-BIAD608 MINFLUX x,y float64 samples.

Re-derives every sample from the downloaded zips with its own npy header and
descr walker (it does not import the build's npy_struct.py or composite
struct), reading itr[last].loc / itr[last].itr / vld per record with
unpack_from, and byte-compares with the emitted sample. Also checks the index
contract, finiteness, |x|,|y| < 1e-3 m, non-constant series, min/max from the
stored float64, member coverage (every pinned member emitted or documented as
dropped) and manifest totals.

usage: verify_samples.py MEMBERS_TSV DOWNLOAD_DIR INDEX_PATH STATS_PATH MANIFEST DATA_ROOT DATASET_ID SERIES_ID
"""
from __future__ import annotations

import ast
import hashlib
import json
import math
import os
import struct
import sys
import tomllib
import zipfile
from array import array

SIZES = {"<f8": 8, "<i4": 4, "<u4": 4, "<u8": 8, "|b1": 1, "<i8": 8, "<u2": 2, "<i2": 2, "|u1": 1, "|i1": 1}
MIN_VALUES = 1000
ABS_LIMIT = 1e-3


def fail(msg):
    raise SystemExit(f"VERIFY FAILED: {msg}")


def walk(descr):
    """Return (itemsize, {name: (offset, type_or_subdescr, count)}) for one level."""
    off = 0
    out = {}
    for e in descr:
        name, typ = e[0], e[1]
        count = 1
        if len(e) == 3:
            for s in (e[2] if isinstance(e[2], tuple) else (e[2],)):
                count *= s
        if isinstance(typ, list):
            size, _ = walk(typ)
        elif typ.startswith("|V"):
            size = int(typ[2:])
        else:
            size = SIZES[typ]
        out[name] = (off, typ, count, size)
        off += size * count
    return off, out


def parse_header(fh):
    pre = fh.read(10)
    if pre[:6] != b"\x93NUMPY":
        fail("npy magic missing")
    if pre[6] == 1:
        hlen = pre[8] | (pre[9] << 8)
        consumed = 10
    else:
        hlen = struct.unpack("<I", pre[8:10] + fh.read(2))[0]
        consumed = 12
    hdr = ast.literal_eval(fh.read(hlen).decode("latin1"))
    if hdr["fortran_order"] or len(hdr["shape"]) != 1:
        fail(f"unexpected npy layout {hdr['fortran_order']} {hdr['shape']}")
    return hdr, consumed + hlen


def rederive(zf, member):
    with zf.open(member) as fh:
        hdr, _ = parse_header(fh)
        itemsize, top = walk(hdr["descr"])
        itr_off, itr_descr, n_itr, itr_size = top["itr"]
        _, sub = walk(itr_descr)
        last = n_itr - 1
        o_idx = itr_off + last * itr_size + sub["itr"][0]
        o_loc = itr_off + last * itr_size + sub["loc"][0]
        o_vld = top["vld"][0]
        if sub["loc"][1] != "<f8" or sub["loc"][2] != 3 or top["vld"][1] != "|b1":
            fail(f"{member}: unexpected loc/vld types")
        n = hdr["shape"][0]
        out = array("d")
        n_valid = 0
        unpack = struct.unpack_from
        done = 0
        while done < n:
            take = min(8192, n - done)
            buf = fh.read(take * itemsize)
            if len(buf) != take * itemsize:
                fail(f"{member}: truncated")
            for k in range(take):
                b = k * itemsize
                if unpack("<i", buf, b + o_idx)[0] != last:
                    fail(f"{member}: record {done + k} last itr index != {last}")
                if buf[b + o_vld]:
                    x, y, z = unpack("<3d", buf, b + o_loc)
                    if z != 0.0:
                        fail(f"{member}: z != 0 at record {done + k}")
                    out.append(x)
                    out.append(y)
                    n_valid += 1
            done += take
        if fh.read(1):
            fail(f"{member}: trailing bytes")
    return out.tobytes(), n_valid, n


def load_members(path):
    rows, header = [], None
    for line in open(path, encoding="utf-8"):
        line = line.rstrip("\n")
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if header is None:
            header = parts
        else:
            rows.append(dict(zip(header, parts)))
    return rows


def main():
    members_tsv, dl_dir, index_path, stats_path, manifest_path, data_root, dataset_id, series_id = sys.argv[1:9]
    members = load_members(members_tsv)
    rows = [json.loads(l) for l in open(index_path, encoding="utf-8") if l.strip()]
    stats = json.load(open(stats_path, encoding="utf-8"))
    by_member = {(r["source_zip"], r["source_member"]): r for r in rows}
    dropped = {(d["zip"], d["member"]) for d in stats["dropped"]}
    if len(by_member) != len(rows):
        fail("duplicate index rows")
    required = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count"]
    seen_paths = set()
    total_bytes = total_values = 0
    zips = {}
    try:
        for m in members:
            key = (m["zip"], m["member"])
            if key not in by_member:
                if key in dropped:
                    continue
                fail(f"pinned member neither emitted nor documented as dropped: {key}")
            r = by_member[key]
            for k in required:
                if k not in r:
                    fail(f"index row missing {k}")
            if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                    r["element_size_bytes"], r.get("float_format")) != (dataset_id, series_id, "float", 64,
                                                                       "little", 8, "ieee754"):
                fail(f"index contract mismatch for {key}")
            path = os.path.join(data_root, r["sample_path"])
            if path in seen_paths:
                fail("duplicate sample path")
            seen_paths.add(path)
            raw = open(path, "rb").read()
            if len(raw) != r["sample_size_bytes"] or len(raw) != 8 * r["value_count"] or r["value_count"] % 2:
                fail(f"size mismatch {path}")
            if r["value_count"] < MIN_VALUES:
                fail(f"sample below {MIN_VALUES} values: {path}")
            if m["zip"] not in zips:
                zips[m["zip"]] = zipfile.ZipFile(os.path.join(dl_dir, m["zip"]))
            ref, n_valid, n = rederive(zips[m["zip"]], m["member"])
            if ref != raw:
                fail(f"sample bytes differ from independent re-derivation: {path}")
            if n != int(m["n_records"]) or n != r["npy_records"] or n_valid != r["valid_records"] \
                    or 2 * n_valid != r["value_count"]:
                fail(f"record/valid counts mismatch for {path}")
            vals = array("d")
            vals.frombytes(raw)
            if not all(math.isfinite(v) and abs(v) < ABS_LIMIT for v in vals):
                fail(f"non-finite or out-of-range value in {path}")
            xs, ys = vals[0::2], vals[1::2]
            if min(xs) == max(xs) or min(ys) == max(ys):
                fail(f"constant x or y in {path}")
            if (min(vals), max(vals), min(xs), max(xs), min(ys), max(ys)) != \
                    (r["min"], r["max"], r["min_x"], r["max_x"], r["min_y"], r["max_y"]):
                fail(f"min/max mismatch in {path}")
            if hashlib.sha256(raw).hexdigest() != r["sha256"]:
                fail(f"sha256 mismatch {path}")
            total_bytes += len(raw)
            total_values += r["value_count"]
            print(f"verified {m['zip'][:2]} {m['member']} values={r['value_count']}", flush=True)
    finally:
        for z in zips.values():
            z.close()
    if len(seen_paths) != len(rows):
        fail("index rows not covered by pinned member list")
    series_dir = os.path.join(data_root, "samples", dataset_id, series_id)
    on_disk = {os.path.join(series_dir, f) for f in os.listdir(series_dir)}
    if on_disk != seen_paths:
        fail(f"stray or missing sample files: {sorted(on_disk ^ seen_paths)[:5]}")
    with open(manifest_path, "rb") as fh:
        man = tomllib.load(fh)
    ser = [s for s in man["series"] if s["id"] == series_id][0]
    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} "
             f"!= realized {len(rows)}/{total_bytes}")
    counts = sorted(r["value_count"] for r in rows)
    median = counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
    if total_values < 10000 or median < 1000:
        fail("acceptance floor not met")
    print(f"verify ok samples={len(rows)} values={total_values} bytes={total_bytes} median_values={median} "
          f"dropped={len(dropped)}")


if __name__ == "__main__":
    main()
