#!/usr/bin/env python3
"""Independent verification of the AbacusSummit halo N samples.

Does not import the build decoder. For every pinned box it:
  - checks the sample file size (4 * n_halos) and that MD5(sample) equals the
    pinned ASDF block checksum (which is the MD5 of the decoded array);
  - re-parses the downloaded ASDF block with its own struct code and, for every
    blosc block, compares the zstd-decompressed (or stored) stream with the
    forward byte-shuffle of the corresponding slice of the sample;
  - recomputes min/max/distinct/top share and the u16-overflow count, and
    rejects min < 35 (MinL1HaloNP; also excludes zeros), max <= 65535,
    fewer than 1000 distinct values, or one value >= 80 % of a sample;
  - checks every index row field and the manifest sample_count/total_size.
"""
import argparse
import collections
import csv
import hashlib
import json
import os
import struct
import sys
import tomllib
from compression import zstd

DATASET_ID = "desi_abacussummit_small_compaso_halo_npart_u32"
SERIES_ID = "compaso_l1_halo_npart_u32"


def fail(msg):
    sys.exit("FATAL: " + msg)


def shuffled(seg, ts):
    ne = len(seg) // ts
    body = ne * ts
    return b"".join(bytes(seg[j:body:ts]) for j in range(ts)) + bytes(seg[body:])


def check_block_against_sample(blk, sample, box):
    if blk[0:4] != b"\xd3BLK" or struct.unpack(">H", blk[4:6])[0] != 48:
        fail(f"{box}: bad ASDF block header")
    comp = blk[10:14]
    alloc, used, dsize = struct.unpack(">QQQ", blk[14:38])
    if comp != b"blsc" or dsize != len(sample) or len(blk) != 54 + alloc:
        fail(f"{box}: block header comp={comp!r} data_size={dsize} alloc={alloc}")
    pay = memoryview(blk)[54:54 + used]
    p = 0
    o = 0  # offset into the decoded array / sample
    streams = 0
    while p < len(pay):
        flen = int.from_bytes(pay[p:p + 4], "big")
        ch = pay[p + 4:p + 4 + flen]
        p += 4 + flen
        ver, _, flags, ts = ch[0], ch[1], ch[2], ch[3]
        nbytes, bsize, cbytes = struct.unpack("<III", ch[4:16])
        if cbytes != flen or ts != 4 or flags & 0x04:
            fail(f"{box}: unexpected blosc chunk header")
        if flags & 0x02:
            if bytes(ch[16:16 + nbytes]) != bytes(sample[o:o + nbytes]):
                fail(f"{box}: memcpy chunk mismatch at {o}")
            o += nbytes
            continue
        nblk = -(-nbytes // bsize)
        starts = struct.unpack(f"<{nblk}I", ch[16:16 + 4 * nblk])
        for b in range(nblk):
            size = min(bsize, nbytes - b * bsize)
            seg = sample[o + b * bsize:o + b * bsize + size]
            ref = shuffled(seg, ts) if (flags & 0x01) else bytes(seg)
            last_partial = size != bsize
            ns = ts if (not (flags & 0x10) and not last_partial and size % ts == 0) else 1
            ne = size // ns
            q = starts[b]
            for k in range(ns):
                cs = struct.unpack("<i", ch[q:q + 4])[0]
                q += 4
                part = ref[k * ne:(k + 1) * ne]
                if cs == ne:
                    got = bytes(ch[q:q + cs])
                elif cs < 0:
                    got = bytes([(-cs) & 0xFF]) * ne
                    cs = 0
                else:
                    got = zstd.decompress(bytes(ch[q:q + cs]))
                q += cs
                if got != part:
                    fail(f"{box}: blosc stream mismatch at array offset {o + b * bsize}")
                streams += 1
        o += nbytes
    if o != len(sample):
        fail(f"{box}: decoded length {o} != sample length {len(sample)}")
    return streams


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--pins", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    root = a.data_root
    pins = list(csv.DictReader(open(a.pins), delimiter="\t"))
    man = tomllib.load(open(a.manifest, "rb"))
    series = [s for s in man["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series " + SERIES_ID)
    ms = series[0]
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(line) for line in open(idx_path)]
    if len(rows) != len(pins):
        fail(f"index rows {len(rows)} != pinned boxes {len(pins)}")
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    expect_files = {f"{r['box']}_z0.500.u32" for r in pins}
    if set(os.listdir(sdir)) != expect_files:
        fail("sample directory contents differ from pinned boxes")
    total_bytes = 0
    total_vals = 0
    sizes = []
    for pin, row in zip(pins, rows):
        box = pin["box"]
        n = int(pin["n_halos"])
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{box}_z0.500.u32"
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
                "element_size_bytes": 4, "sample_size_bytes": 4 * n, "value_count": n}
        for k, v in want.items():
            if row.get(k) != v:
                fail(f"{box}: index field {k}={row.get(k)!r}, expected {v!r}")
        sample = open(os.path.join(root, rel), "rb").read()
        if len(sample) != 4 * n:
            fail(f"{box}: sample size {len(sample)} != {4 * n}")
        if hashlib.md5(sample).hexdigest() != pin["block_md5"]:
            fail(f"{box}: sample MD5 != pinned ASDF block checksum")
        blk = open(os.path.join(root, "downloads", DATASET_ID, f"{box}.N.block"), "rb").read()
        nstreams = check_block_against_sample(blk, memoryview(sample), box)
        vals = struct.unpack(f"<{n}I", sample)
        mn, mx = min(vals), max(vals)
        cnt = collections.Counter(vals)
        top_val, top_n = cnt.most_common(1)[0]
        above = sum(c for v, c in cnt.items() if v > 65535)
        if mn < 35:
            fail(f"{box}: min {mn} < 35")
        if mx <= 65535:
            fail(f"{box}: max {mx} <= 65535")
        if len(cnt) < 1000 or top_n / n >= 0.80:
            fail(f"{box}: degenerate distinct={len(cnt)} top share={top_n / n:.3f}")
        for k, v in (("min", mn), ("max", mx), ("distinct_values", len(cnt)),
                     ("values_above_65535", above), ("most_common_value", top_val)):
            if row.get(k) != v:
                fail(f"{box}: index {k}={row.get(k)!r} but recomputed {v!r}")
        total_bytes += len(sample)
        total_vals += n
        sizes.append(n)
        print(f"verified box={box} n={n} min={mn} max={mx} distinct={len(cnt)} above_u16={above} "
              f"streams={nstreams}")
    if ms["sample_count"] != len(pins) or ms["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {ms['sample_count']}/{ms['total_size_bytes']} "
             f"!= realized {len(pins)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1,000,000,000 bytes")
    sizes.sort()
    median = sizes[len(sizes) // 2]
    if median < 1000:
        fail("median sample below 1000 values")
    print(f"verify_ok samples={len(pins)} values={total_vals} bytes={total_bytes} median_values={median}")


if __name__ == "__main__":
    main()
