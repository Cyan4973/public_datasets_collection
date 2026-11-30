#!/usr/bin/env python3
"""Blosc1 (c-blosc 1.x, header version 2) LZ4 frame decoder for FAIR-MAST Zarr chunks.

Referenced copy of the accepted recipe's decoder
datasets/fairmast_xsx_tcam_soft_xray_f32/scripts/blosc_lz4.py (itself the
decoder of datasets/fairmast_rgb_bremsstrahlung_camera_u16/scripts/blosc_lz4.py
plus a typesize-4 float32 self-test block). The decode path is unchanged; the
only addition here is a typesize-8 float64 self-test block shaped like the
FAIR-MAST amm EFIT wall-model chunks (smooth full-mantissa doubles with an
exact-zero tail, typesize 8, split full blocks plus a leftover block).

Derived from the accepted decoders in
datasets/weatherbench2_era5_pressure_level_fields_f32/scripts/blosc_lz4.py (liblz4
via ctypes, split streams) and datasets/wohns_unified_genealogy_node_time_f64/
scripts/blosc1.py (strict frame checks, stored streams, leftover block), plus a
pure-Python LZ4 block decoder used as an independent cross-check by verify.sh.

Scope (anything else is rejected, never guessed):
  * 16-byte header <BBBBIII: version(2), versionlz, flags, typesize, nbytes,
    blocksize, cbytes; cbytes must equal the frame length
  * flags: bit0 byte-shuffle, bit1 memcpyed, bit4 dont-split; bit2 bitshuffle
    rejected; compressor code (bits 5-7) must be 1 (LZ4)
  * memcpyed frame: raw payload after the header
  * otherwise an int32 block-start table, then per block either one stream
    (dont-split, or the short leftover block) or `typesize` streams (split
    full blocks), each [int32 csize][payload]; csize equal to the raw stream
    size means a stored (memcpy'd) stream, otherwise an LZ4 block
  * byte-unshuffle per block over floor(bsize/typesize) elements; trailing
    bytes copied verbatim (c-blosc unshuffle_generic)
  * stream extents must tile the area after the block table exactly

Run `python3 blosc_lz4.py selftest` to exercise every path on synthetic frames.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import random
import struct
import sys

HEADER = struct.Struct("<BBBBIII")
FLAG_SHUFFLE = 0x01
FLAG_MEMCPYED = 0x02
FLAG_BITSHUFFLE = 0x04
FLAG_DONT_SPLIT = 0x10
LZ4_CODE = 1


class BloscError(ValueError):
    pass


_LIB = None


def _lib():
    global _LIB
    if _LIB is not None:
        return _LIB
    errors = []
    for name in (ctypes.util.find_library("lz4"), "/lib64/liblz4.so.1",
                 "/usr/lib64/liblz4.so.1", "/usr/lib/x86_64-linux-gnu/liblz4.so.1",
                 "liblz4.so.1"):
        if not name:
            continue
        try:
            lib = ctypes.CDLL(name)
        except OSError as exc:
            errors.append(f"{name}: {exc}")
            continue
        lib.LZ4_decompress_safe.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_int]
        lib.LZ4_decompress_safe.restype = ctypes.c_int
        lib.LZ4_compress_default.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_int]
        lib.LZ4_compress_default.restype = ctypes.c_int
        lib.LZ4_compressBound.argtypes = [ctypes.c_int]
        lib.LZ4_compressBound.restype = ctypes.c_int
        _LIB = lib
        return lib
    raise BloscError("unable to load liblz4: " + "; ".join(errors))


def lz4_block_decode_lib(src: bytes, expected: int) -> bytes:
    lib = _lib()
    dst = ctypes.create_string_buffer(expected)
    n = lib.LZ4_decompress_safe(src, dst, len(src), expected)
    if n != expected:
        raise BloscError(f"liblz4 decode returned {n}, expected {expected}")
    return dst.raw[:expected]


def lz4_block_decode_py(src: bytes, expected: int) -> bytes:
    """Pure-Python LZ4 block-format decoder (independent of liblz4)."""
    out = bytearray()
    i = 0
    n = len(src)
    while True:
        if i >= n:
            raise BloscError("LZ4 stream ended before final literal run")
        token = src[i]
        i += 1
        lit = token >> 4
        if lit == 15:
            while True:
                if i >= n:
                    raise BloscError("LZ4 truncated literal length")
                b = src[i]
                i += 1
                lit += b
                if b != 255:
                    break
        if i + lit > n:
            raise BloscError("LZ4 literal run overruns input")
        out += src[i:i + lit]
        i += lit
        if i == n:
            break
        if i + 2 > n:
            raise BloscError("LZ4 truncated match offset")
        off = src[i] | (src[i + 1] << 8)
        i += 2
        if off == 0 or off > len(out):
            raise BloscError(f"LZ4 invalid match offset {off}")
        mlen = token & 15
        if mlen == 15:
            while True:
                if i >= n:
                    raise BloscError("LZ4 truncated match length")
                b = src[i]
                i += 1
                mlen += b
                if b != 255:
                    break
        mlen += 4
        start = len(out) - off
        if off >= mlen:
            out += out[start:start + mlen]
        else:
            pat = bytes(out[start:])
            reps, rem = divmod(mlen, off)
            out += pat * reps + pat[:rem]
        if len(out) > expected:
            raise BloscError("LZ4 output exceeds expected size")
    if len(out) != expected:
        raise BloscError(f"LZ4 decoded {len(out)} bytes, expected {expected}")
    return bytes(out)


def unshuffle(block: bytes, typesize: int) -> bytes:
    n = len(block) // typesize
    if typesize <= 1 or n == 0:
        return bytes(block)
    out = bytearray(len(block))
    for j in range(typesize):
        out[j:n * typesize:typesize] = block[j * n:(j + 1) * n]
    out[n * typesize:] = block[n * typesize:]
    return bytes(out)


def shuffle(block: bytes, typesize: int) -> bytes:
    n = len(block) // typesize
    if typesize <= 1 or n == 0:
        return bytes(block)
    out = bytearray(len(block))
    for j in range(typesize):
        out[j * n:(j + 1) * n] = block[j:n * typesize:typesize]
    out[n * typesize:] = block[n * typesize:]
    return bytes(out)


def parse_header(frame: bytes) -> dict:
    if len(frame) < HEADER.size:
        raise BloscError("frame shorter than 16-byte header")
    v, vlz, flags, ts, nbytes, bsize, cbytes = HEADER.unpack_from(frame, 0)
    return {"version": v, "versionlz": vlz, "flags": flags, "typesize": ts,
            "nbytes": nbytes, "blocksize": bsize, "cbytes": cbytes, "compcode": flags >> 5}


def decode(frame: bytes, pure_python: bool = False) -> tuple[bytes, dict]:
    lz4 = lz4_block_decode_py if pure_python else lz4_block_decode_lib
    h = parse_header(frame)
    flags, ts, nbytes, bsize = h["flags"], h["typesize"], h["nbytes"], h["blocksize"]
    if h["version"] != 2:
        raise BloscError(f"unsupported blosc format version {h['version']}")
    if flags & FLAG_BITSHUFFLE:
        raise BloscError("bitshuffle frames are not supported")
    if flags & 0x08:
        raise BloscError(f"unknown flag bits 0x{flags:02x}")
    if h["cbytes"] != len(frame):
        raise BloscError(f"header cbytes {h['cbytes']} != frame length {len(frame)}")
    if ts < 1:
        raise BloscError("zero typesize")
    if flags & FLAG_MEMCPYED:
        if HEADER.size + nbytes != len(frame):
            raise BloscError("memcpyed frame length != 16 + nbytes")
        return bytes(frame[HEADER.size:]), h
    if h["compcode"] != LZ4_CODE:
        raise BloscError(f"compressor code {h['compcode']} is not LZ4")
    if nbytes == 0:
        return b"", h
    if bsize <= 0:
        raise BloscError("non-positive blocksize")
    nblocks = -(-nbytes // bsize)
    table_end = HEADER.size + 4 * nblocks
    if table_end > len(frame):
        raise BloscError("block-start table overruns frame")
    starts = struct.unpack_from(f"<{nblocks}I", frame, HEADER.size)
    out = bytearray()
    extents = []
    for b, start in enumerate(starts):
        this = bsize if (b < nblocks - 1 or nbytes % bsize == 0) else nbytes % bsize
        split = (not flags & FLAG_DONT_SPLIT) and this == bsize and ts > 1
        nstreams = ts if split else 1
        if this % nstreams:
            raise BloscError(f"block {b} size {this} not divisible into {nstreams} streams")
        ssize = this // nstreams
        pos = start
        if pos < table_end:
            raise BloscError(f"block {b} start {start} inside the header/table")
        parts = []
        for s in range(nstreams):
            if pos + 4 > len(frame):
                raise BloscError(f"block {b} stream {s} header overruns frame")
            (csize,) = struct.unpack_from("<i", frame, pos)
            if csize <= 0 or pos + 4 + csize > len(frame):
                raise BloscError(f"block {b} stream {s} invalid csize {csize}")
            payload = bytes(frame[pos + 4:pos + 4 + csize])
            parts.append(payload if csize == ssize else lz4(payload, ssize))
            pos += 4 + csize
        extents.append((start, pos))
        raw = b"".join(parts)
        if flags & FLAG_SHUFFLE:
            raw = unshuffle(raw, ts)
        out += raw
    cursor = table_end
    for s, e in sorted(extents):
        if s != cursor:
            raise BloscError(f"block extents leave a gap or overlap at {cursor}..{s}")
        cursor = e
    if cursor != len(frame):
        raise BloscError(f"{len(frame) - cursor} trailing bytes after last block")
    if len(out) != nbytes:
        raise BloscError(f"decoded {len(out)} bytes, header nbytes {nbytes}")
    return bytes(out), h


def _lz4_compress(data: bytes) -> bytes:
    lib = _lib()
    bound = lib.LZ4_compressBound(len(data))
    dst = ctypes.create_string_buffer(bound)
    n = lib.LZ4_compress_default(data, dst, len(data), bound)
    if n <= 0:
        raise RuntimeError("LZ4 compress failed")
    return dst.raw[:n]


def encode(data: bytes, typesize: int, blocksize: int, shuffle_on: bool = True,
           split: bool = True, memcpyed: bool = False, store: frozenset = frozenset(),
           reverse: bool = False) -> bytes:
    """Self-test encoder producing c-blosc 1.x style LZ4 frames.

    `store` holds (block, stream) pairs written as raw (csize == raw size).
    """
    flags = (LZ4_CODE << 5) | (FLAG_SHUFFLE if shuffle_on else 0) | (0 if split else FLAG_DONT_SPLIT)
    if memcpyed:
        flags |= FLAG_MEMCPYED
        return HEADER.pack(2, 1, flags, typesize, len(data), blocksize, 16 + len(data)) + data
    nblocks = -(-len(data) // blocksize)
    blobs = []
    for b in range(nblocks):
        block = data[b * blocksize:(b + 1) * blocksize]
        if shuffle_on:
            block = shuffle(block, typesize)
        ns = typesize if (split and len(block) == blocksize and typesize > 1) else 1
        ss = len(block) // ns
        blob = b""
        for s in range(ns):
            part = block[s * ss:(s + 1) * ss]
            if (b, s) in store:
                blob += struct.pack("<i", len(part)) + part
            else:
                comp = _lz4_compress(part)
                if len(comp) == len(part):
                    raise RuntimeError("self-test stream compressed to its own size")
                blob += struct.pack("<i", len(comp)) + comp
        blobs.append(blob)
    pos = 16 + 4 * nblocks
    starts = [0] * nblocks
    order = list(range(nblocks))[::-1] if reverse else list(range(nblocks))
    for b in order:
        starts[b] = pos
        pos += len(blobs[b])
    body = struct.pack(f"<{nblocks}I", *starts) + b"".join(blobs[b] for b in order)
    return HEADER.pack(2, 1, flags, typesize, len(data), blocksize, 16 + len(body)) + body


def selftest() -> None:
    rng = random.Random(20261129)
    # 12-bit camera-like uint16 values: smooth background plus noise and some zeros.
    vals = []
    for i in range(25 * 40 * 48):
        base = 180 + (i % 48) * 3 + (i // 1920) * 2
        v = 0 if rng.random() < 0.03 else min(4095, base + int(rng.gauss(0, 25)))
        vals.append(max(0, v))
    data = struct.pack(f"<{len(vals)}H", *vals)  # 96000 bytes
    bs = 16384
    nfull = len(data) // bs
    cases = [
        ("split_leftover", data, 2, bs, True, True, False, frozenset(), False),
        ("split_reverse_order", data, 2, bs, True, True, False, frozenset(), True),
        ("split_stored_low_byte_every_block", data, 2, bs, True, True, False,
         frozenset((b, 0) for b in range(nfull)), False),
        ("split_stored_leftover", data, 2, bs, True, True, False, frozenset({(nfull, 0)}), False),
        ("dont_split", data, 2, bs, True, False, False, frozenset(), False),
        ("single_short_block", data[:5000], 2, bs, True, True, False, frozenset(), False),
        ("odd_leftover_bytes", data[:2 * 9000 + 1], 2, 4096, True, True, False, frozenset(), False),
        ("no_shuffle", data, 2, bs, False, True, False, frozenset(), False),
        ("memcpyed", data[:6000], 2, bs, True, True, True, frozenset(), False),
    ]
    for name, payload, ts, bsz, sh, sp, mc, st, rev in cases:
        frame = encode(payload, ts, bsz, sh, sp, mc, st, rev)
        for pure in (False, True):
            dec, hdr = decode(frame, pure_python=pure)
            if dec != payload or hdr["nbytes"] != len(payload):
                raise SystemExit(f"blosc_lz4 selftest FAIL {name} pure={pure}")
    # typesize-4 float32 frames shaped like xsx/tcam chunks (lattice-valued
    # volts, 3 channels x 7500 samples), full split blocks plus a leftover block.
    fl = []
    for ch, step in enumerate((4.7775e-06, 4.8054e-06, 4.7717e-06)):
        code = 0
        for i in range(7500):
            code += rng.choice((-3, -1, 0, 0, 1, 3)) + (40 if 2500 <= i < 3000 else 0)
            fl.append((code - 200 * ch) * step)
    fdata = struct.pack(f"<{len(fl)}f", *fl)  # 90000 bytes
    fbs = 32768
    fcases = [
        ("f32_split_leftover", fdata, 4, fbs, True, True, False, frozenset(), False),
        ("f32_split_stored_low_plane", fdata, 4, fbs, True, True, False, frozenset({(0, 0), (1, 0)}), False),
        ("f32_reverse_order", fdata, 4, fbs, True, True, False, frozenset(), True),
        ("f32_odd_tail", fdata[:4 * 9001 + 2], 4, 8192, True, True, False, frozenset(), False),
    ]
    for name, payload, ts, bsz, sh, sp, mc, st, rev in fcases:
        frame = encode(payload, ts, bsz, sh, sp, mc, st, rev)
        for pure in (False, True):
            dec, hdr = decode(frame, pure_python=pure)
            if dec != payload or hdr["typesize"] != 4:
                raise SystemExit(f"blosc_lz4 selftest FAIL {name} pure={pure}")
    cases += fcases
    # typesize-8 float64 frames shaped like amm chunks: 3 channels x 6000
    # smooth full-mantissa doubles, the last 1500 of each channel exactly 0.0
    # (computation stopped at the EFIT cut-off), split blocks plus leftover.
    import math
    dl = []
    for ch in range(3):
        for i in range(6000):
            dl.append(0.0 if i >= 4500 else (ch + 1) * 3.7 * math.sin(i / 700.0 + ch) * math.exp(-i / 9000.0) + rng.gauss(0, 1e-4))
    ddata = struct.pack(f"<{len(dl)}d", *dl)  # 144000 bytes
    dbs = 65536
    dcases = [
        ("f64_split_leftover", ddata, 8, dbs, True, True, False, frozenset(), False),
        ("f64_split_stored_low_planes", ddata, 8, dbs, True, True, False, frozenset({(0, 0), (0, 1), (1, 0)}), False),
        ("f64_reverse_order", ddata, 8, dbs, True, True, False, frozenset(), True),
        ("f64_odd_tail", ddata[:8 * 9001 + 5], 8, 16384, True, True, False, frozenset(), False),
        ("f64_dont_split", ddata, 8, dbs, True, False, False, frozenset(), False),
    ]
    for name, payload, ts, bsz, sh, sp, mc, st, rev in dcases:
        frame = encode(payload, ts, bsz, sh, sp, mc, st, rev)
        for pure in (False, True):
            dec, hdr = decode(frame, pure_python=pure)
            if dec != payload or hdr["typesize"] != 8:
                raise SystemExit(f"blosc_lz4 selftest FAIL {name} pure={pure}")
    cases += dcases
    # Overlapping-match LZ4 path (long runs) through the pure decoder.
    runs = bytes([7]) * 5000 + bytes(range(256)) * 20 + b"ab" * 3000
    if lz4_block_decode_py(_lz4_compress(runs), len(runs)) != runs:
        raise SystemExit("blosc_lz4 selftest FAIL pure LZ4 runs")
    good = encode(data, 2, bs)
    bad = {
        "bitshuffle": good[:2] + bytes([good[2] | FLAG_BITSHUFFLE]) + good[3:],
        "zstd_code": good[:2] + bytes([(good[2] & 0x1F) | (4 << 5)]) + good[3:],
        "truncated": good[:-1],
        "trailing": good + b"\x00",
        "version": bytes([1]) + good[1:],
        "overlapping_blocks": good[:20] + good[16:20] + good[24:],
        "flipped_payload_size": good[:16 + 4 * (nfull + 1)] + struct.pack("<i", 10 ** 6) + good[20 + 4 * (nfull + 1):],
    }
    for name, frame in bad.items():
        for pure in (False, True):
            try:
                decode(frame, pure_python=pure)
            except BloscError:
                continue
            raise SystemExit(f"blosc_lz4 selftest FAIL: corrupt case {name} accepted pure={pure}")
    print(f"blosc_lz4 selftest ok ({len(cases)} decode cases x 2 LZ4 paths, {len(bad)} rejection cases)")


if __name__ == "__main__":
    if sys.argv[1:] == ["selftest"]:
        selftest()
    elif len(sys.argv) == 2:
        with open(sys.argv[1], "rb") as fh:
            d, h = decode(fh.read())
        print(h, len(d))
    else:
        raise SystemExit("usage: blosc_lz4.py selftest | blosc_lz4.py <chunk>")
