#!/usr/bin/env python3
"""Independent verification of the AbacusSummit LightCone0 heal pixel samples.

Does not import the build decoder. For every pinned box it:
  - checks the sample size (4 * n_values) and MD5(sample) == pinned ASDF block
    checksum (the MD5 of the decoded uint32 array);
  - re-parses the downloaded ASDF file with its own code (YAML ndarray
    declaration, single block at the pinned tree offset, block index tail) and,
    for every blosc block, compares the zstd-decompressed (or stored) stream with
    the FORWARD bit shuffle of the corresponding slice of the sample when the
    block (full or final partial) holds a multiple of 8 elements, else the raw
    slice (c-blosc 1.x bitshuffle() memcpys blocks whose byte size is not a
    multiple of 8*typesize);
  - recomputes min/max/distinct/top share/zero-delta and descent counts and
    rejects pixels >= 12*16384^2, max <= 65535, < 1000 distinct values, one value
    >= 80 %, constant samples, or a stream with no slab structure;
  - checks every index row field and the manifest sample_count/total_size.
"""
import argparse
import collections
import csv
import hashlib
import json
import operator
import os
import struct
import sys
import tomllib
from compression import zstd

DATASET_ID = "desi_abacussummit_base_lightcone_heal_pixel_u32"
SERIES_ID = "lightcone0_particle_healpix_pixel_u32"
NPIX = 12 * 16384 * 16384


def fail(msg):
    sys.exit("FATAL: " + msg)


def fwd_bitshuffle(seg):
    """Forward bit shuffle of one block of uint32 (typesize 4)."""
    n = (len(seg) // 4) & ~7
    m = n // 8
    rows = []
    if n:
        k01 = int.from_bytes(b"\x01" * n, "little")
        k03 = int.from_bytes(bytes.fromhex("0300030003000300") * m, "little")
        k0f = int.from_bytes(bytes.fromhex("0f0000000f000000") * m, "little")
        kff = int.from_bytes(bytes.fromhex("ff00000000000000") * m, "little")
        for b in range(4):
            x = int.from_bytes(bytes(seg[b:4 * n:4]), "little")
            for k in range(8):
                y = (x >> k) & k01           # bit k of byte j at bit 8j
                y = (y | (y >> 7)) & k03     # gather 8 bits of each 64-bit word into its low byte
                y = (y | (y >> 14)) & k0f
                y = (y | (y >> 28)) & kff
                rows.append(y.to_bytes(n, "little")[0::8])
    return b"".join(rows) + bytes(seg[4 * n:])


def check_file_against_sample(buf, sample, pin):
    box = pin["box"]
    t = int(pin["tree_bytes"])
    tree = buf[:t].decode("utf-8")
    decl = ("  heal: !core/ndarray-1.0.0\n    source: 0\n    datatype: uint32\n    byteorder: little\n"
            f"    shape: [{pin['n_values']}]\n")
    if not tree.startswith("#ASDF 1.0.0") or decl not in tree or tree.count("!core/ndarray") != 1:
        fail(f"{box}: ASDF tree does not declare exactly data.heal uint32 little [{pin['n_values']}]")
    if f"  SimName: {box}\n" not in tree or "  FullStepNumber: 440\n" not in tree:
        fail(f"{box}: tree header SimName/FullStepNumber mismatch")
    blk = buf[t:t + 54]
    if blk[:4] != b"\xd3BLK" or struct.unpack(">H", blk[4:6])[0] != 48 or blk[10:14] != b"blsc":
        fail(f"{box}: bad ASDF block header")
    alloc, used, dsize = struct.unpack(">QQQ", blk[14:38])
    if dsize != len(sample) or blk[38:54].hex() != pin["block_md5"] or \
            alloc != int(pin["allocated_size"]) or used != int(pin["used_size"]):
        fail(f"{box}: block header fields differ from pins")
    tail = buf[t + 54 + alloc:].decode("ascii")
    if tail != f"#ASDF BLOCK INDEX\n%YAML 1.1\n---\n- {t}\n...\n":
        fail(f"{box}: unexpected block index tail {tail!r}")
    pay = memoryview(buf)[t + 54:t + 54 + used]
    p = 0
    o = 0
    streams = unshuffled = 0
    while p < len(pay):
        flen = int.from_bytes(pay[p:p + 4], "big")
        ch = pay[p + 4:p + 4 + flen]
        p += 4 + flen
        flags, ts = ch[2], ch[3]
        nbytes, bsize, cbytes = struct.unpack("<III", ch[4:16])
        if cbytes != flen or ts != 4 or (flags & 0x01):
            fail(f"{box}: unexpected blosc chunk header flags={flags:#x} ts={ts}")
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
            last_partial = size != bsize
            if (flags & 0x04) and size % 32 == 0:
                ref = fwd_bitshuffle(seg)
            else:
                ref = bytes(seg)
                unshuffled += 1
            ns = 4 if (not (flags & 0x10) and not last_partial and size % 4 == 0) else 1
            ne = size // ns
            q = starts[b]
            for k in range(ns):
                cs = struct.unpack("<i", ch[q:q + 4])[0]
                q += 4
                if cs == ne:
                    got = bytes(ch[q:q + cs])
                elif cs < 0:
                    got = bytes([(-cs) & 0xFF]) * ne
                    cs = 0
                else:
                    got = zstd.decompress(bytes(ch[q:q + cs]))
                q += cs
                if got != ref[k * ne:(k + 1) * ne]:
                    fail(f"{box}: blosc stream mismatch at array offset {o + b * bsize}")
                streams += 1
        o += nbytes
    if o != len(sample):
        fail(f"{box}: decoded length {o} != sample length {len(sample)}")
    return streams, unshuffled


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--pins", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    if sys.byteorder != "little":
        fail("big-endian host not supported")
    root = a.data_root
    pins = list(csv.DictReader(open(a.pins), delimiter="\t"))
    if len(pins) != 25 or [p["box"] for p in pins] != [f"AbacusSummit_base_c000_ph{i:03d}" for i in range(25)]:
        fail("pins must be exactly AbacusSummit_base_c000_ph000..ph024")
    man = tomllib.load(open(a.manifest, "rb"))
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series " + SERIES_ID)
    rows = [json.loads(line) for line in open(os.path.join(root, "index", DATASET_ID, "samples.jsonl"))]
    if len(rows) != len(pins):
        fail(f"index rows {len(rows)} != pins {len(pins)}")
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    if set(os.listdir(sdir)) != {f"{p['box']}_LightCone0_Step0440.u32" for p in pins}:
        fail("sample directory contents differ from pinned boxes")
    total_bytes = total_vals = 0
    sizes = []
    gmax = 0
    for pin, row in zip(pins, rows):
        box = pin["box"]
        n = int(pin["n_values"])
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{box}_LightCone0_Step0440.u32"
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
        buf = open(os.path.join(root, "downloads", DATASET_ID,
                                f"{box}_LightCone0_heal_Step0440.asdf"), "rb").read()
        if len(buf) != int(pin["file_bytes"]):
            fail(f"{box}: download size differs from pin")
        streams, unshuffled = check_file_against_sample(buf, memoryview(sample), pin)
        v = memoryview(sample).cast("I")
        mn, mx = min(v), max(v)
        cnt = collections.Counter(v)
        top_val, top_n = cnt.most_common(1)[0]
        zeros = sum(map(operator.eq, v[1:], v[:-1]))
        desc = sum(map(operator.lt, v[1:], v[:-1]))
        if mx >= NPIX:
            fail(f"{box}: pixel {mx} >= 12*16384^2")
        if mx <= 65535 or mn == mx:
            fail(f"{box}: max {mx} / min {mn} not an honest uint32 stream")
        if len(cnt) < 1000 or top_n / n >= 0.80:
            fail(f"{box}: degenerate distinct={len(cnt)} top share={top_n / n:.3f}")
        if desc < 1 or zeros + desc >= n - 1:
            fail(f"{box}: no per-slab sorted structure (zeros={zeros}, descents={desc})")
        for k, val in (("min", mn), ("max", mx), ("distinct_values", len(cnt)),
                       ("most_common_value", top_val), ("most_common_share", round(top_n / n, 6)),
                       ("zero_delta_count", zeros), ("descent_count", desc)):
            if row.get(k) != val:
                fail(f"{box}: index {k}={row.get(k)!r} but recomputed {val!r}")
        total_bytes += len(sample)
        total_vals += n
        sizes.append(n)
        gmax = max(gmax, mx)
        print(f"verified box={box} n={n} min={mn} max={mx} distinct={len(cnt)} "
              f"zero_delta={zeros / n:.4f} descents={desc} streams={streams} unshuffled_blocks={unshuffled}")
    if prim[0]["sample_count"] != len(pins) or prim[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {prim[0]['sample_count']}/{prim[0]['total_size_bytes']} "
             f"!= realized {len(pins)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1,000,000,000 bytes")
    sizes.sort()
    if sizes[len(sizes) // 2] < 1000:
        fail("median sample below 1000 values")
    print(f"verify_ok samples={len(pins)} values={total_vals} bytes={total_bytes} "
          f"median_values={sizes[len(sizes) // 2]} max_pixel={gmax} bits={gmax.bit_length()}")


if __name__ == "__main__":
    main()
