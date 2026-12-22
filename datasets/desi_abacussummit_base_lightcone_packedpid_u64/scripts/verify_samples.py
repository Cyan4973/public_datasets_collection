#!/usr/bin/env python3
"""Independent verification of the AbacusSummit LightCone0 packedpid samples.

Does not import the build decoder. For every pinned box it:
  - checks the ASDF tree text declares exactly one ndarray, data.packedpid,
    uint64, little-endian, shape [n_values], source 0, plus SimName,
    FullStepNumber 460, ppd 6912.0 and the pinned Redshift;
  - checks the single ASDF block header (blsc, sizes, MD5) and block index tail
    against the pins;
  - re-decodes every blosc1 chunk with its own code: zstd streams, then an
    inverse bit shuffle implemented with per-bit byte translation tables
    (a different algorithm from the build's 64-bit spread trick), applied to
    blocks holding a multiple of 8 words (c-blosc 1.x rule), others raw;
  - requires MD5(decoded uint64[n]) == pinned ASDF block checksum and the
    decoded bytes to equal the sample bytes exactly;
  - recomputes, from the stored uint64 words with struct-based shifts (not the
    build's masks), min/max, distinct count, top share and the bit fields
    (lattice indices i/j/k < 6912, zero bits 15/31/47/59-63, tagged count,
    density-code range/distinct/top share), rejecting constant/degenerate
    streams with the same rules as the build;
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

DATASET_ID = "desi_abacussummit_base_lightcone_packedpid_u64"
SERIES_ID = "lightcone0_particle_packedpid_u64"
STEP = 460
TS = 8
PPD = 6912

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
    n = int(pin["n_values"])
    t = int(pin["tree_bytes"])
    tree = buf[:t].decode("utf-8")
    decl = ("  packedpid: !core/ndarray-1.0.0\n    source: 0\n    datatype: uint64\n    byteorder: little\n"
            f"    shape: [{n}]\n")
    if not tree.startswith("#ASDF 1.0.0") or decl not in tree or tree.count("!core/ndarray") != 1 \
            or "\ndata:\n  packedpid:" not in tree:
        fail(f"{box}: ASDF tree does not declare exactly data.packedpid uint64 little [{n}]")
    for need in (f"  SimName: {box}\n", f"  FullStepNumber: {STEP}\n", "  ppd: 6912.0\n",
                 f"  Redshift: {pin['redshift']}\n", "  OutputType: LightCone\n",
                 "  LightConeOrigins: [-990.0, -990.0, -990.0,"):
        if need not in tree:
            fail(f"{box}: tree header lacks {need.strip()!r}")
    blk = buf[t:t + 54]
    if blk[:4] != b"\xd3BLK" or struct.unpack(">H", blk[4:6])[0] != 48 or blk[10:14] != b"blsc":
        fail(f"{box}: bad ASDF block header")
    alloc, used, dsize = struct.unpack(">QQQ", blk[14:38])
    if dsize != 8 * n or blk[38:54].hex() != pin["block_md5"] or \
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
    if len(out) != 8 * n:
        fail(f"{box}: decoded length {len(out)} != {8 * n}")
    if hashlib.md5(out).hexdigest() != pin["block_md5"]:
        fail(f"{box}: MD5(decoded) != pinned ASDF block checksum")
    return bytes(out), chunks, unshuffled


def recompute(sample):
    """Field stats from the stored words, via 16-bit lanes (independent of the build's masks)."""
    n = len(sample) // 8
    lanes = memoryview(sample).cast("H")      # 4 little-endian u16 lanes per word
    lx, ly, lz, lt = lanes[0::4], lanes[1::4], lanes[2::4], lanes[3::4]
    xs = [h & 0x7FFF for h in lx]
    ys = [h & 0x7FFF for h in ly]
    zs = [h & 0x7FFF for h in lz]
    reserved = 0
    for h in lx:
        reserved |= h & 0x8000
    for h in ly:
        reserved |= h & 0x8000
    for h in lz:
        reserved |= h & 0x8000
    top = 0
    tagged = 0
    dcount = {}
    for h in lt:                               # bits 48-63: tag = bit 0, density = bits 1-10
        top |= h & 0xF800
        tagged += h & 1
        d = (h >> 1) & 0x3FF
        dcount[d] = dcount.get(d, 0) + 1
    words = memoryview(sample).cast("Q")
    wc = {}
    for w in words:
        wc[w] = wc.get(w, 0) + 1
    dkeys = sorted(dcount)
    return {"n": n, "min": min(words), "max": max(words), "distinct_values": len(wc),
            "top_share": max(wc.values()) / n,
            "x_index_min": min(xs), "x_index_max": max(xs), "y_index_min": min(ys), "y_index_max": max(ys),
            "z_index_min": min(zs), "z_index_max": max(zs), "gap_bits": reserved, "top_bits": top,
            "tagged_count": tagged, "density_code_min": dkeys[0], "density_code_max": dkeys[-1],
            "density_code_distinct": len(dkeys), "density_code_top_share": max(dcount.values()) / n}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--pins", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    if sys.byteorder != "little":
        fail("big-endian host not supported")
    # self-check of the independent unshuffle on a hand-built block
    nw = 24
    words = [(r * 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF for r in range(nw)]
    plain = struct.pack(f"<{nw}Q", *words)
    shuf = bytearray(len(plain))
    for j in range(nw):
        for byte in range(TS):
            for bit in range(8):
                if (plain[j * TS + byte] >> bit) & 1:
                    shuf[(byte * 8 + bit) * (nw // 8) + j // 8] |= 1 << (j % 8)
    if unshuffle(bytes(shuf), TS) != plain:
        fail("independent unshuffle self-check failed")
    # self-check of the lane-based field recompute on one known word
    w = 6911 | (17 << 16) | (4000 << 32) | (1 << 48) | (513 << 49)
    r = recompute(struct.pack("<Q", w))
    if (r["x_index_max"], r["y_index_max"], r["z_index_max"], r["tagged_count"], r["density_code_max"],
            r["gap_bits"], r["top_bits"]) != (6911, 17, 4000, 1, 513, 0, 0):
        fail("lane-based field recompute self-check failed")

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
    if set(os.listdir(sdir)) != {f"{p['box']}_LightCone0_Step{STEP:04d}_packedpid.u64" for p in pins}:
        fail("sample directory contents differ from pinned boxes")
    total_bytes = total_vals = 0
    sizes = []
    gmin, gmax = 1 << 64, 0
    for pin, row in zip(pins, rows):
        box = pin["box"]
        n = int(pin["n_values"])
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{box}_LightCone0_Step{STEP:04d}_packedpid.u64"
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                "numeric_kind": "uint", "bit_width": 64, "endianness": "little",
                "element_size_bytes": 8, "sample_size_bytes": 8 * n, "value_count": n,
                "source_box": box, "full_step_number": STEP, "light_cone": 0,
                "source_field": "data.packedpid", "redshift": float(pin["redshift"]),
                "asdf_block_md5": pin["block_md5"], "publisher_cksum": int(pin["publisher_cksum"])}
        for k, v in want.items():
            if row.get(k) != v:
                fail(f"{box}: index field {k}={row.get(k)!r}, expected {v!r}")
        sample = open(os.path.join(root, rel), "rb").read()
        if len(sample) != 8 * n:
            fail(f"{box}: sample size {len(sample)} != {8 * n}")
        if hashlib.md5(sample).hexdigest() != row.get("sample_md5") or row["sample_md5"] != pin["block_md5"]:
            fail(f"{box}: sample MD5 != index sample_md5 / pinned ASDF block checksum")
        buf = open(os.path.join(root, "downloads", DATASET_ID, f"{box}_LightCone0_pid_Step{STEP:04d}.asdf"),
                   "rb").read()
        if len(buf) != int(pin["file_bytes"]):
            fail(f"{box}: download size differs from pin")
        dec, chunks, unshuffled = decode(buf, pin)
        del buf
        if dec != sample:
            fail(f"{box}: sample != independently decoded packedpid array")
        del dec
        s = recompute(sample)
        for ax in "xyz":
            if not (0 <= s[f"{ax}_index_min"] <= s[f"{ax}_index_max"] < PPD) or \
                    s[f"{ax}_index_max"] - s[f"{ax}_index_min"] < 100:
                fail(f"{box}: {ax} lattice indices {s[f'{ax}_index_min']}..{s[f'{ax}_index_max']} invalid")
        if s["gap_bits"] or s["top_bits"]:
            fail(f"{box}: bits 15/31/47 ({s['gap_bits']:#x}) or 59-63 ({s['top_bits']:#x}) set")
        if not (0 < s["tagged_count"] < n):
            fail(f"{box}: tagged bit absent or universal ({s['tagged_count']})")
        if s["density_code_distinct"] < 50 or s["density_code_top_share"] >= 0.6 or s["density_code_max"] == 0:
            fail(f"{box}: degenerate density codes {s}")
        if s["min"] == s["max"] or s["distinct_values"] < 1000 or s["top_share"] >= 0.01:
            fail(f"{box}: degenerate word stream {s}")
        for k in ("min", "max", "distinct_values", "x_index_min", "x_index_max", "y_index_min", "y_index_max",
                  "z_index_min", "z_index_max", "tagged_count", "density_code_min", "density_code_max",
                  "density_code_distinct"):
            if row.get(k) != s[k]:
                fail(f"{box}: index {k}={row.get(k)!r} but recomputed {s[k]!r}")
        if row.get("reserved_bits_or") != 0 or row.get("blosc_chunks") != chunks or \
                row.get("unshuffled_blosc_blocks") != unshuffled:
            fail(f"{box}: index reserved/chunk fields differ from recomputation")
        total_bytes += len(sample)
        total_vals += n
        sizes.append(n)
        gmin, gmax = min(gmin, s["min"]), max(gmax, s["max"])
        print(f"verified box={box} n={n} word={s['min']}..{s['max']} x={s['x_index_min']}..{s['x_index_max']} "
              f"tagged={s['tagged_count']} dens_code={s['density_code_min']}..{s['density_code_max']} "
              f"({s['density_code_distinct']} distinct) distinct_words={s['distinct_values']} "
              f"chunks={chunks} unshuffled_blocks={unshuffled}")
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
