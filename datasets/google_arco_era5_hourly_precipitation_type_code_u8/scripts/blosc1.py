#!/usr/bin/env python3
"""Blosc1 frame decoder (LZ4 codec, byte shuffle) for the ARCO-ERA5 Zarr v2 chunks.

Implements the c-blosc 1.x frame layout:
  16-byte header  <BBBBIII  version, codec_version, flags, typesize, nbytes, blocksize, cbytes
  flags bit0 = byte shuffle, bit1 = memcpyed (raw payload follows the header),
        bit2 = bit shuffle (unsupported), bit4 = do-not-split, bits5-7 = codec format (1 = LZ4)
  block start-offset table (int32 per block), then per block one or `typesize` streams,
  each prefixed by an int32 compressed size:
    csize == stream length  -> stored raw (memcpy)
    csize <  0              -> run of byte value (-csize) & 0xFF, no payload
    otherwise               -> one raw LZ4 block
  A full block is split into `typesize` streams unless the do-not-split flag is set;
  the leftover (short) last block is never split.

LZ4 decompression uses the system liblz4 via ctypes when available, else a
pure-Python LZ4 block decoder (also used by the self-test to cross-check).
"""

from __future__ import annotations

import ctypes
import ctypes.util
import math
import struct

_LZ4 = None
_LZ4_TRIED = False


def _load_lz4():
    global _LZ4, _LZ4_TRIED
    if _LZ4_TRIED:
        return _LZ4
    _LZ4_TRIED = True
    for name in (ctypes.util.find_library("lz4"), "liblz4.so.1", "/lib64/liblz4.so.1",
                 "/usr/lib/x86_64-linux-gnu/liblz4.so.1", "/usr/lib64/liblz4.so.1",
                 "liblz4.dylib"):
        if not name:
            continue
        try:
            lib = ctypes.CDLL(name)
            lib.LZ4_decompress_safe.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_int]
            lib.LZ4_decompress_safe.restype = ctypes.c_int
            _LZ4 = lib
            return lib
        except (OSError, AttributeError):
            continue
    return None


def lz4_block_decode_py(src: bytes, out_size: int) -> bytes:
    """Pure-Python LZ4 raw block decoder (no frame header)."""
    dst = bytearray()
    i = 0
    n = len(src)
    while i < n:
        token = src[i]
        i += 1
        lit = token >> 4
        if lit == 15:
            while True:
                b = src[i]
                i += 1
                lit += b
                if b != 255:
                    break
        if i + lit > n:
            raise ValueError("LZ4 literal overrun")
        dst += src[i:i + lit]
        i += lit
        if i >= n:
            break
        if i + 2 > n:
            raise ValueError("LZ4 truncated offset")
        off = src[i] | (src[i + 1] << 8)
        i += 2
        if off == 0 or off > len(dst):
            raise ValueError("LZ4 invalid offset")
        ml = token & 15
        if ml == 15:
            while True:
                b = src[i]
                i += 1
                ml += b
                if b != 255:
                    break
        ml += 4
        start = len(dst) - off
        if off >= ml:
            dst += dst[start:start + ml]
        else:
            for k in range(ml):
                dst.append(dst[start + k])
        if len(dst) > out_size:
            raise ValueError("LZ4 output overrun")
    if len(dst) != out_size:
        raise ValueError(f"LZ4 output size {len(dst)} != {out_size}")
    return bytes(dst)


def lz4_block_decode(src: bytes, out_size: int, force_python: bool = False) -> bytes:
    lib = None if force_python else _load_lz4()
    if lib is None:
        return lz4_block_decode_py(src, out_size)
    dst = ctypes.create_string_buffer(out_size)
    got = lib.LZ4_decompress_safe(src, dst, len(src), out_size)
    if got != out_size:
        raise ValueError(f"liblz4 decode returned {got}, expected {out_size}")
    return dst.raw


def unshuffle(block: bytes, typesize: int) -> bytes:
    count = len(block) // typesize
    main = count * typesize
    out = bytearray(len(block))
    for b in range(typesize):
        out[b:main:typesize] = block[b * count:(b + 1) * count]
    out[main:] = block[main:]
    return bytes(out)


def decompress(data: bytes, force_python: bool = False, stats: dict | None = None) -> bytes:
    if len(data) < 16:
        raise ValueError("truncated Blosc header")
    version, vlz, flags, typesize, nbytes, blocksize, cbytes = struct.unpack_from("<BBBBIII", data, 0)
    if cbytes != len(data):
        raise ValueError(f"Blosc cbytes {cbytes} != payload length {len(data)}")
    if typesize < 1 or nbytes < 1 or blocksize < 1:
        raise ValueError("invalid Blosc header sizes")
    if flags & 0x04:
        raise ValueError("bit-shuffled Blosc frames are unsupported")
    if flags & 0x02:
        out = data[16:16 + nbytes]
        if len(out) != nbytes:
            raise ValueError("truncated memcpyed Blosc frame")
        if stats is not None:
            stats["memcpyed_frames"] = stats.get("memcpyed_frames", 0) + 1
        return bytes(out)
    if (flags >> 5) != 1:
        raise ValueError(f"unsupported Blosc codec format {flags >> 5} (expected 1 = LZ4)")
    nblocks = math.ceil(nbytes / blocksize)
    table_end = 16 + 4 * nblocks
    if table_end > cbytes:
        raise ValueError("truncated Blosc block table")
    starts = struct.unpack_from(f"<{nblocks}i", data, 16)
    dont_split = bool(flags & 0x10)
    out = bytearray()
    for bi, start in enumerate(starts):
        end = starts[bi + 1] if bi + 1 < nblocks else cbytes
        if not (table_end <= start <= end <= cbytes):
            raise ValueError(f"bad Blosc block bounds {bi}: {start}..{end}")
        bsize = min(blocksize, nbytes - bi * blocksize)
        leftover = bsize < blocksize
        nstreams = 1 if (dont_split or leftover) else typesize
        if bsize % nstreams:
            raise ValueError("Blosc block not divisible into streams")
        ssize = bsize // nstreams
        pos = start
        parts = []
        for si in range(nstreams):
            if pos + 4 > end:
                raise ValueError(f"truncated stream header block {bi} stream {si}")
            csize = struct.unpack_from("<i", data, pos)[0]
            pos += 4
            if csize < 0:
                parts.append(bytes([(-csize) & 0xFF]) * ssize)
                if stats is not None:
                    stats["run_streams"] = stats.get("run_streams", 0) + 1
                continue
            if pos + csize > end:
                raise ValueError(f"truncated stream payload block {bi} stream {si}")
            payload = data[pos:pos + csize]
            pos += csize
            if csize == ssize:
                parts.append(payload)
                if stats is not None:
                    stats["raw_streams"] = stats.get("raw_streams", 0) + 1
            else:
                parts.append(lz4_block_decode(payload, ssize, force_python))
                if stats is not None:
                    stats["lz4_streams"] = stats.get("lz4_streams", 0) + 1
        if pos != end:
            raise ValueError(f"Blosc block {bi} has {end - pos} trailing bytes")
        block = b"".join(parts)
        if flags & 0x01:
            block = unshuffle(block, typesize)
        out += block
    if len(out) != nbytes:
        raise ValueError(f"decoded {len(out)} bytes != nbytes {nbytes}")
    return bytes(out)


def header(data: bytes) -> dict:
    version, vlz, flags, typesize, nbytes, blocksize, cbytes = struct.unpack_from("<BBBBIII", data, 0)
    return {"version": version, "codec_version": vlz, "flags": flags, "typesize": typesize,
            "nbytes": nbytes, "blocksize": blocksize, "cbytes": cbytes}


# ---------------------------------------------------------------- self-test helpers
def _lz4_literal_only(raw: bytes) -> bytes:
    """Encode `raw` as a valid literal-only LZ4 block."""
    n = len(raw)
    if n < 15:
        return bytes([n << 4]) + raw
    out = bytearray([0xF0])
    rem = n - 15
    while rem >= 255:
        out.append(255)
        rem -= 255
    out.append(rem)
    return bytes(out) + raw


def _lz4_rle(byte: int, n: int) -> bytes:
    """LZ4 block: 1 literal then a match of offset 1 (overlap copy), then 5 literal tail."""
    assert n >= 1 + 4 + 5
    ml = n - 1 - 5
    tok_ml = min(ml - 4, 15)
    out = bytearray([(1 << 4) | tok_ml, byte, 1, 0])
    if tok_ml == 15:
        rem = ml - 4 - 15
        while rem >= 255:
            out.append(255)
            rem -= 255
        out.append(rem)
    out += bytes([5 << 4]) + bytes([byte]) * 5
    return bytes(out)


def build_frame(raw: bytes, typesize: int, blocksize: int, mode: str) -> bytes:
    """Build a synthetic Blosc1 frame (shuffle + LZ4) exercising one stream encoding mode."""
    nbytes = len(raw)
    nblocks = math.ceil(nbytes / blocksize)
    body = bytearray()
    starts = []
    table_end = 16 + 4 * nblocks
    for bi in range(nblocks):
        blk = raw[bi * blocksize:(bi + 1) * blocksize]
        leftover = len(blk) < blocksize
        cnt = len(blk) // typesize
        main = cnt * typesize
        sh = bytearray(len(blk))
        for b in range(typesize):
            sh[b * cnt:(b + 1) * cnt] = blk[b:main:typesize]
        sh[main:] = blk[main:]
        nstreams = 1 if leftover else typesize
        ssize = len(blk) // nstreams
        starts.append(table_end + len(body))
        for si in range(nstreams):
            s = bytes(sh[si * ssize:(si + 1) * ssize])
            if mode == "run" and len(set(s)) == 1:
                body += struct.pack("<i", -s[0] if s[0] else -256)
            elif mode == "raw":
                body += struct.pack("<i", len(s)) + s
            elif mode == "rle" and len(set(s)) == 1 and len(s) >= 10:
                enc = _lz4_rle(s[0], len(s))
                body += struct.pack("<i", len(enc)) + enc
            else:
                enc = _lz4_literal_only(s)
                body += struct.pack("<i", len(enc)) + enc
    cbytes = table_end + len(body)
    hdr = struct.pack("<BBBBIII", 2, 1, 0x21, typesize, nbytes, blocksize, cbytes)
    return hdr + struct.pack(f"<{nblocks}i", *starts) + bytes(body)


def self_test() -> None:
    import random
    rng = random.Random(1234)
    typesize, blocksize = 4, 4096
    codes = [0.0, 1.0000458, 3.0000153, 4.9999847, 6.00003, 6.99995, 8.0, 12.0]
    # 2.75 blocks of float32 codes, so the last block is a short leftover block
    n = (blocksize * 2 + blocksize * 3 // 4) // 4 + 1
    vals = [codes[rng.randrange(8)] for _ in range(n)]
    raw = struct.pack(f"<{n}f", *vals)
    # an all-zero frame so every stream is a run / RLE
    zraw = bytes(blocksize * 2 + 100)
    for mode in ("lit", "raw", "run", "rle"):
        for payload in (raw, zraw):
            fr = build_frame(payload, typesize, blocksize, mode)
            for fp in (False, True):
                st: dict = {}
                got = decompress(fr, force_python=fp, stats=st)
                assert got == payload, (mode, fp)
    # memcpyed frame
    mf = struct.pack("<BBBBIII", 2, 1, 0x23, 4, len(raw), blocksize, 16 + len(raw)) + raw
    assert decompress(mf) == raw
    # LZ4 overlap-copy check with liblz4 against the Python decoder
    enc = _lz4_rle(7, 1000)
    assert lz4_block_decode_py(enc, 1000) == bytes([7]) * 1000
    if _load_lz4() is not None:
        assert lz4_block_decode(enc, 1000) == bytes([7]) * 1000
    # corrupted frame must fail
    bad = bytearray(build_frame(raw, typesize, blocksize, "lit"))
    bad[12] ^= 1
    try:
        decompress(bytes(bad))
    except ValueError:
        pass
    else:
        raise AssertionError("corrupted cbytes accepted")
    print("blosc1 self-test ok (liblz4=%s)" % (_load_lz4() is not None))


if __name__ == "__main__":
    self_test()
