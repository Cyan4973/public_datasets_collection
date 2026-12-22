#!/usr/bin/env python3
"""Independent verification of the AbacusSummit LightCone0 rvint x-word samples.

Does not import the build decoder. For every pinned box it:
  - checks the ASDF tree text declares exactly one ndarray, data.rvint, int32,
    little-endian, shape [n_rows, 3], source 0, plus SimName/FullStepNumber;
  - checks the single ASDF block header (blsc, sizes, MD5) and block index tail
    against the pins;
  - re-decodes every blosc1 chunk with its own code: zstd streams, then an
    inverse bit shuffle implemented with per-bit byte translation tables
    (a different algorithm from the build's 64-bit spread trick), applied to
    blocks holding a multiple of 8 rows (c-blosc 1.x rule), others raw;
  - requires MD5(decoded int32[n, 3]) == pinned ASDF block checksum and the
    decoded column 0 to equal the sample bytes exactly;
  - recomputes min/max (from the stored int32), position (word >> 12) and
    velocity-code (word & 4095) ranges, distinct count and top share, rejecting
    constant/degenerate streams, positions outside +-520,000, positions beyond
    the LightCone0 shell bound, or words that do not use the upper bits;
  - checks every index row field and the manifest sample_count/total_size.
The whole-file POSIX cksum against the publisher's checksums.crc32 is checked
by verify.sh with coreutils cksum before this script runs.
"""
import argparse
import csv
import hashlib
import json
import os
import struct
import sys
import tomllib
from compression import zstd

DATASET_ID = "desi_abacussummit_base_lightcone_rvint_x_word_i32"
SERIES_ID = "lightcone0_particle_rvint_x_word_i32"
STEP = 1090
TS = 12

# T[i][k]: byte -> (bit i of byte) << k
_T = [[bytes(((v >> i) & 1) << k for v in range(256)) for k in range(8)] for i in range(8)]


def fail(msg):
    sys.exit("FATAL: " + msg)


def unshuffle(src, ts):
    nbytes = len(src)
    n = (nbytes // ts) & ~7
    out = bytearray(src)
    if not n:
        return bytes(out)
    m = n // 8
    plane = bytearray(n)
    for b in range(ts):
        rows = [bytes(src[(b * 8 + k) * m:(b * 8 + k + 1) * m]) for k in range(8)]
        for i in range(8):
            acc = 0
            for k in range(8):
                acc |= int.from_bytes(rows[k].translate(_T[i][k]), "little")
            plane[i::8] = acc.to_bytes(m, "little")
        out[b:n * ts:ts] = plane
    return bytes(out)


def decode(buf, pin):
    box = pin["box"]
    n = int(pin["n_rows"])
    t = int(pin["tree_bytes"])
    tree = buf[:t].decode("utf-8")
    decl = ("  rvint: !core/ndarray-1.0.0\n    source: 0\n    datatype: int32\n    byteorder: little\n"
            f"    shape: [{n}, 3]\n")
    if not tree.startswith("#ASDF 1.0.0") or decl not in tree or tree.count("!core/ndarray") != 1 \
            or "\ndata:\n  rvint:" not in tree:
        fail(f"{box}: ASDF tree does not declare exactly data.rvint int32 little [{n}, 3]")
    if f"  SimName: {box}\n" not in tree or f"  FullStepNumber: {STEP}\n" not in tree \
            or "  LightConeOrigins: [-990.0, -990.0, -990.0," not in tree:
        fail(f"{box}: tree header SimName/FullStepNumber/LightConeOrigins mismatch")
    blk = buf[t:t + 54]
    if blk[:4] != b"\xd3BLK" or struct.unpack(">H", blk[4:6])[0] != 48 or blk[10:14] != b"blsc":
        fail(f"{box}: bad ASDF block header")
    alloc, used, dsize = struct.unpack(">QQQ", blk[14:38])
    if dsize != 12 * n or blk[38:54].hex() != pin["block_md5"] or \
            alloc != int(pin["allocated_size"]) or used != int(pin["used_size"]):
        fail(f"{box}: block header fields differ from pins")
    tail = buf[t + 54 + alloc:].decode("ascii")
    if tail != f"#ASDF BLOCK INDEX\n%YAML 1.1\n---\n- {t}\n...\n":
        fail(f"{box}: unexpected block index tail {tail!r}")
    pay = memoryview(buf)[t + 54:t + 54 + used]
    out = bytearray()
    p = 0
    chunks = unshuffled = 0
    while p < len(pay):
        flen = int.from_bytes(pay[p:p + 4], "big")
        ch = pay[p + 4:p + 4 + flen]
        p += 4 + flen
        flags, ts = ch[2], ch[3]
        nbytes, bsize, cbytes = struct.unpack("<III", ch[4:16])
        if cbytes != flen or ts != TS or (flags & 0x01) or len(ch) != flen:
            fail(f"{box}: unexpected blosc chunk header flags={flags:#x} ts={ts}")
        chunks += 1
        if flags & 0x02:
            out += ch[16:16 + nbytes]
            continue
        nblk = -(-nbytes // bsize)
        starts = struct.unpack(f"<{nblk}I", ch[16:16 + 4 * nblk])
        for b in range(nblk):
            size = min(bsize, nbytes - b * bsize)
            last_partial = size != bsize
            ns = TS if (not (flags & 0x10) and not last_partial and size % TS == 0) else 1
            ne = size // ns
            q = starts[b]
            parts = []
            for _ in range(ns):
                cs = struct.unpack("<i", ch[q:q + 4])[0]
                q += 4
                if cs == ne:
                    parts.append(bytes(ch[q:q + cs]))
                elif cs < 0:
                    parts.append(bytes([(-cs) & 0xFF]) * ne)
                    cs = 0
                else:
                    parts.append(zstd.decompress(bytes(ch[q:q + cs])))
                q += cs
            seg = b"".join(parts)
            if len(seg) != size:
                fail(f"{box}: blosc block size mismatch")
            if (flags & 0x04) and (size // TS) % 8 == 0 and size >= 8 * TS:
                seg = unshuffle(seg, TS)
            elif flags & 0x04:
                unshuffled += 1
            out += seg
    if len(out) != 12 * n:
        fail(f"{box}: decoded length {len(out)} != {12 * n}")
    if hashlib.md5(out).hexdigest() != pin["block_md5"]:
        fail(f"{box}: MD5(decoded) != pinned ASDF block checksum")
    return out, chunks, unshuffled


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--pins", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    if sys.byteorder != "little":
        fail("big-endian host not supported")
    # self-check of the independent unshuffle on a hand-built block
    nrows = 16
    rows = [(r * 2654435761 + c * 40503) & 0xFFFFFFFF for r in range(nrows) for c in range(3)]
    plain = struct.pack(f"<{3 * nrows}I", *rows)
    shuf = bytearray(len(plain))
    for j in range(nrows):
        for byte in range(TS):
            for bit in range(8):
                if (plain[j * TS + byte] >> bit) & 1:
                    shuf[(byte * 8 + bit) * (nrows // 8) + j // 8] |= 1 << (j % 8)
    if unshuffle(bytes(shuf), TS) != plain:
        fail("independent unshuffle self-check failed")

    root = a.data_root
    pins = list(csv.DictReader(open(a.pins), delimiter="\t"))
    if len(pins) != 25 or [p["box"] for p in pins] != [f"AbacusSummit_base_c000_ph{i:03d}" for i in range(25)]:
        fail("pins must be exactly AbacusSummit_base_c000_ph000..ph024")
    if any(int(p["full_step"]) != STEP for p in pins):
        fail(f"all pins must be FullStepNumber {STEP}")
    man = tomllib.load(open(a.manifest, "rb"))
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series " + SERIES_ID)
    rows = [json.loads(line) for line in open(os.path.join(root, "index", DATASET_ID, "samples.jsonl"))]
    if len(rows) != len(pins):
        fail(f"index rows {len(rows)} != pins {len(pins)}")
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    if set(os.listdir(sdir)) != {f"{p['box']}_LightCone0_Step{STEP}_x.i32" for p in pins}:
        fail("sample directory contents differ from pinned boxes")
    total_bytes = total_vals = 0
    sizes = []
    gmin, gmax = 0, -(1 << 31)
    for pin, row in zip(pins, rows):
        box = pin["box"]
        n = int(pin["n_rows"])
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{box}_LightCone0_Step{STEP}_x.i32"
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                "numeric_kind": "int", "bit_width": 32, "endianness": "little",
                "element_size_bytes": 4, "sample_size_bytes": 4 * n, "value_count": n,
                "source_box": box, "full_step_number": STEP, "light_cone": 0,
                "asdf_block_md5": pin["block_md5"], "publisher_cksum": int(pin["publisher_cksum"])}
        for k, v in want.items():
            if row.get(k) != v:
                fail(f"{box}: index field {k}={row.get(k)!r}, expected {v!r}")
        sample = open(os.path.join(root, rel), "rb").read()
        if len(sample) != 4 * n:
            fail(f"{box}: sample size {len(sample)} != {4 * n}")
        if hashlib.md5(sample).hexdigest() != row.get("sample_md5"):
            fail(f"{box}: sample MD5 != index sample_md5")
        buf = open(os.path.join(root, "downloads", DATASET_ID, f"{box}_LightCone0_rv_Step{STEP}.asdf"), "rb").read()
        if len(buf) != int(pin["file_bytes"]):
            fail(f"{box}: download size differs from pin")
        dec, chunks, unshuffled = decode(buf, pin)
        del buf
        xcol = memoryview(dec).cast("i")[0::3]
        if xcol.tobytes() != sample:
            fail(f"{box}: sample != column 0 of the independently decoded rvint array")
        del dec, xcol
        v = memoryview(sample).cast("i")
        mn, mx = min(v), max(v)
        pmn, pmx = mn >> 12, mx >> 12
        vel_min = min(w & 4095 for w in v)
        vel_max = max(w & 4095 for w in v)
        distinct = len(set(v))
        bound = int((-990.0 + float(pin["coordinate_distance_hmpc"]) + 25.0) / 2000.0 * 1e6)
        if not (-520_000 <= pmn <= pmx <= 520_000) or pmx > bound:
            fail(f"{box}: positions {pmn}..{pmx} outside +-520000 or beyond shell bound {bound}")
        if mn == mx or distinct < 1000 or max(abs(mn), abs(mx)) < (1 << 30):
            fail(f"{box}: degenerate or low-magnitude stream min={mn} max={mx} distinct={distinct}")
        if pmx - pmn < 1000 or vel_max - vel_min < 100:
            fail(f"{box}: degenerate position/velocity fields")
        for k, val in (("min", mn), ("max", mx), ("pos_min", pmn), ("pos_max", pmx),
                       ("vel_code_min", vel_min), ("vel_code_max", vel_max), ("distinct_values", distinct),
                       ("blosc_chunks", chunks), ("unshuffled_blosc_blocks", unshuffled)):
            if row.get(k) != val:
                fail(f"{box}: index {k}={row.get(k)!r} but recomputed {val!r}")
        if row.get("most_common_share", 1.0) >= 0.80:
            fail(f"{box}: one value dominates")
        total_bytes += len(sample)
        total_vals += n
        sizes.append(n)
        gmin, gmax = min(gmin, mn), max(gmax, mx)
        print(f"verified box={box} n={n} word={mn}..{mx} pos={pmn}..{pmx} vel_code={vel_min}..{vel_max} "
              f"distinct={distinct} chunks={chunks} unshuffled_blocks={unshuffled}")
    if prim[0]["sample_count"] != len(pins) or prim[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {prim[0]['sample_count']}/{prim[0]['total_size_bytes']} "
             f"!= realized {len(pins)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1,000,000,000 bytes")
    sizes.sort()
    print(f"verify_ok samples={len(pins)} values={total_vals} bytes={total_bytes} "
          f"median_values={sizes[len(sizes) // 2]} word_range={gmin}..{gmax}")


if __name__ == "__main__":
    main()
