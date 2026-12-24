"""Pure-stdlib GROMACS XTC reader (magic 1995, xdr3dfcoord fixed-point coordinates).

This is a line-by-line port of the decompression half of GROMACS / xdrfile
``xdrfile_decompress_coord_float`` (xdrfile.c, BSD-licensed reference): the
magicints table, sizeofint / sizeofints, receivebits (MSB-first bit stream),
receiveints (mixed-radix triplet packed as little-endian byte chunks), the
run-length coded small deltas, the swap of the first atom pair of each run, the
persistent ``run`` value when the run flag is 0, and the adaptive ``smallidx``
update. The decoder returns the INTEGER lattice coordinates (round(x_nm *
precision)) and never divides by the precision.

Every frame is validated strictly: magic, atom count, the repeated atom count,
the coordinate stream must consume exactly its declared byte count (with zero
padding bits), every decoded integer must lie inside the frame's
[minint, maxint] box and the adaptive index must stay inside the table.
"""

from __future__ import annotations

import struct

MAGIC = 1995
MAGICINTS = (
    0, 0, 0, 0, 0, 0, 0, 0, 0,
    8, 10, 12, 16, 20, 25, 32, 40, 50, 64,
    80, 101, 128, 161, 203, 256, 322, 406, 512, 645,
    812, 1024, 1290, 1625, 2048, 2580, 3250, 4096, 5060, 6501,
    8192, 10321, 13003, 16384, 20642, 26007, 32768, 41285, 52015, 65536,
    82570, 104031, 131072, 165140, 208063, 262144, 330280, 416127, 524287, 660561,
    832255, 1048576, 1321122, 1664510, 2097152, 2642245, 3329021, 4194304, 5284491, 6658042,
    8388607, 10568983, 13316085, 16777216,
)
FIRSTIDX = 9
LASTIDX = len(MAGICINTS)

HEAD = struct.Struct(">iiif9fi")  # magic, natoms, step, time, box[9], lsize
COORD_HEAD = struct.Struct(">f3i3iii")  # precision, minint[3], maxint[3], smallidx, nbytes


class XtcError(ValueError):
    pass


def sizeofint(size: int) -> int:
    num, bits = 1, 0
    while size >= num and bits < 32:
        bits += 1
        num <<= 1
    return bits


def sizeofints(sizes) -> int:
    product = 1
    for s in sizes:
        product *= s
    return product.bit_length()


def decode_coords(data: bytes, natoms: int, minint, maxint, smallidx: int):
    """Decode one xdr3dfcoord bit stream into a flat [x0,y0,z0,x1,...] int list.

    Returns (coords, bits_consumed)."""
    if not FIRSTIDX <= smallidx < LASTIDX:
        raise XtcError(f"smallidx {smallidx} outside magicints table")
    m0, m1, m2 = minint
    s0 = maxint[0] - minint[0] + 1
    s1 = maxint[1] - minint[1] + 1
    s2 = maxint[2] - minint[2] + 1
    if s0 <= 0 or s1 <= 0 or s2 <= 0:
        raise XtcError("maxint < minint")
    if (s0 | s1 | s2) > 0xFFFFFF:
        large = True
        b0, b1, b2 = sizeofint(s0), sizeofint(s1), sizeofint(s2)
        bitsize = 0
    else:
        large = False
        bitsize = sizeofints((s0, s1, s2))
    nbits_total = len(data) * 8
    frombytes = int.from_bytes

    pos = 0

    def rb(n):
        # receivebits: next n bits of the MSB-first stream
        nonlocal pos
        start = pos >> 3
        end = (pos + n + 7) >> 3
        if end > len(data):
            raise XtcError("bit stream overrun")
        v = frombytes(data[start:end], "big")
        v = (v >> ((end << 3) - pos - n)) & ((1 << n) - 1)
        pos += n
        return v

    def rints(nbits, sa, sb):
        # receiveints(buf, 3, nbits, {.., sa, sb}): chunks of 8 bits (first =
        # least significant byte) followed by a final 1..8 bit chunk.
        x = rb(nbits)
        nfull = (nbits - 1) >> 3
        r = nbits - (nfull << 3)
        v = (x & ((1 << r) - 1)) << (nfull << 3)
        x >>= r
        k = nfull - 1
        while k >= 0:
            v |= (x & 0xFF) << (k << 3)
            x >>= 8
            k -= 1
        c = v % sb
        v //= sb
        b = v % sa
        a = v // sa
        return a, b, c

    out = []
    append = out.append
    smaller = MAGICINTS[max(FIRSTIDX, smallidx - 1)] // 2
    smallnum = MAGICINTS[smallidx] // 2
    sizesmall = MAGICINTS[smallidx]
    i = 0
    run = 0
    while i < natoms:
        if large:
            x, y, z = rb(b0), rb(b1), rb(b2)
        else:
            x, y, z = rints(bitsize, s1, s2)
        if x >= s0 or y >= s1 or z >= s2:
            raise XtcError(f"large coordinate outside [minint, maxint] at atom {i}")
        x += m0
        y += m1
        z += m2
        i += 1
        flag = rb(1)
        is_smaller = 0
        if flag:
            run = rb(5)
            is_smaller = run % 3
            run -= is_smaller
            is_smaller -= 1
        if run > 0:
            px, py, pz = x, y, z
            for k in range(0, run, 3):
                a, b, c = rints(smallidx, sizesmall, sizesmall)
                i += 1
                tx = a + px - smallnum
                ty = b + py - smallnum
                tz = c + pz - smallnum
                append(tx)
                append(ty)
                append(tz)
                if k == 0:
                    # first pair of a run was interchanged by the compressor
                    append(x)
                    append(y)
                    append(z)
                px, py, pz = tx, ty, tz
        else:
            append(x)
            append(y)
            append(z)
        if is_smaller:
            smallidx += is_smaller
            if not FIRSTIDX <= smallidx < LASTIDX:
                raise XtcError(f"smallidx drifted to {smallidx}")
            if is_smaller < 0:
                smallnum = smaller
                smaller = MAGICINTS[smallidx - 1] // 2 if smallidx > FIRSTIDX else 0
            else:
                smaller = smallnum
                smallnum = MAGICINTS[smallidx] // 2
            sizesmall = MAGICINTS[smallidx]
    if i != natoms or len(out) != 3 * natoms:
        raise XtcError(f"decoded {i} atoms, expected {natoms}")
    if pos > nbits_total:
        raise XtcError("bit stream overrun")
    return out, pos


def check_ranges(coords, minint, maxint):
    for axis in range(3):
        vals = coords[axis::3]
        lo, hi = min(vals), max(vals)
        if lo < minint[axis] or hi > maxint[axis]:
            raise XtcError(
                f"axis {axis} values [{lo},{hi}] outside [{minint[axis]},{maxint[axis]}]"
            )


def iter_frames(buf: bytes, expect_natoms: int | None = None, expect_precision: float | None = None):
    """Yield (header, coords) for every frame of an in-memory XTC file.

    The whole buffer must be consumed exactly by complete frames."""
    off = 0
    n = len(buf)
    index = 0
    while off < n:
        if off + HEAD.size + COORD_HEAD.size > n:
            raise XtcError(f"truncated frame header at byte {off} (frame {index})")
        h = HEAD.unpack_from(buf, off)
        magic, natoms, step, time = h[0], h[1], h[2], h[3]
        box = h[4:13]
        lsize = h[13]
        if magic != MAGIC:
            raise XtcError(f"bad magic {magic} at byte {off} (frame {index})")
        if lsize != natoms:
            raise XtcError(f"lsize {lsize} != natoms {natoms} (frame {index})")
        if expect_natoms is not None and natoms != expect_natoms:
            raise XtcError(f"natoms {natoms} != expected {expect_natoms} (frame {index})")
        if natoms <= 9:
            raise XtcError("uncompressed small-system frames are not expected")
        c = COORD_HEAD.unpack_from(buf, off + HEAD.size)
        precision = c[0]
        minint = c[1:4]
        maxint = c[4:7]
        smallidx = c[7]
        nbytes = c[8]
        if expect_precision is not None and precision != expect_precision:
            raise XtcError(f"precision {precision} != {expect_precision} (frame {index})")
        start = off + HEAD.size + COORD_HEAD.size
        padded = (nbytes + 3) & ~3
        if nbytes <= 0 or start + padded > n:
            raise XtcError(f"truncated coordinate payload (frame {index})")
        payload = buf[start:start + nbytes]
        coords, bits = decode_coords(payload, natoms, minint, maxint, smallidx)
        if (bits + 7) // 8 != nbytes:
            raise XtcError(
                f"frame {index} consumed {bits} bits but declared {nbytes} bytes"
            )
        tail_bits = nbytes * 8 - bits
        if tail_bits and (payload[-1] & ((1 << tail_bits) - 1)):
            raise XtcError(f"frame {index} has nonzero padding bits")
        if any(buf[start + nbytes:start + padded]):
            raise XtcError(f"frame {index} has nonzero XDR opaque padding")
        check_ranges(coords, minint, maxint)
        header = {
            "index": index,
            "offset": off,
            "natoms": natoms,
            "step": step,
            "time": time,
            "box": box,
            "precision": precision,
            "minint": minint,
            "maxint": maxint,
            "smallidx": smallidx,
            "nbytes": nbytes,
        }
        yield header, coords
        off = start + padded
        index += 1
