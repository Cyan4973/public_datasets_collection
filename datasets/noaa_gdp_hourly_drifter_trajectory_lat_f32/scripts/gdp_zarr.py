"""Pure-stdlib zarr v2 / c-blosc v1 / LZ4 decoder for the GDP hourly zarr store.

The LZ4 block decoder, byte (un)shuffle and c-blosc v1 header/block parsing
below are copied verbatim from the accepted recipe
datasets/hf_grandtour_anymal_anydrive_joint_position_f32/scripts/gt_zarr.py
(validated there against synthetic frames and real chunks). This module adds
a whole-chunk decoder (`blosc_decode_full`) for multi-chunk 1-D arrays and a
`.zarray` contract check for the GDP arrays used here.

Scope (everything else is rejected with DecodeError): c-blosc v1 frames
(header version 2) with the LZ4 codec, byte shuffle, optional memcpy-stored
frame (0x02), optional non-split blocks (0x10), stored (incompressible)
streams, a leftover last block, and out-of-order block placement.
"""
from __future__ import annotations

import json
import struct

BLOSC_HEADER = 16
BLOSC_MIN_BUFFERSIZE = 128
BLOSC_MAX_SPLITS = 16


class DecodeError(Exception):
    pass


# ---------------------------------------------------------------- LZ4 block

def lz4_block_decode(src, expected_size: int) -> bytearray:
    """Decode one raw LZ4 block (no frame) that must expand to expected_size."""
    out = bytearray()
    i = 0
    n = len(src)
    while True:
        if i >= n:
            raise DecodeError("lz4: truncated token")
        token = src[i]
        i += 1
        lit = token >> 4
        if lit == 15:
            while True:
                if i >= n:
                    raise DecodeError("lz4: truncated literal length")
                b = src[i]
                i += 1
                lit += b
                if b != 255:
                    break
        if lit:
            if i + lit > n:
                raise DecodeError("lz4: literal run past end of block")
            out += src[i:i + lit]
            i += lit
        if i == n:
            break  # last sequence carries literals only
        if i + 2 > n:
            raise DecodeError("lz4: truncated match offset")
        offset = src[i] | (src[i + 1] << 8)
        i += 2
        if offset == 0 or offset > len(out):
            raise DecodeError(f"lz4: invalid match offset {offset}")
        mlen = token & 15
        if mlen == 15:
            while True:
                if i >= n:
                    raise DecodeError("lz4: truncated match length")
                b = src[i]
                i += 1
                mlen += b
                if b != 255:
                    break
        mlen += 4
        start = len(out) - offset
        if offset >= mlen:
            out += out[start:start + mlen]
        else:
            pattern = bytes(out[start:])
            reps = mlen // offset + 1
            out += (pattern * reps)[:mlen]
        if len(out) > expected_size:
            raise DecodeError("lz4: output overflow")
    if len(out) != expected_size:
        raise DecodeError(f"lz4: decoded {len(out)} bytes, expected {expected_size}")
    return out


# ------------------------------------------------------------ byte shuffle

def byte_unshuffle(buf, typesize: int) -> bytearray:
    size = len(buf)
    neblock = size // typesize
    body = neblock * typesize
    out = bytearray(size)
    for j in range(typesize):
        out[j:body:typesize] = buf[j * neblock:(j + 1) * neblock]
    out[body:] = buf[body:]
    return out


def byte_shuffle(buf, typesize: int) -> bytes:
    size = len(buf)
    neblock = size // typesize
    body = neblock * typesize
    parts = [bytes(buf[j:body:typesize]) for j in range(typesize)]
    return b"".join(parts) + bytes(buf[body:])


# ------------------------------------------------------------------- blosc

def blosc_header(frame) -> dict:
    if len(frame) < BLOSC_HEADER:
        raise DecodeError("blosc: frame shorter than header")
    version, versionlz, flags, typesize = frame[0], frame[1], frame[2], frame[3]
    nbytes, blocksize, cbytes = struct.unpack_from("<III", frame, 4)
    return {
        "version": version, "versionlz": versionlz, "flags": flags, "typesize": typesize,
        "nbytes": nbytes, "blocksize": blocksize, "cbytes": cbytes,
        "shuffle": bool(flags & 0x01), "memcpyed": bool(flags & 0x02),
        "bitshuffle": bool(flags & 0x04), "delta": bool(flags & 0x08),
        "dont_split": bool(flags & 0x10), "compformat": flags >> 5,
    }


def _check_header(frame, h) -> None:
    if h["version"] != 2:
        raise DecodeError(f"blosc: unsupported header version {h['version']}")
    if h["bitshuffle"] or h["delta"]:
        raise DecodeError("blosc: bitshuffle/delta filters not supported")
    if h["cbytes"] != len(frame):
        raise DecodeError(f"blosc: cbytes {h['cbytes']} != frame length {len(frame)}")
    if h["blocksize"] <= 0 or h["typesize"] <= 0:
        raise DecodeError("blosc: invalid blocksize/typesize")
    if not h["memcpyed"] and h["compformat"] != 1:
        raise DecodeError(f"blosc: compressor format {h['compformat']} is not LZ4")


def _block_extent(frame, h, bstarts, b, nblocks):
    """Return (bsize, nstreams, list of (csize, payload_offset)), end_pos for block b."""
    nbytes, blocksize, typesize = h["nbytes"], h["blocksize"], h["typesize"]
    leftover = nbytes % blocksize
    bsize = blocksize if (b < nblocks - 1 or leftover == 0) else leftover
    is_leftover = bsize != blocksize
    if (not h["dont_split"] and typesize <= BLOSC_MAX_SPLITS
            and blocksize // typesize >= BLOSC_MIN_BUFFERSIZE and not is_leftover):
        nstreams = typesize
    else:
        nstreams = 1
    neblock = bsize // nstreams
    if neblock * nstreams != bsize:
        raise DecodeError("blosc: block not divisible into streams")
    pos = bstarts[b]
    floor = BLOSC_HEADER + 4 * nblocks
    if pos < floor or pos >= len(frame):
        raise DecodeError(f"blosc: block {b} start {pos} out of range")
    streams = []
    for _ in range(nstreams):
        if pos + 4 > len(frame):
            raise DecodeError("blosc: truncated stream size")
        (csize,) = struct.unpack_from("<i", frame, pos)
        pos += 4
        if csize <= 0 or pos + csize > len(frame):
            raise DecodeError(f"blosc: invalid stream csize {csize} in block {b}")
        streams.append((csize, pos))
        pos += csize
    return bsize, neblock, streams, pos


def _decode_block(frame, h, extent) -> bytes:
    bsize, neblock, streams, _ = extent
    parts = []
    for csize, off in streams:
        payload = memoryview(frame)[off:off + csize]
        if csize == neblock:
            parts.append(bytes(payload))  # stored (incompressible) stream
        else:
            parts.append(bytes(lz4_block_decode(payload, neblock)))
    block = b"".join(parts)
    if len(block) != bsize:
        raise DecodeError("blosc: block size mismatch")
    if h["shuffle"] and h["typesize"] > 1:
        block = bytes(byte_unshuffle(block, h["typesize"]))
    return block


def blosc_decode_full(frame) -> tuple[bytes, dict]:
    """Decode every logical byte of a c-blosc v1 frame. The blocks must tile
    [header + start table, cbytes) exactly (no gaps, overlaps or trailing bytes)."""
    h = blosc_header(frame)
    _check_header(frame, h)
    nbytes, blocksize = h["nbytes"], h["blocksize"]
    info = {"nbytes": nbytes, "blocksize": blocksize, "typesize": h["typesize"],
            "flags": h["flags"], "memcpyed": h["memcpyed"], "dont_split": h["dont_split"]}
    if h["memcpyed"]:
        if len(frame) != BLOSC_HEADER + nbytes:
            raise DecodeError("blosc: memcpyed frame has wrong length")
        info["nblocks"] = 0
        return bytes(frame[BLOSC_HEADER:]), info
    nblocks = (nbytes + blocksize - 1) // blocksize
    info["nblocks"] = nblocks
    if len(frame) < BLOSC_HEADER + 4 * nblocks:
        raise DecodeError("blosc: truncated block start table")
    bstarts = struct.unpack_from(f"<{nblocks}i", frame, BLOSC_HEADER)
    parts = []
    extents = []
    nsplit = 0
    for b in range(nblocks):
        ext = _block_extent(frame, h, bstarts, b, nblocks)
        if len(ext[2]) > 1:
            nsplit += 1
        parts.append(_decode_block(frame, h, ext))
        extents.append((bstarts[b], ext[3]))
    pos = BLOSC_HEADER + 4 * nblocks
    for lo, hi in sorted(extents):
        if lo != pos:
            raise DecodeError(f"blosc: block layout gap/overlap at {pos} (next block at {lo})")
        pos = hi
    if pos != len(frame):
        raise DecodeError(f"blosc: frame has {len(frame) - pos} bytes outside the blocks")
    out = b"".join(parts)
    if len(out) != nbytes:
        raise DecodeError("blosc: decoded size mismatch")
    info["split_blocks"] = nsplit
    return out, info


def check_zarray(meta: dict, dtype: str) -> tuple[int, int]:
    """Validate a 1-D blosc/lz4/shuffle .zarray of the given dtype; return (shape, chunk)."""
    comp = meta.get("compressor") or {}
    ok = (
        meta.get("zarr_format") == 2 and meta.get("dtype") == dtype and meta.get("order") == "C"
        and meta.get("filters") is None and isinstance(meta.get("shape"), list)
        and len(meta["shape"]) == 1 and isinstance(meta.get("chunks"), list) and len(meta["chunks"]) == 1
        and comp.get("id") == "blosc" and comp.get("cname") == "lz4" and comp.get("shuffle") == 1
    )
    if not ok:
        raise DecodeError(f"unexpected .zarray: {json.dumps(meta, sort_keys=True)}")
    return int(meta["shape"][0]), int(meta["chunks"][0])


def decode_chunk(frame, itemsize: int, chunk_len: int) -> tuple[bytes, dict]:
    """Decode one zarr chunk: the blosc frame must expand to chunk_len * itemsize bytes
    with typesize == itemsize (zarr v2 writes full-size edge chunks)."""
    out, info = blosc_decode_full(frame)
    if info["typesize"] != itemsize:
        raise DecodeError(f"blosc typesize {info['typesize']} != itemsize {itemsize}")
    if len(out) != chunk_len * itemsize:
        raise DecodeError(f"chunk decoded to {len(out)} bytes, expected {chunk_len * itemsize}")
    return out, info
