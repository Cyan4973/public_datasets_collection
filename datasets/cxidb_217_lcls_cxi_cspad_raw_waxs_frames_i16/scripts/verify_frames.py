#!/usr/bin/env python3
"""Independent verification for cxidb_217_lcls_cxi_cspad_raw_waxs_frames_i16.

Does not use cspad_h5.py / cspad217.py's decode path. For every pinned file:
  * locate DetAllType with a separate minimal walk (superblock scratch pad ->
    local heap + SNOD symbol entries -> object header -> dataspace (0x0001) and
    layout (0x0008) messages), require dims (32,185,388,N) with N == pin
  * re-derive each shot by byte-strided slicing of the raw file
    (low bytes at addr+2k::2N, high bytes at addr+2k+1::2N) and byte-compare
    with the sample file; SHA-256 must match the index
  * 14-bit check on the high bytes (every high byte <= 0x3F <=> 0..16383)
  * same degeneracy rules as build: >= 256 distinct, modal share <= 0.5,
    mean within 300..8000, no duplicate samples, zero/16383 counts == index
  * index fields, sample set, and manifest sample_count / total_size_bytes
"""
from __future__ import annotations

import collections
import hashlib
import json
import mmap
import os
import struct
import sys
import tomllib
from array import array

DATASET_ID = "cxidb_217_lcls_cxi_cspad_raw_waxs_frames_i16"
SERIES_ID = "cspad_raw_adc_i16"
HERE = os.path.dirname(os.path.abspath(__file__))
RECIPE = os.path.dirname(HERE)
PIX_SHAPE = (32, 185, 388)


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def locate_det(mm, pix_shape=PIX_SHAPE):
    """Return (data_address, N) of DetAllType via an independent minimal walk."""
    if mm[:8] != b"\x89HDF\r\n\x1a\n":
        fail("no HDF5 signature")
    eof = struct.unpack_from("<Q", mm, 40)[0]
    if eof != len(mm):
        fail(f"EOF {eof} != size {len(mm)}")
    btree, heap = struct.unpack_from("<QQ", mm, 80)
    if mm[heap:heap + 4] != b"HEAP":
        fail("no HEAP")
    hsize, _f, haddr = struct.unpack_from("<QQQ", mm, heap + 8)
    hdata = mm[haddr:haddr + hsize]
    if mm[btree:btree + 4] != b"TREE" or mm[btree + 5] != 0:
        fail("root B-tree not a single leaf")
    used = struct.unpack_from("<H", mm, btree + 6)[0]
    oh = None
    for i in range(used):
        snod = struct.unpack_from("<Q", mm, btree + 24 + 8 + 16 * i)[0]
        if mm[snod:snod + 4] != b"SNOD":
            fail("no SNOD")
        for j in range(struct.unpack_from("<H", mm, snod + 6)[0]):
            noff, ohaddr = struct.unpack_from("<QQ", mm, snod + 8 + 40 * j)
            if hdata[noff:hdata.index(b"\0", noff)] == b"DetAllType":
                oh = ohaddr
    if oh is None:
        fail("DetAllType not found")
    nmsgs, hlen = struct.unpack_from("<H", mm, oh + 2)[0], struct.unpack_from("<I", mm, oh + 8)[0]
    pos, end, dims, addr, seen = oh + 16, oh + 16 + hlen, None, None, 0
    while pos + 8 <= end and seen < nmsgs:
        mt, ms = struct.unpack_from("<HH", mm, pos)
        body = mm[pos + 8:pos + 8 + ms]
        if mt == 0x0001:
            rank = body[1]
            off = 8 if body[0] == 1 else 4
            dims = struct.unpack_from(f"<{rank}Q", body, off)
        elif mt == 0x0003:
            if body[0] & 0x0F != 0 or body[1] != 0x08 or struct.unpack_from("<I", body, 4)[0] != 2:
                fail("DetAllType datatype is not LE signed int16")
        elif mt == 0x0008:
            if body[0] != 3 or body[1] != 1:
                fail("DetAllType layout not contiguous v3")
            addr, size = struct.unpack_from("<QQ", body, 2)
        elif mt in (0x000B, 0x0010):
            fail(f"unexpected message {mt:#x} (filter/continuation) in DetAllType")
        pos += 8 + ms
        seen += 1
    if dims is None or addr is None or tuple(dims[:-1]) != tuple(pix_shape):
        fail(f"DetAllType dims {dims} / address {addr}")
    n = dims[-1]
    npx = 1
    for d in pix_shape:
        npx *= d
    if size != npx * n * 2 or addr + size > len(mm):
        fail("DetAllType size inconsistent with dims / file size")
    return addr, n


def derive_shot(mm, addr, n, k, npx):
    stop = addr + 2 * npx * n
    lo = mm[addr + 2 * k:stop:2 * n]
    hi = mm[addr + 2 * k + 1:stop:2 * n]
    if len(lo) != npx or len(hi) != npx:
        fail("strided slice length mismatch")
    out = bytearray(2 * npx)
    out[0::2] = lo
    out[1::2] = hi
    return bytes(out), hi


def main(data_root):
    pins = [l.rstrip("\n").split("\t") for l in open(os.path.join(HERE, "pins.tsv"))
            if l.strip() and not l.startswith("#")]
    rows = [json.loads(l) for l in open(os.path.join(data_root, "index", DATASET_ID, "samples.jsonl"))]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        fail("duplicate sample_path in index")
    expect_paths, hashes, total = set(), set(), 0
    for f in pins:
        name, length, shots = f[0], int(f[3]), int(f[4])
        path = os.path.join(data_root, "downloads", DATASET_ID, name)
        if os.path.getsize(path) != length:
            fail(f"{name}: size != pin")
        with open(path, "rb") as fh:
            mm = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
            addr, n = locate_det(mm)
            if n != shots:
                fail(f"{name}: N {n} != pin {shots}")
            npx = 32 * 185 * 388
            for k in range(n):
                rel = os.path.join("samples", DATASET_ID, SERIES_ID, f"{name[:-3]}_shot{k:03d}.bin")
                expect_paths.add(rel)
                r = by_path.get(rel) or fail(f"index lacks {rel}")
                raw, hi = derive_shot(mm, addr, n, k, npx)
                with open(os.path.join(data_root, rel), "rb") as fs:
                    if fs.read() != raw:
                        fail(f"{rel}: bytes differ from re-derived shot")
                if max(hi) > 0x3F:
                    fail(f"{rel}: value outside 0..16383 (high byte {max(hi):#x})")
                d = hashlib.sha256(raw).hexdigest()
                if d != r["sha256"] or d in hashes:
                    fail(f"{rel}: sha mismatch or duplicate sample")
                hashes.add(d)
                a = array("h")
                a.frombytes(raw)
                if sys.byteorder != "little":
                    a.byteswap()
                cnt = collections.Counter(a)
                mode_n = cnt.most_common(1)[0][1]
                mean = sum(a) / npx
                if len(cnt) < 256 or mode_n / npx > 0.5 or not 300 <= mean <= 8000:
                    fail(f"{rel}: degenerate (distinct {len(cnt)}, mode share {mode_n / npx:.3f}, mean {mean:.1f})")
                if cnt.get(0, 0) != r["n_zero"] or cnt.get(16383, 0) != r["n_adc_max_16383"]:
                    fail(f"{rel}: zero/16383 counts differ from index")
                if min(a) != r["min"] or max(a) != r["max"]:
                    fail(f"{rel}: min/max differ from index")
                want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int",
                        "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
                        "sample_size_bytes": 2 * npx, "value_count": npx,
                        "source_file": name, "shot_index": k, "shots_in_file": n}
                for key, v in want.items():
                    if r.get(key) != v:
                        fail(f"{rel}: index {key}={r.get(key)!r} != {v!r}")
                total += 2 * npx
            mm.close()
    if set(by_path) != expect_paths:
        fail(f"index/sample set mismatch: {len(by_path)} vs {len(expect_paths)}")
    on_disk = set(os.listdir(os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)))
    if on_disk != {os.path.basename(p) for p in expect_paths}:
        fail("stray or missing files in samples directory")
    man = tomllib.load(open(os.path.join(RECIPE, "manifest.toml"), "rb"))
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest primary series mismatch")
    if prim[0]["sample_count"] != len(rows) or prim[0]["total_size_bytes"] != total:
        fail(f"manifest counts {prim[0]['sample_count']}/{prim[0]['total_size_bytes']} != realized {len(rows)}/{total}")
    stages = sorted({r["stage"] for r in rows})
    if stages != list(range(1, 8)):
        fail(f"stages realized {stages} != 1..7")
    print(f"verify ok: {len(rows)} samples from {len(pins)} files, {total} bytes, stages {stages}")


if __name__ == "__main__":
    main(sys.argv[1])
