"""Pure-stdlib helpers for the GrandTour `hesai_points.tar` zarr v2 members.

The LZ4 / blosc / tar code follows the accepted
`hf_grandtour_anymal_anydrive_joint_position_f32` recipe (gt_zarr.py), with a
full-frame decoder added for the 2-D `[512, 69000]` intensity chunks.

Scope (everything else is rejected with DecodeError):
- POSIX tar headers: ustar, optional pax 'x' extended header (path=/size=),
  optional pax 'g' global header, optional GNU 'L' long-name header;
- zarr v2 arrays under `hesai_points/`: `intensity` ('<f4', 2-D [N, 69000],
  chunks [512, 69000]), `time` ('<f8', 2-D [N, 69000], chunks [256, 69000]),
  `valid` ('<u4', [N, 1], one chunk); order C, no filters, compressor blosc /
  lz4 / shuffle=1, fill_value 0;
- c-blosc v1 frames (header version 2) with the LZ4 codec, byte shuffle
  (flag bit 0), optional memcpy-stored frame (0x02), optional non-split blocks
  (0x10), stored (incompressible) streams, a leftover last block, and
  out-of-order block placement (multithreaded c-blosc). Blocks must tile the
  frame exactly.
"""
from __future__ import annotations

import json
import struct

BLOSC_HEADER = 16
BLOSC_MIN_BUFFERSIZE = 128
BLOSC_MAX_SPLITS = 16
ROW_WIDTH = 69000  # padded points per sweep in every GrandTour hesai_points array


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
    """Return (bsize, neblock, [(csize, payload_offset)], end_pos) for block b."""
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


def _check_tiling(frame, nblocks: int, extents) -> None:
    pos = BLOSC_HEADER + 4 * nblocks
    for lo, hi in sorted(extents):
        if lo != pos:
            raise DecodeError(f"blosc: block layout gap/overlap at {pos} (next block at {lo})")
        pos = hi
    if pos != len(frame):
        raise DecodeError(f"blosc: frame has {len(frame) - pos} bytes outside the blocks")


def blosc_decode_full(frame) -> bytes:
    """Decode a whole blosc frame (every block)."""
    h = blosc_header(frame)
    _check_header(frame, h)
    nbytes, blocksize = h["nbytes"], h["blocksize"]
    if h["memcpyed"]:
        if len(frame) != BLOSC_HEADER + nbytes:
            raise DecodeError("blosc: memcpyed frame has wrong length")
        return bytes(frame[BLOSC_HEADER:])
    nblocks = (nbytes + blocksize - 1) // blocksize
    bstarts = struct.unpack_from(f"<{nblocks}i", frame, BLOSC_HEADER)
    out = bytearray()
    extents = []
    for b in range(nblocks):
        ext = _block_extent(frame, h, bstarts, b, nblocks)
        out += _decode_block(frame, h, ext)
        extents.append((bstarts[b], ext[3]))
    _check_tiling(frame, nblocks, extents)
    if len(out) != nbytes:
        raise DecodeError("blosc: decoded size mismatch")
    return bytes(out)


def blosc_decode_prefix(frame, keep: int) -> bytes:
    """Decode the first `keep` logical bytes of a blosc frame and validate that
    everything after them is zero padding (first full padding block decoded,
    the other full padding blocks byte-identical to it)."""
    h = blosc_header(frame)
    _check_header(frame, h)
    nbytes, blocksize = h["nbytes"], h["blocksize"]
    if keep > nbytes:
        raise DecodeError(f"blosc: keep {keep} > nbytes {nbytes}")
    if h["memcpyed"]:
        if len(frame) != BLOSC_HEADER + nbytes:
            raise DecodeError("blosc: memcpyed frame has wrong length")
        tail = bytes(frame[BLOSC_HEADER + keep:])
        if tail.count(0) != len(tail):
            raise DecodeError("blosc: non-zero bytes after logical end (memcpy frame)")
        return bytes(frame[BLOSC_HEADER:BLOSC_HEADER + keep])
    nblocks = (nbytes + blocksize - 1) // blocksize
    bstarts = struct.unpack_from(f"<{nblocks}i", frame, BLOSC_HEADER)
    need = (keep + blocksize - 1) // blocksize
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
    ref = None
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
    _check_tiling(frame, nblocks, extents)
    if len(out) != keep:
        raise DecodeError("blosc: decoded size mismatch")
    return bytes(out)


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

_CONTRACT = {
    # array: (dtype, itemsize, chunk rows or None for "single chunk", 2nd dim)
    "intensity": ("<f4", 4, 512, ROW_WIDTH),
    "time": ("<f8", 8, 256, ROW_WIDTH),
    "valid": ("<u4", 4, None, 1),
}


def check_zarray(array: str, meta: dict) -> dict:
    """Validate the pinned .zarray contract of one hesai_points array.

    Returns {"n": rows, "chunk_rows": rows per chunk, "width": 2nd dim,
    "itemsize": bytes, "nchunks": number of row chunks}.
    """
    dtype, itemsize, chunk_rows, width = _CONTRACT[array]
    comp = meta.get("compressor") or {}
    shape, chunks = meta.get("shape"), meta.get("chunks")
    ok = (
        meta.get("zarr_format") == 2 and meta.get("dtype") == dtype and meta.get("order") == "C"
        and meta.get("filters") is None and meta.get("fill_value") in (0, 0.0)
        and isinstance(shape, list) and len(shape) == 2 and shape[1] == width
        and isinstance(chunks, list) and len(chunks) == 2 and chunks[1] == width
        and comp.get("id") == "blosc" and comp.get("cname") == "lz4" and comp.get("shuffle") == 1
    )
    if ok and chunk_rows is not None:
        ok = chunks[0] == chunk_rows
    if ok and chunk_rows is None:
        ok = shape[0] <= chunks[0]
    if not ok or int(shape[0]) <= 0:
        raise DecodeError(f"unexpected {array}/.zarray: {json.dumps(meta, sort_keys=True)}")
    n, crow = int(shape[0]), int(chunks[0])
    return {"n": n, "chunk_rows": crow, "width": width, "itemsize": itemsize,
            "nchunks": (n + crow - 1) // crow}


def decode_chunk(frame, contract: dict) -> bytes:
    """Decode one full 2-D chunk ([chunk_rows, width]) of a hesai_points array."""
    h = blosc_header(frame)
    if h["typesize"] != contract["itemsize"] or not (h["shuffle"] or h["memcpyed"]):
        raise DecodeError(f"blosc: unexpected header {h}")
    want = contract["chunk_rows"] * contract["width"] * contract["itemsize"]
    if h["nbytes"] != want:
        raise DecodeError(f"blosc: nbytes {h['nbytes']} != chunk bytes {want}")
    return blosc_decode_full(frame)


def decode_valid(frame, contract: dict) -> bytes:
    """Decode the N*4 logical bytes of the single `valid` chunk; padding validated."""
    h = blosc_header(frame)
    if h["typesize"] != 4 or not (h["shuffle"] or h["memcpyed"]):
        raise DecodeError(f"blosc: unexpected valid header {h}")
    if h["nbytes"] != contract["chunk_rows"] * 4:
        raise DecodeError(f"blosc: valid nbytes {h['nbytes']} != {contract['chunk_rows'] * 4}")
    return blosc_decode_prefix(frame, contract["n"] * 4)


# ------------------------------------------------------- f32 -> u8 narrowing

# float32 bit pattern (as a native uint32 on a little-endian host) -> integer
# value, for the 256 exactly integral values 0..255. -0.0 is not accepted.
F32_U8_LUT = {struct.unpack("<I", struct.pack("<f", float(k)))[0]: k for k in range(256)}


def narrow_f32_row(raw: bytes) -> bytes:
    """Map little-endian float32 values that are exactly integral in 0..255 to uint8.

    Raises DecodeError on any other value (fraction, negative, > 255, -0.0, NaN).
    """
    mv = memoryview(raw).cast("I")
    try:
        return bytes(map(F32_U8_LUT.__getitem__, mv))
    except KeyError as exc:
        bad = struct.unpack("<f", struct.pack("<I", exc.args[0]))[0]
        raise DecodeError(f"intensity value {bad!r} is not an integer in 0..255") from None
