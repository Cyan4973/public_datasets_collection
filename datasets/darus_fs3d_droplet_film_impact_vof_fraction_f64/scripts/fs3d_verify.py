#!/usr/bin/env python3
"""Independent verification of the FS3D VoF fraction samples.

Does not import fs3d_h5 or fs3d_build.  For every pinned source file it:
* re-checks size and md5 against files.tsv;
* re-locates /funs with its own minimal walk (superblock -> root symbol-table
  cache -> heap name lookup -> SNOD entry -> dataset object header) and reads
  the dataspace, datatype and layout messages to get the payload offset;
* compares the sample bytes with the source bytes at that offset;
* recomputes value statistics from the sample file and compares them with the
  index row (same missing-value policy as build: no NaN/inf allowed, values
  must lie in [0,1] within 1e-6, both phases present, >= 100 fractional values,
  >= 100 distinct values, no duplicate samples);
* checks manifest sample_count / total_size_bytes against the realized output.
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import math
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "darus_fs3d_droplet_film_impact_vof_fraction_f64"
SERIES_ID = "fs3d_symmetry_plane_vof_fraction_f64"
N = 1024 * 1024


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def locate_funs(head: bytes, file_size: int) -> tuple[int, int]:
    """Return (offset, size) of /funs, asserting shape and dtype."""
    if head[:8] != b"\x89HDF\r\n\x1a\n" or head[8] != 0:
        fail("not an HDF5 v0 superblock")
    eof = struct.unpack_from("<Q", head, 40)[0]
    if eof != file_size:
        fail(f"EOF field {eof} != size {file_size}")
    btree, heap = struct.unpack_from("<QQ", head, 56 + 24)
    if head[heap:heap + 4] != b"HEAP":
        fail("no local heap")
    seg_size, _, seg_addr = struct.unpack_from("<QQQ", head, heap + 8)
    if head[btree:btree + 4] != b"TREE" or struct.unpack_from("<BBH", head, btree + 4) != (0, 0, 1):
        fail("root B-tree is not a single-entry leaf group node")
    snod = struct.unpack_from("<Q", head, btree + 24 + 8)[0]
    if head[snod:snod + 4] != b"SNOD" or struct.unpack_from("<H", head, snod + 6)[0] != 1:
        fail("root group does not hold exactly one link")
    name_off, ohdr = struct.unpack_from("<QQ", head, snod + 8)
    name = head[seg_addr + name_off:seg_addr + seg_size].split(b"\0", 1)[0]
    if name != b"funs":
        fail(f"root link is {name!r}, not funs")
    ver, _, nmsg, _, hsize = struct.unpack_from("<BBHII", head, ohdr)
    if ver != 1:
        fail("dataset object header is not version 1")
    pos, end = ohdr + 16, ohdr + 16 + hsize
    found = {}
    count = 0
    while pos < end:
        mtype, msize = struct.unpack_from("<HH", head, pos)
        body = head[pos + 8:pos + 8 + msize]
        found.setdefault(mtype, body)
        count += 1
        pos += 8 + msize
    if count != nmsg or 0x10 in found or 0x0B in found:
        fail("dataset header has continuations, filters or a wrong message count")
    ds = found.get(0x01)
    if not ds or ds[0] != 1 or ds[1] != 3 or struct.unpack_from("<3Q", ds, 8) != (1, 1024, 1024):
        fail("dataspace is not (1,1024,1024)")
    dt = found.get(0x03)
    if not dt or dt[0] != 0x11 or dt[1] & 1 or struct.unpack_from("<I", dt, 4)[0] != 8 \
            or struct.unpack_from("<HHBBBBI", dt, 8) != (0, 64, 52, 11, 0, 52, 1023):
        fail("datatype is not IEEE binary64 little-endian")
    lay = found.get(0x08)
    if not lay or lay[0] != 3 or lay[1] != 1:
        fail("layout is not contiguous v3")
    off, size = struct.unpack_from("<QQ", lay, 2)
    if size != N * 8 or off + size != file_size:
        fail(f"contiguous storage ({off},{size}) does not end the file")
    return off, size


def stats(raw: bytes) -> dict:
    d = array.array("d")
    d.frombytes(raw)
    if sys.byteorder != "little":
        d.byteswap()
    zeros = ones = frac = negz = 0
    lo, hi = math.inf, -math.inf
    distinct = set()
    for x in d:
        if x == 0.0:
            zeros += 1
            if math.copysign(1.0, x) < 0:
                negz += 1
        elif x == 1.0:
            ones += 1
        else:
            if x != x or x in (math.inf, -math.inf):
                fail("non-finite value in sample")
            frac += 1
            distinct.add(x)
        if x < lo:
            lo = x
        if x > hi:
            hi = x
    ndistinct = len(distinct) + (zeros - negz > 0) + (negz > 0) + (ones > 0)
    return {"zero_count": zeros, "neg_zero_count": negz, "one_count": ones, "fractional_count": frac,
            "distinct_values": ndistinct, "min": lo, "max": hi}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    a = ap.parse_args()
    manifest = tomllib.loads((a.recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or manifest["dataset_id"] != DATASET_ID:
        fail("manifest series/dataset id mismatch")
    rows = list(csv.DictReader(open(a.recipe / "files.tsv", encoding="utf-8"), delimiter="\t"))
    idx_path = a.data_root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(line) for line in open(idx_path, encoding="utf-8")]
    if len(index) != len(rows) or len(rows) != 86:
        fail(f"index has {len(index)} rows, files.tsv {len(rows)}, expected 86")
    sample_dir = a.data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    expected_names = sorted(f"funs{int(r['timestep']):04d}.f64le.bin" for r in rows)
    if on_disk != expected_names:
        fail("sample directory content differs from the expected 86 files")

    seen = set()
    total_bytes = 0
    zeros = ones = frac = 0
    prev_t = -1.0
    for k, (r, row) in enumerate(zip(rows, index)):
        name = f"funs{int(r['timestep']):04d}.f64le.bin"
        for key, val in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                         ("bit_width", 64), ("endianness", "little"), ("element_size_bytes", 8),
                         ("float_format", "ieee754"), ("value_count", N), ("sample_size_bytes", N * 8),
                         ("timestep", k), ("source_file", r["filename"]), ("source_md5", r["md5"]),
                         ("sample_path", f"samples/{DATASET_ID}/{SERIES_ID}/{name}")):
            if row.get(key) != val:
                fail(f"{name}: index field {key}={row.get(key)!r} != {val!r}")
        if not row["time_s"] > prev_t and k:
            fail(f"{name}: time not increasing")
        prev_t = row["time_s"]
        src = a.data_root / "downloads" / DATASET_ID / "funs" / r["filename"]
        blob = src.read_bytes()
        if len(blob) != int(r["size_bytes"]) or hashlib.md5(blob).hexdigest() != r["md5"]:
            fail(f"{src.name}: size/md5 differs from pin")
        off, size = locate_funs(blob[:4096], len(blob))
        sample = (sample_dir / name).read_bytes()
        if sample != blob[off:off + size]:
            fail(f"{name}: sample bytes differ from source /funs payload")
        sha = hashlib.sha256(sample).hexdigest()
        if sha != row["sha256"] or sha in seen:
            fail(f"{name}: sha256 mismatch or duplicate sample")
        seen.add(sha)
        st = stats(sample)
        for key in ("zero_count", "neg_zero_count", "one_count", "fractional_count", "distinct_values", "min", "max"):
            if st[key] != row[key]:
                fail(f"{name}: recomputed {key}={st[key]!r} != index {row[key]!r}")
        if st["min"] < -1e-6 or st["max"] > 1 + 1e-6:
            fail(f"{name}: values outside [0,1]")
        if st["zero_count"] == 0 or st["one_count"] == 0 or st["fractional_count"] < 100 or st["distinct_values"] < 100:
            fail(f"{name}: degenerate field {st}")
        total_bytes += len(sample)
        zeros += st["zero_count"]
        ones += st["one_count"]
        frac += st["fractional_count"]
        print(f"verify_ok {name} zero={st['zero_count']} one={st['one_count']} frac={st['fractional_count']} distinct={st['distinct_values']}", flush=True)

    s = series[0]
    if s["sample_count"] != len(index) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != realized {len(index)}/{total_bytes}")
    nvals = len(index) * N
    shares = {"zero": zeros / nvals, "one": ones / nvals, "fractional": frac / nvals}
    print("verify_summary samples=%d bytes=%d shares=%s" % (len(index), total_bytes, json.dumps(shares)))
    if max(shares.values()) >= 0.80:
        print("WARNING: one value holds >= 80% of the primary output")
    print("verify ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
