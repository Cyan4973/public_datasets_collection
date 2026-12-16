"""Pure-stdlib LZ4 frame decoder (LZ4 Frame Format 1.6.x) with xxHash32 checks.

Supports: one or more concatenated frames, skippable frames, independent and
linked blocks, uncompressed blocks (block-size high bit), optional block
checksums, optional content size and optional content checksum. Dictionary
IDs are rejected (no external dictionaries are used by the source).
Every header checksum (HC), block checksum and content checksum present in the
frame is verified; any mismatch or malformed sequence raises LZ4Error.
"""
import struct

MAGIC = 0x184D2204
SKIP_LO, SKIP_HI = 0x184D2A50, 0x184D2A5F

P1, P2, P3, P4, P5 = 2654435761, 2246822519, 3266489917, 668265263, 374761393
M32 = 0xFFFFFFFF


class LZ4Error(ValueError):
    pass


def _rotl(x, r):
    return ((x << r) | (x >> (32 - r))) & M32


def xxh32(data, seed=0):
    data = memoryview(data)
    n = len(data)
    i = 0
    if n >= 16:
        v1 = (seed + P1 + P2) & M32
        v2 = (seed + P2) & M32
        v3 = seed & M32
        v4 = (seed - P1) & M32
        stop = n - (n % 16)
        for a, b, c, d in struct.iter_unpack("<4I", data[:stop]):
            v1 = (((((v1 + a * P2) & M32) << 13) | (((v1 + a * P2) & M32) >> 19)) * P1) & M32
            v2 = (((((v2 + b * P2) & M32) << 13) | (((v2 + b * P2) & M32) >> 19)) * P1) & M32
            v3 = (((((v3 + c * P2) & M32) << 13) | (((v3 + c * P2) & M32) >> 19)) * P1) & M32
            v4 = (((((v4 + d * P2) & M32) << 13) | (((v4 + d * P2) & M32) >> 19)) * P1) & M32
        h = (_rotl(v1, 1) + _rotl(v2, 7) + _rotl(v3, 12) + _rotl(v4, 18)) & M32
        i = stop
    else:
        h = (seed + P5) & M32
    h = (h + n) & M32
    while i + 4 <= n:
        (w,) = struct.unpack_from("<I", data, i)
        h = (_rotl((h + w * P3) & M32, 17) * P4) & M32
        i += 4
    while i < n:
        h = (_rotl((h + data[i] * P5) & M32, 11) * P1) & M32
        i += 1
    h ^= h >> 15
    h = (h * P2) & M32
    h ^= h >> 13
    h = (h * P3) & M32
    h ^= h >> 16
    return h


def decode_block(src, out, block_max):
    """Decode one LZ4 block `src` (bytes-like) appending to bytearray `out`.

    Matches may reference earlier output in `out` (linked blocks); for
    independent blocks the caller guarantees offsets stay within the block
    (checked through `floor`)."""
    n = len(src)
    if n == 0:
        raise LZ4Error("empty compressed block")
    start_len = len(out)
    i = 0
    while True:
        token = src[i]
        i += 1
        lit = token >> 4
        if lit == 15:
            while True:
                if i >= n:
                    raise LZ4Error("truncated literal length")
                b = src[i]
                i += 1
                lit += b
                if b != 255:
                    break
        if i + lit > n:
            raise LZ4Error("literal run past end of block")
        if lit:
            out += src[i:i + lit]
            i += lit
        if i == n:
            break  # last sequence: literals only
        if i + 2 > n:
            raise LZ4Error("truncated match offset")
        off = src[i] | (src[i + 1] << 8)
        i += 2
        if off == 0:
            raise LZ4Error("zero match offset")
        ml = token & 15
        if ml == 15:
            while True:
                if i >= n:
                    raise LZ4Error("truncated match length")
                b = src[i]
                i += 1
                ml += b
                if b != 255:
                    break
        ml += 4
        pos = len(out) - off
        if pos < 0:
            raise LZ4Error("match offset before start of output")
        if off >= ml:
            out += out[pos:pos + ml]
        else:
            pat = bytes(out[pos:])
            reps = ml // off + 1
            out += (pat * reps)[:ml]
        if i >= n:
            raise LZ4Error("block ends with a match (last sequence must be literals)")
    if len(out) - start_len > block_max:
        raise LZ4Error("decoded block exceeds declared block maximum size")


def decompress(data):
    """Decompress a complete LZ4 frame stream (bytes) and return bytes."""
    mv = memoryview(data)
    n = len(mv)
    out = bytearray()
    p = 0
    frames = 0
    while p < n:
        if p + 4 > n:
            raise LZ4Error("trailing garbage after last frame")
        (magic,) = struct.unpack_from("<I", mv, p)
        if SKIP_LO <= magic <= SKIP_HI:
            if p + 8 > n:
                raise LZ4Error("truncated skippable frame")
            (sz,) = struct.unpack_from("<I", mv, p + 4)
            p += 8 + sz
            if p > n:
                raise LZ4Error("truncated skippable frame payload")
            continue
        if magic != MAGIC:
            raise LZ4Error("bad LZ4 frame magic 0x%08x at %d" % (magic, p))
        p += 4
        if p + 3 > n:
            raise LZ4Error("truncated frame descriptor")
        flg = mv[p]
        bd = mv[p + 1]
        if (flg >> 6) != 1:
            raise LZ4Error("unsupported frame version")
        if flg & 0x02 or bd & 0x8F:
            raise LZ4Error("reserved descriptor bits set")
        indep = bool(flg & 0x20)
        bchk = bool(flg & 0x10)
        csize_flag = bool(flg & 0x08)
        cchk = bool(flg & 0x04)
        if flg & 0x01:
            raise LZ4Error("dictionary ID frames are not supported")
        bmax_code = (bd >> 4) & 7
        if bmax_code < 4:
            raise LZ4Error("invalid block maximum size code")
        block_max = 1 << (8 + 2 * bmax_code)
        dlen = 2 + (8 if csize_flag else 0)
        desc = mv[p:p + dlen]
        if p + dlen + 1 > n:
            raise LZ4Error("truncated frame descriptor")
        content_size = struct.unpack_from("<Q", mv, p + 2)[0] if csize_flag else None
        hc = mv[p + dlen]
        if hc != (xxh32(desc) >> 8) & 0xFF:
            raise LZ4Error("frame header checksum mismatch")
        p += dlen + 1
        frame_start = len(out)
        while True:
            if p + 4 > n:
                raise LZ4Error("truncated block header")
            (bs,) = struct.unpack_from("<I", mv, p)
            p += 4
            if bs == 0:
                break
            raw = bool(bs & 0x80000000)
            bs &= 0x7FFFFFFF
            if bs > block_max:
                raise LZ4Error("block larger than declared maximum")
            if p + bs > n:
                raise LZ4Error("truncated block data")
            blk = mv[p:p + bs]
            p += bs
            if bchk:
                if p + 4 > n:
                    raise LZ4Error("truncated block checksum")
                (want,) = struct.unpack_from("<I", mv, p)
                p += 4
                if xxh32(blk) != want:
                    raise LZ4Error("block checksum mismatch")
            if raw:
                out += blk
            elif indep:
                tmp = bytearray()
                decode_block(blk, tmp, block_max)
                out += tmp
            else:
                decode_block(blk, out, block_max)
        if cchk:
            if p + 4 > n:
                raise LZ4Error("truncated content checksum")
            (want,) = struct.unpack_from("<I", mv, p)
            p += 4
            if xxh32(memoryview(out)[frame_start:]) != want:
                raise LZ4Error("content checksum mismatch")
        if content_size is not None and len(out) - frame_start != content_size:
            raise LZ4Error("content size mismatch")
        frames += 1
    if frames == 0:
        raise LZ4Error("no LZ4 frame found")
    return bytes(out)
