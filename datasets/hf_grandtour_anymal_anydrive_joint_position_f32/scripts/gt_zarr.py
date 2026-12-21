"""Pure-stdlib helpers for the GrandTour `anymal_state_actuator.tar` zarr v2 members.

Scope (everything else is rejected with DecodeError):
- POSIX tar headers: ustar, optional pax 'x' extended header (path=), optional
  pax 'g' global header, optional GNU 'L' long-name header;
- zarr v2 1-D arrays: dtype '<f8', order C, no filters, a single chunk,
  compressor blosc / lz4 / shuffle=1;
- c-blosc v1 frames (header version 2) with the LZ4 codec, byte shuffle
  (flag bit 0), optional memcpy-stored frame (0x02), optional non-split blocks
  (0x10), stored (incompressible) streams, and a leftover last block.

Only the blocks that cover the first N*8 logical bytes are decoded; the rest of
the single zarr chunk is fill padding. The padding is still validated: the
first full padding block is decoded and must be all zeros, and every other full
padding block must be byte-identical to it in compressed form.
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


def blosc_decode_prefix(frame, keep: int) -> tuple[bytes, dict]:
    """Decode the first `keep` logical bytes of a blosc frame and validate that
    everything after them is zero padding. Returns (bytes, info)."""
    h = blosc_header(frame)
    _check_header(frame, h)
    nbytes, blocksize = h["nbytes"], h["blocksize"]
    if keep > nbytes:
        raise DecodeError(f"blosc: keep {keep} > nbytes {nbytes}")
    nblocks = (nbytes + blocksize - 1) // blocksize
    info = {"blocksize": blocksize, "nblocks": nblocks, "flags": h["flags"], "memcpyed": h["memcpyed"]}
    if h["memcpyed"]:
        if len(frame) != BLOSC_HEADER + nbytes:
            raise DecodeError("blosc: memcpyed frame has wrong length")
        tail = bytes(frame[BLOSC_HEADER + keep:])
        if tail.count(0) != len(tail):
            raise DecodeError("blosc: non-zero bytes after logical end (memcpy frame)")
        info["data_blocks"] = 0
        return bytes(frame[BLOSC_HEADER:BLOSC_HEADER + keep]), info
    bstarts = struct.unpack_from(f"<{nblocks}i", frame, BLOSC_HEADER)
    need = (keep + blocksize - 1) // blocksize
    info["data_blocks"] = need
    out = bytearray()
    extents = []
    for b in range(need):
        ext = _block_extent(frame, h, bstarts, b, nblocks)
        block = _decode_block(frame, h, ext)
        lo = b * blocksize
        take = min(len(block), keep - lo)
        out += block[:take]
        tail = block[take:]
        if tail and tail.count(0) != len(tail):
            raise DecodeError(f"blosc: non-zero bytes after logical end in block {b}")
        extents.append((bstarts[b], ext[3]))
    # padding blocks: decode the first full one, require byte-identical copies after it
    ref = None
    leftover = nbytes % blocksize
    for b in range(need, nblocks):
        ext = _block_extent(frame, h, bstarts, b, nblocks)
        bsize, _, streams, end = ext
        raw = bytes(frame[streams[0][1] - 4:end])
        is_full = bsize == blocksize
        if is_full and ref is not None:
            if raw != ref:
                raise DecodeError(f"blosc: padding block {b} differs from the zero block")
        else:
            block = _decode_block(frame, h, ext)
            if block.count(0) != len(block):
                raise DecodeError(f"blosc: padding block {b} is not all zeros")
            if is_full:
                ref = raw
        extents.append((bstarts[b], end))
    # multithreaded c-blosc stores blocks out of order; the blocks must still
    # tile [header + start table, cbytes) exactly, without gaps or overlaps
    pos = BLOSC_HEADER + 4 * nblocks
    for lo, hi in sorted(extents):
        if lo != pos:
            raise DecodeError(f"blosc: block layout gap/overlap at {pos} (next block at {lo})")
        pos = hi
    if pos != len(frame):
        raise DecodeError(f"blosc: frame has {len(frame) - pos} bytes outside the blocks")
    if len(out) != keep:
        raise DecodeError("blosc: decoded size mismatch")
    info["leftover"] = leftover
    return bytes(out), info


# --------------------------------------------------------------------- tar

def octal(field: bytes) -> int:
    field = field.rstrip(b"\0 ").strip()
    if field[:1] and field[0] & 0x80:
        raise DecodeError("tar: base-256 size fields not supported")
    return int(field, 8) if field else 0


def header_checksum_ok(hdr: bytes) -> bool:
    return sum(hdr[:148]) + 8 * 32 + sum(hdr[156:]) == octal(hdr[148:156])


def parse_pax(pdata: bytes) -> dict:
    out = {}
    i = 0
    while i < len(pdata):
        if pdata[i] == 0:
            break
        sp = pdata.index(b" ", i)
        ln = int(pdata[i:sp])
        k, _, v = pdata[sp + 1:i + ln - 1].decode("utf-8").partition("=")
        out[k] = v
        i += ln
    return out


def walk_tar(read, total: int):
    """Walk tar headers using read(off, n) -> bytes.

    Yields dicts: name, header_start (first header byte incl. pax/GNU prefix
    headers), data_offset, size, typeflag. Stops at the end-of-archive zero
    block. Raises DecodeError on anything unexpected.
    """
    off = 0
    while True:
        if off + 512 > total:
            raise DecodeError(f"tar: ran past archive end at {off} without end-of-archive block")
        member_start = off
        hdr = read(off, 512)
        if hdr == b"\0" * 512:
            return
        long_name = None
        pax = {}
        while hdr[156:157] in (b"x", b"g", b"L"):
            if not header_checksum_ok(hdr):
                raise DecodeError(f"tar: bad checksum on extended header at {off}")
            typ = hdr[156:157]
            psize = octal(hdr[124:136])
            pdata = read(off + 512, psize) if psize else b""
            if typ == b"x":
                pax.update(parse_pax(pdata))
            elif typ == b"L":
                long_name = pdata.rstrip(b"\0").decode("utf-8")
            off += 512 + (psize + 511) // 512 * 512
            if typ == b"g":
                member_start = off
            hdr = read(off, 512)
        if hdr[257:262] != b"ustar":
            raise DecodeError(f"tar: not a ustar header at {off}")
        if not header_checksum_ok(hdr):
            raise DecodeError(f"tar: header checksum mismatch at {off}")
        name = hdr[0:100].rstrip(b"\0").decode("utf-8")
        prefix = hdr[345:500].rstrip(b"\0").decode("utf-8")
        if prefix:
            name = prefix + "/" + name
        if long_name:
            name = long_name
        if "path" in pax:
            name = pax["path"]
        size = octal(hdr[124:136])
        if "size" in pax:
            size = int(pax["size"])
        typ = hdr[156:157]
        data_off = off + 512
        yield {"name": name, "header_start": member_start, "data_offset": data_off,
               "size": size if typ in (b"0", b"\0") else 0, "typeflag": typ.decode("latin-1")}
        if typ in (b"0", b"\0"):
            off = data_off + (size + 511) // 512 * 512
        else:
            off = data_off


def parse_member_range(buf, expected_name: str):
    """Parse a fetched range [header_start, data_offset+size) and return the payload."""
    total = len(buf)

    def read(o, n):
        if o + n > total:
            # allow the trailing payload to be the end of the range
            raise DecodeError("tar: range too short")
        return bytes(buf[o:o + n])

    off = 0
    hdr = read(0, 512)
    pax = {}
    long_name = None
    while hdr[156:157] in (b"x", b"g", b"L"):
        if not header_checksum_ok(hdr):
            raise DecodeError("tar: bad extended header checksum")
        typ = hdr[156:157]
        psize = octal(hdr[124:136])
        pdata = read(off + 512, psize) if psize else b""
        if typ == b"x":
            pax.update(parse_pax(pdata))
        elif typ == b"L":
            long_name = pdata.rstrip(b"\0").decode("utf-8")
        off += 512 + (psize + 511) // 512 * 512
        hdr = read(off, 512)
    if hdr[257:262] != b"ustar" or hdr[156:157] not in (b"0", b"\0") or not header_checksum_ok(hdr):
        raise DecodeError("tar: expected a regular ustar member header")
    name = hdr[0:100].rstrip(b"\0").decode("utf-8")
    prefix = hdr[345:500].rstrip(b"\0").decode("utf-8")
    if prefix:
        name = prefix + "/" + name
    if long_name:
        name = long_name
    if "path" in pax:
        name = pax["path"]
    size = int(pax["size"]) if "size" in pax else octal(hdr[124:136])
    data_off = off + 512
    if data_off + size != total:
        raise DecodeError(f"tar: range length {total} != header+payload {data_off + size}")
    if name != expected_name:
        raise DecodeError(f"tar: member {name!r} != expected {expected_name!r}")
    return memoryview(buf)[data_off:data_off + size]


# ------------------------------------------------------------- zarr checks

def check_zarray(meta: dict) -> tuple[int, int, object]:
    """Validate the 1-D .zarray contract; return (N, chunk_len, fill_value)."""
    comp = meta.get("compressor") or {}
    ok = (
        meta.get("zarr_format") == 2 and meta.get("dtype") == "<f8" and meta.get("order") == "C"
        and meta.get("filters") is None and isinstance(meta.get("shape"), list)
        and len(meta["shape"]) == 1 and isinstance(meta.get("chunks"), list) and len(meta["chunks"]) == 1
        and comp.get("id") == "blosc" and comp.get("cname") == "lz4" and comp.get("shuffle") == 1
    )
    if not ok:
        raise DecodeError(f"unexpected .zarray: {json.dumps(meta, sort_keys=True)}")
    n, chunk = int(meta["shape"][0]), int(meta["chunks"][0])
    if n <= 0 or n > chunk:
        raise DecodeError(f"array length {n} needs more than one chunk (chunk length {chunk})")
    return n, chunk, meta.get("fill_value")


def decode_f8_chunk(frame, n: int, chunk: int) -> tuple[bytes, dict]:
    """Decode the single chunk of a '<f8' [N] array; return exactly N*8 bytes."""
    h = blosc_header(frame)
    if h["typesize"] != 8 or not (h["shuffle"] or h["memcpyed"]):
        raise DecodeError(f"blosc: unexpected header {h}")
    if h["nbytes"] != chunk * 8:
        raise DecodeError(f"blosc: nbytes {h['nbytes']} != chunk bytes {chunk * 8}")
    return blosc_decode_prefix(frame, n * 8)
