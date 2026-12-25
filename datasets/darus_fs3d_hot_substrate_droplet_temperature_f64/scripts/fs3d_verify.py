#!/usr/bin/env python3
"""Independent verification of darus_fs3d_hot_substrate_droplet_temperature_f64.

Shares no code with fs3d_h5.py / fs3d_build.py.  For every snapshot listed in
files.tsv it re-locates /funs from the downloaded head/tail byte ranges with
its own minimal HDF5 walk (superblock -> root group B-tree -> SNOD in the tail
-> dataset object header -> chunked layout -> chunk B-tree), re-derives the
byte ranges of the axis-0 window, re-interleaves the chunk pieces with its own
loop, byte-compares the result with the written sample, recomputes every
statistic and checks it against the index and the manifest totals.

Rejects: non-finite values, values outside the physical envelope
[283.15, 343.15] K, a single value holding >= 80 % of a sample, fewer than
10,000 distinct values, a constant plane, duplicate samples, count/size
mismatches.
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import math
import os
import re
import struct
import sys
from pathlib import Path

DATASET_ID = "darus_fs3d_hot_substrate_droplet_temperature_f64"
SERIES_ID = "fs3d_hot_substrate_interface_temperature_f64"
FILE_SIZE = 1073746928
HEAD, TAIL = 8192, 4096
LO, HI = 184, 200
N1 = N2 = 512
T_MIN, T_MAX = 283.15, 343.15
SIG = b"\x89HDF\r\n\x1a\n"
NONE = 0xFFFFFFFFFFFFFFFF


class VerifyError(ValueError):
    pass


def need(cond, msg):
    if not cond:
        raise VerifyError(msg)


def _byte(segs, off, n):
    for s, b in segs:
        if s <= off and off + n <= s + len(b):
            return b[off - s:off - s + n]
    raise VerifyError(f"bytes [{off},{off + n}) not in fetched ranges")


def locate(segs, file_size):
    """Return dims, chunk shape, chunk key -> address, and metadata spans."""
    spans = []

    def rd(off, n):
        spans.append((off, off + n))
        return _byte(segs, off, n)

    sb = rd(0, 96)
    need(sb[:8] == SIG, "bad signature")
    need(sb[8] == 0 and sb[13] == 8 and sb[14] == 8, "not a v0 superblock with 8-byte offsets")
    base, _fs, eof, drv = struct.unpack_from("<4Q", sb, 24)
    need(base == 0 and drv == NONE and eof == file_size, f"superblock base/driver/eof mismatch (eof={eof})")
    root_btree, root_heap = struct.unpack_from("<QQ", sb, 80)

    hp = rd(root_heap, 32)
    need(hp[:4] == b"HEAP", "no root heap")
    seg_len, _free, seg_addr = struct.unpack_from("<QQQ", hp, 8)
    names = rd(seg_addr, seg_len)
    gt = rd(root_btree, 24)
    need(gt[:4] == b"TREE" and gt[4] == 0 and gt[5] == 0, "root group B-tree is not a single leaf")
    n_children = struct.unpack_from("<H", gt, 6)[0]
    targets = []
    for c in range(n_children):
        child = struct.unpack("<Q", rd(root_btree + 24 + 16 * c + 8, 8))[0]
        sn = rd(child, 8)
        need(sn[:4] == b"SNOD", "no SNOD")
        for e in range(struct.unpack_from("<H", sn, 6)[0]):
            noff, ohdr = struct.unpack("<QQ", rd(child + 8 + 40 * e, 16))
            targets.append((names[noff:names.index(b"\0", noff)].decode(), ohdr))
    need([t[0] for t in targets] == ["funs"], f"root links {targets}")
    oh = targets[0][1]

    hdr = rd(oh, 16)
    need(hdr[0] == 1, "dataset object header version")
    nmsg, hsize = struct.unpack_from("<H", hdr, 2)[0], struct.unpack_from("<I", hdr, 8)[0]
    body = rd(oh + 16, hsize)
    pos, seen = 0, 0
    dims = dt = lay = None
    while pos < hsize:
        mt, ms = struct.unpack_from("<HH", body, pos)
        m = body[pos + 8:pos + 8 + ms]
        need(len(m) == ms, "message overruns header")
        need(mt not in (0x000B, 0x0010), f"filter pipeline or continuation (0x{mt:04x}) not expected")
        if mt == 0x0001:
            need(m[0] == 1, "dataspace version")
            dims = struct.unpack_from(f"<{m[1]}Q", m, 8)
        elif mt == 0x0003:
            dt = m[:24]
        elif mt == 0x0008:
            lay = m
        pos += 8 + ms
        seen += 1
    need(seen == nmsg, "message count mismatch")
    need(dims is not None and dt is not None and lay is not None, "missing dataspace/datatype/layout")
    need(dt[0] == 0x11 and dt[1] & 0x01 == 0 and struct.unpack_from("<I", dt, 4)[0] == 8
         and struct.unpack_from("<HHBBBBI", dt, 8) == (0, 64, 52, 11, 0, 52, 1023), "datatype is not float64 LE")
    need(lay[0] == 3 and lay[1] == 2, f"layout v{lay[0]} class {lay[1]} is not v3 chunked")
    nd = lay[2]
    need(nd == len(dims) + 1, "layout dimensionality")
    cbt = struct.unpack_from("<Q", lay, 3)[0]
    cd = struct.unpack_from(f"<{nd}I", lay, 11)
    need(cd[-1] == 8, "chunk element size")
    cshape = tuple(cd[:-1])
    cbytes = 8 * math.prod(cshape)

    ct = rd(cbt, 24)
    need(ct[:4] == b"TREE" and ct[4] == 1, "no chunk B-tree")
    need(ct[5] == 0, "chunk B-tree must be a single leaf")
    need(struct.unpack_from("<QQ", ct, 8) == (NONE, NONE), "chunk B-tree siblings")
    used = struct.unpack_from("<H", ct, 6)[0]
    ksz = 8 + 8 * nd
    chunks = {}
    for e in range(used):
        ent = rd(cbt + 24 + e * (ksz + 8), ksz + 8)
        size, mask = struct.unpack_from("<II", ent, 0)
        offs = struct.unpack_from(f"<{nd}Q", ent, 8)
        addr = struct.unpack_from("<Q", ent, ksz)[0]
        need(size == cbytes and mask == 0, f"chunk {offs} stored size {size} mask {mask}")
        chunks[offs[:-1]] = addr
    want = {(a, b, c) for a in range(0, dims[0], cshape[0]) for b in range(0, dims[1], cshape[1])
            for c in range(0, dims[2], cshape[2])}
    need(set(chunks) == want and len(chunks) == len(want), "chunks do not cover the dataspace")
    occ = sorted((a, a + cbytes) for a in chunks.values())
    need(all(x[1] <= y[0] for x, y in zip(occ, occ[1:])), "chunks overlap")
    need(occ[-1][1] <= file_size, "chunk past EOF")
    for lo, hi in spans:
        need(all(hi <= a or lo >= b for a, b in occ), f"metadata [{lo},{hi}) inside chunk data")
    return {"dims": tuple(dims), "chunk_shape": cshape, "chunks": chunks}


def window_pieces(info, lo, hi):
    cs = info["chunk_shape"]
    need(cs[0] == info["dims"][0], "chunks do not span axis 0")
    plane = cs[1] * cs[2] * 8
    return [(k, a + lo * plane, (hi - lo) * plane) for k, a in sorted(info["chunks"].items())]


def reassemble(info, lo, hi, by_start):
    """Different loop order from the build: walk output rows, find the source chunk per half-row."""
    d0, d1, d2 = info["dims"]
    cs = info["chunk_shape"]
    pieces = {k: by_start[s] for k, s, _n in window_pieces(info, lo, hi)}
    out = []
    for i in range(hi - lo):
        for j in range(d1):
            j0, jl = (j // cs[1]) * cs[1], j % cs[1]
            for k0 in range(0, d2, cs[2]):
                p = pieces[(0, j0, k0)]
                start = ((i * cs[1] + jl) * cs[2]) * 8
                out.append(p[start:start + cs[2] * 8])
    return b"".join(out)


def parse_xdmf_times(path):
    text = Path(path).read_text(encoding="ascii")
    return {f: float(t) for t, f in re.findall(
        r'<Time TimeType="Single" Value="\s*([0-9.E+-]+)\s*"/>.*?<Attribute Name="temperature\[K\]"[^>]*>\s*'
        r'<DataItem Dimensions="\s*512\s+512\s+512\s*" NumberType="Float" Precision="8" Format="HDF">\s*(temp\d{4}\.hdf):/funs',
        text, re.S)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    recipe, root = Path(a.recipe), Path(a.data_root)
    dl = root / "downloads" / DATASET_ID
    rows = list(csv.DictReader(open(recipe / "files.tsv", encoding="utf-8"), delimiter="\t"))
    need([int(r["snapshot"]) for r in rows] == list(range(1, 11)), "files.tsv must list snapshots 1..10")
    xtimes = parse_xdmf_times(dl / "fs3d.xmf")
    need(sorted(xtimes) == [f"temp{n:04d}.hdf" for n in range(10)], f"fs3d.xmf temperature grids {sorted(xtimes)}")
    index = [json.loads(line) for line in open(root / "index" / DATASET_ID / "samples.jsonl", encoding="utf-8")]
    need(len(index) == len(rows), f"index has {len(index)} rows, files.tsv {len(rows)}")
    by_name = {r["source_file"]: r for r in index}
    need(len(by_name) == len(index), "duplicate source files in index")

    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    files_on_disk = sorted(p.name for p in sample_dir.iterdir())
    nvals = (HI - LO) * N1 * N2
    total_bytes = total_vals = 0
    digests = set()
    for r in rows:
        name = r["filename"]
        rec = by_name.get(name)
        need(rec is not None, f"{name} missing from index")
        stem = name[:-4]
        head = (dl / f"{stem}.head.bin").read_bytes()
        tail = (dl / f"{stem}.tail.bin").read_bytes()
        need(len(head) == HEAD and len(tail) == TAIL, f"{name}: head/tail sizes")
        need(re.search(rb"temperature\s+\[K\]", head) is not None, f"{name}: info attribute is not temperature [K]")
        segs = [(0, head), (FILE_SIZE - TAIL, tail)]
        info = locate(segs, FILE_SIZE)
        need(info["dims"] == (512, 512, 512), f"{name}: dims {info['dims']}")
        pcs = window_pieces(info, LO, HI)
        by_start = {}
        for _k, s, n in pcs:
            pb = (dl / f"{stem}.r{s}_{n}.bin").read_bytes()
            need(len(pb) == n, f"{name}: piece at {s} has {len(pb)} bytes != {n}")
            by_start[s] = pb
        expect = reassemble(info, LO, HI, by_start)
        sp = root / rec["sample_path"]
        got = sp.read_bytes()
        need(got == expect, f"{name}: sample differs from the re-derived source window")
        need(len(got) == nvals * 8 == rec["sample_size_bytes"] and rec["value_count"] == nvals, f"{name}: size")
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                          ("bit_width", 64), ("endianness", "little"), ("element_size_bytes", 8),
                          ("float_format", "ieee754")):
            need(rec.get(key) == want, f"{name}: index {key}={rec.get(key)!r}")
        digest = hashlib.sha256(got).hexdigest()
        need(rec["sha256"] == digest, f"{name}: sha256 mismatch")
        need(digest not in digests, f"{name}: duplicate sample")
        digests.add(digest)

        v = array.array("d")
        v.frombytes(got)
        if sys.byteorder != "little":
            v.byteswap()
        need(all(math.isfinite(x) for x in v), f"{name}: non-finite value")
        vmin, vmax = min(v), max(v)
        need(T_MIN <= vmin and vmax <= T_MAX, f"{name}: values [{vmin},{vmax}] outside [{T_MIN},{T_MAX}] K")
        need(rec["min"] == vmin and rec["max"] == vmax, f"{name}: index min/max {rec['min']},{rec['max']} != {vmin},{vmax}")
        bits = sorted(memoryview(got).cast("Q"))
        distinct, top, run = 1, 1, 1
        for x, y in zip(bits, bits[1:]):
            if x == y:
                run += 1
            else:
                distinct += 1
                top = max(top, run)
                run = 1
        top = max(top, run)
        del bits
        need(rec["distinct_values"] == distinct, f"{name}: distinct {distinct} != index {rec['distinct_values']}")
        need(rec["top_value_count"] == top, f"{name}: top value count {top} != index {rec['top_value_count']}")
        need(top < 0.8 * nvals, f"{name}: one value holds {top / nvals:.1%} of the sample")
        need(distinct >= 10000, f"{name}: only {distinct} distinct values")
        plane = N1 * N2
        for p in range(HI - LO):
            seg = v[p * plane:(p + 1) * plane]
            need(min(seg) != max(seg), f"{name}: plane {LO + p} is constant")
        if name in xtimes:
            need(abs(rec["time_s"] - xtimes[name]) <= 1e-12 * xtimes[name], f"{name}: time {rec['time_s']} != fs3d.xmf {xtimes[name]}")
        print(f"verify ok {name} t={rec['time_s']:.6e}s min={vmin:.6f} max={vmax:.6f} distinct={distinct} "
              f"top_share={top / nvals:.4f}")
        total_bytes += len(got)
        total_vals += nvals

    need(files_on_disk == sorted(Path(r["sample_path"]).name for r in index), "unexpected files in the sample directory")
    man = open(recipe / "manifest.toml", encoding="utf-8").read()
    sc = int(re.search(r"^sample_count\s*=\s*(\d+)", man, re.M).group(1))
    tb = int(re.search(r"^total_size_bytes\s*=\s*(\d+)", man, re.M).group(1))
    need(sc == len(index) and tb == total_bytes, f"manifest sample_count/total_size_bytes {sc}/{tb} != {len(index)}/{total_bytes}")
    print(f"verify done samples={len(index)} values={total_vals} bytes={total_bytes}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except VerifyError as exc:
        raise SystemExit(f"FATAL: {exc}")
