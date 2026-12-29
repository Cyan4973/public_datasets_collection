#!/usr/bin/env python3
"""Independent verification of darus_fs3d_fc72_heated_caf2_droplet_pressure_f64.

Shares no code with fs3d_h5.py / fs3d_build.py.  For every snapshot listed in
files.tsv it re-checks the whole downloaded presNNNN.hdf against the pinned
Dataverse MD5, re-locates /funs with its own minimal HDF5 walk (superblock ->
root group B-tree -> SNOD -> dataset object header -> chunked layout -> chunk
B-tree), rebuilds the fluid block z = 80..255 directly from the chunks with its
own loop (output-row driven, the build is chunk driven), byte-compares it with
the written sample, checks that the excluded solid layers z = 0..79 are
bitwise +0.0 and that the fluid block starts at the first nonzero layer,
recomputes every statistic and checks it against the index and the manifest.

Rejects: non-finite values, |p| > 5e4 g/(cm s^2), a single value holding
>= 80 % of a sample, fewer than 100,000 distinct values, a constant plane,
duplicate samples, count/size/MD5 mismatches.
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

DATASET_ID = "darus_fs3d_fc72_heated_caf2_droplet_pressure_f64"
SERIES_ID = "fs3d_fc72_caf2_fluid_pressure_f64"
FILE_SIZE = 33559536
D0, D1, D2 = 256, 128, 128
SOLID = 80
P_ABS_MAX = 5.0e4
MIN_DISTINCT = 100000
SNAPSHOTS = list(range(2, 51, 2))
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




def fluid_block(info, blob, lo=SOLID):
    """Walk output rows (z, y) of [lo, d0) and copy each x-run from the chunk that holds it."""
    d0, d1, d2 = info["dims"]
    c0, c1, c2 = info["chunk_shape"]
    cb = 8 * c0 * c1 * c2
    out = []
    for z in range(lo, d0):
        for y in range(d1):
            for x0 in range(0, d2, c2):
                a = info["chunks"][((z // c0) * c0, (y // c1) * c1, x0)]
                need(a + cb <= len(blob), "chunk beyond file")
                s = a + (((z % c0) * c1 + (y % c1)) * c2) * 8
                out.append(blob[s:s + c2 * 8])
    return b"".join(out)


def check_solid(info, blob, solid=SOLID):
    """Every chunk slab with z < solid must be all zero bytes (bitwise +0.0)."""
    c0, c1, c2 = info["chunk_shape"]
    slab = c1 * c2 * 8
    for (i0, _j0, _k0), addr in info["chunks"].items():
        for il in range(c0):
            if i0 + il < solid:
                s = addr + il * slab
                need(blob[s:s + slab].count(0) == slab, f"solid layer z={i0 + il} is not all +0.0")


def check_first_fluid_plane(vals):
    need(all(x != 0.0 for x in vals), "first fluid plane contains exact zeros (solid boundary misplaced)")


def parse_xdmf_times(path):
    text = Path(path).read_text(encoding="ascii")
    return {f: float(t) for t, f in re.findall(
        r'<Time TimeType="Single" Value="\s*([0-9.E+-]+)\s*"/>(?:(?!<Time ).)*?<Attribute Name="pressure\[g/cm s\^2\]"[^>]*>\s*'
        r'<DataItem Dimensions="\s*256\s+128\s+128\s*" NumberType="Float" Precision="8" Format="HDF">\s*(pres\d{4}\.hdf):/funs',
        text, re.S)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    recipe, root = Path(a.recipe), Path(a.data_root)
    dl = root / "downloads" / DATASET_ID
    rows = list(csv.DictReader(open(recipe / "files.tsv", encoding="utf-8"), delimiter="\t"))
    need([int(r["snapshot"]) for r in rows] == SNAPSHOTS, "files.tsv must list snapshots 2, 4, ..., 50")
    xtimes = parse_xdmf_times(dl / "fs3d.xmf")
    need(sorted(xtimes) == [f"pres{n:04d}.hdf" for n in range(51)], f"fs3d.xmf pressure grids {sorted(xtimes)[:3]}...")
    index = [json.loads(line) for line in open(root / "index" / DATASET_ID / "samples.jsonl", encoding="utf-8")]
    need(len(index) == len(rows), f"index has {len(index)} rows, files.tsv {len(rows)}")
    by_name = {r["source_file"]: r for r in index}
    need(len(by_name) == len(index), "duplicate source files in index")

    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    files_on_disk = sorted(p.name for p in sample_dir.iterdir())
    nvals = (D0 - SOLID) * D1 * D2
    plane = D1 * D2
    total_bytes = total_vals = 0
    digests = set()
    prev_t = -1.0
    for r in rows:
        name = r["filename"]
        rec = by_name.get(name)
        need(rec is not None, f"{name} missing from index")
        blob = (dl / name).read_bytes()
        need(len(blob) == FILE_SIZE == int(r["size_bytes"]), f"{name}: {len(blob)} bytes")
        need(hashlib.md5(blob).hexdigest() == r["md5"], f"{name}: MD5 differs from the pinned Dataverse MD5")
        need(re.search(rb"pressure\s+\[g/cm s\^2\]", blob[:8192]) is not None, f"{name}: info attribute is not pressure")
        info = locate([(0, blob)], FILE_SIZE)
        need(info["dims"] == (D0, D1, D2), f"{name}: dims {info['dims']}")
        try:
            check_solid(info, blob)
        except VerifyError as exc:
            raise VerifyError(f"{name}: {exc}")
        expect = fluid_block(info, blob)
        sp = root / rec["sample_path"]
        got = sp.read_bytes()
        need(got == expect, f"{name}: sample differs from the re-derived source fluid block")
        need(len(got) == nvals * 8 == rec["sample_size_bytes"] and rec["value_count"] == nvals, f"{name}: size")
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                          ("bit_width", 64), ("endianness", "little"), ("element_size_bytes", 8),
                          ("float_format", "ieee754"), ("source_file_md5", r["md5"])):
            need(rec.get(key) == want, f"{name}: index {key}={rec.get(key)!r}")
        digest = hashlib.sha256(got).hexdigest()
        need(rec["sha256"] == digest, f"{name}: sha256 mismatch")
        need(digest not in digests, f"{name}: duplicate sample")
        digests.add(digest)

        v = array.array("d")
        v.frombytes(got)
        if sys.byteorder != "little":
            v.byteswap()
        need(all(math.isfinite(x) and -P_ABS_MAX <= x <= P_ABS_MAX for x in v), f"{name}: non-finite or out-of-envelope value")
        try:
            check_first_fluid_plane(v[:plane])
        except VerifyError as exc:
            raise VerifyError(f"{name}: {exc}")
        vmin, vmax = min(v), max(v)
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
        need(distinct >= MIN_DISTINCT, f"{name}: only {distinct} distinct values")
        for p in range(D0 - SOLID):
            seg = v[p * plane:(p + 1) * plane]
            need(min(seg) != max(seg), f"{name}: plane z={SOLID + p} is constant")
        t_attr = rec["time_s"]
        need(abs(t_attr - xtimes[name]) <= 1e-12 * xtimes[name], f"{name}: time {t_attr} != fs3d.xmf {xtimes[name]}")
        need(struct.pack("<d", t_attr) in blob[:8192],
             f"{name}: index time_s not found as the file's t attribute")
        need(t_attr > prev_t, f"{name}: time not increasing")
        prev_t = t_attr
        print(f"verify ok {name} t={t_attr:.6e}s min={vmin:.6g} max={vmax:.6g} distinct={distinct} "
              f"top_share={top / nvals:.6f}", flush=True)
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
