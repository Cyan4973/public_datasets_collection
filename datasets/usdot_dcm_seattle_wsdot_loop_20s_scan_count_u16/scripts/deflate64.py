"""Pure-stdlib raw DEFLATE / Deflate64 (ZIP method 9) decoder.

Copied verbatim (apart from this provenance paragraph) from the accepted
recipe datasets/nist_ammt_overhang_x16_meltpool_camera_u8/scripts/deflate64.py.
In this recipe it is NOT the production decoder (Info-ZIP `unzip -p` is, for
speed); verify.py uses it as an independent second decoder on the FULL
compressed stream of every daily member, requires complete=True, the
central-directory uncompressed size and the CRC-32, and re-derives every
sample from that output.

Deflate64 ("enhanced deflate", PKWARE APPNOTE method 9) differs from RFC 1951
DEFLATE in exactly three places:
  * the sliding window is 64 KiB instead of 32 KiB;
  * length code 285 means base length 3 with 16 extra bits (3..65538) instead
    of the fixed length 258;
  * distance codes 30 and 31 are valid (bases 32769 and 49153, 14 extra bits).

`inflate(data, deflate64=True, max_out=None)` decodes a raw stream (no zlib or
gzip wrapper).  It supports *truncated* inputs: when the compressed bytes run
out in the middle of a symbol, decoding stops and only the output produced by
fully-read symbols is returned (`complete=False`).  Every returned byte was
produced by symbols whose bits lie entirely inside `data`, so a prefix of a
longer stream decodes to an exact prefix of the full output.

Returns (output: bytearray, info: dict) where info has
  complete      True when a final block ended inside `data`
  consumed_bits bits used by the decoded symbols
  blocks        number of blocks started
  stats         counts of Deflate64-only symbols seen (len285, dist30, dist31)
"""

from __future__ import annotations

__all__ = ["inflate", "DecodeError"]


class DecodeError(ValueError):
    pass


_LEN_BASE = [3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31,
             35, 43, 51, 59, 67, 83, 99, 115, 131, 163, 195, 227]
_LEN_EXTRA = [0] * 8 + [1] * 4 + [2] * 4 + [3] * 4 + [4] * 4 + [5] * 4
_DIST_BASE = [1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193,
              257, 385, 513, 769, 1025, 1537, 2049, 3073, 4097, 6145,
              8193, 12289, 16385, 24577, 32769, 49153]
_DIST_EXTRA = [0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6,
               7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12, 13, 13, 14, 14]
_CL_ORDER = [16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15]


def _build(lengths):
    """Return (table, mask) for a canonical Huffman code.

    table[bits & mask] = (symbol << 4) | code_length, 0 for unused entries
    (allowed only for incomplete codes, which RFC 1951 permits for a single
    distance code).
    """
    maxlen = max(lengths) if lengths else 0
    if maxlen == 0:
        return [0], 0
    if maxlen > 15:
        raise DecodeError("code length > 15")
    bl_count = [0] * 16
    for l in lengths:
        bl_count[l] += 1
    bl_count[0] = 0
    code = 0
    next_code = [0] * 16
    left = 1
    for bits in range(1, 16):
        code = (code + bl_count[bits - 1]) << 1
        next_code[bits] = code
        left = (left << 1) - bl_count[bits]
        if left < 0:
            raise DecodeError("over-subscribed Huffman code")
    size = 1 << maxlen
    table = [0] * size
    for sym, l in enumerate(lengths):
        if not l:
            continue
        c = next_code[l]
        next_code[l] = c + 1
        rev = 0
        for _ in range(l):
            rev = (rev << 1) | (c & 1)
            c >>= 1
        step = 1 << l
        table[rev::step] = [(sym << 4) | l] * (size >> l)
    return table, size - 1


_FIXED_LIT = None
_FIXED_DIST = None


def _fixed():
    global _FIXED_LIT, _FIXED_DIST
    if _FIXED_LIT is None:
        lit = [8] * 144 + [9] * 112 + [7] * 24 + [8] * 8
        _FIXED_LIT = _build(lit)
        _FIXED_DIST = _build([5] * 32)
    return _FIXED_LIT, _FIXED_DIST


class _Truncated(Exception):
    pass


def inflate(data, deflate64=True, max_out=None):
    data = bytes(data)
    n_real = len(data)
    real_bits = n_real * 8
    buf = data + b"\x00" * 16
    from_bytes = int.from_bytes
    len_base = list(_LEN_BASE) + [3 if deflate64 else 258]
    len_extra = list(_LEN_EXTRA) + [16 if deflate64 else 0]
    n_dist = 32 if deflate64 else 30
    window = 65536 if deflate64 else 32768
    stats = {"len285": 0, "dist30": 0, "dist31": 0}
    out = bytearray()
    pos = 0
    bitbuf = 0
    bitcnt = 0
    blocks = 0
    complete = False
    good_bits = 0
    limit = max_out if max_out is not None else -1

    def need(nbits):
        # refill helper used outside the hot loop
        nonlocal pos, bitbuf, bitcnt
        while bitcnt < nbits:
            bitbuf |= from_bytes(buf[pos:pos + 4], "little") << bitcnt
            pos += 4
            bitcnt += 32

    def take(nbits):
        nonlocal bitbuf, bitcnt
        need(nbits)
        v = bitbuf & ((1 << nbits) - 1)
        bitbuf >>= nbits
        bitcnt -= nbits
        if pos * 8 - bitcnt > real_bits:
            raise _Truncated()
        return v

    try:
        while True:
            if limit >= 0 and len(out) >= limit:
                break
            bfinal = take(1)
            btype = take(2)
            blocks += 1
            if btype == 0:
                # stored block: align to byte boundary
                drop = bitcnt & 7
                take(drop) if drop else None
                ln = take(16)
                nln = take(16)
                if ln ^ 0xFFFF != nln:
                    raise DecodeError("stored block LEN/NLEN mismatch")
                # remaining whole bytes in bitbuf come first
                while ln and bitcnt >= 8:
                    out.append(take(8))
                    ln -= 1
                if ln:
                    # bitcnt == 0 now; pos is byte aligned
                    avail = n_real - pos
                    if avail < ln:
                        out += buf[pos:pos + max(avail, 0)]
                        pos = n_real
                        raise _Truncated()
                    out += buf[pos:pos + ln]
                    pos += ln
                good_bits = pos * 8 - bitcnt
                if bfinal:
                    complete = True
                    break
                continue
            if btype == 1:
                (lt, lmask), (dt, dmask) = _fixed()
            elif btype == 2:
                hlit = take(5) + 257
                hdist = take(5) + 1
                hclen = take(4) + 4
                cl = [0] * 19
                for i in range(hclen):
                    cl[_CL_ORDER[i]] = take(3)
                ct, cmask = _build(cl)
                lens = []
                total = hlit + hdist
                while len(lens) < total:
                    need(16)
                    e = ct[bitbuf & cmask]
                    if not e:
                        raise DecodeError("bad code-length code")
                    l = e & 15
                    bitbuf >>= l
                    bitcnt -= l
                    sym = e >> 4
                    if sym < 16:
                        lens.append(sym)
                    elif sym == 16:
                        if not lens:
                            raise DecodeError("repeat with no previous length")
                        lens.extend([lens[-1]] * (3 + take(2)))
                    elif sym == 17:
                        lens.extend([0] * (3 + take(3)))
                    else:
                        lens.extend([0] * (11 + take(7)))
                    if pos * 8 - bitcnt > real_bits:
                        raise _Truncated()
                if len(lens) != total:
                    raise DecodeError("code lengths overrun")
                if lens[256] == 0:
                    raise DecodeError("missing end-of-block code")
                lt, lmask = _build(lens[:hlit])
                dt, dmask = _build(lens[hlit:])
            else:
                raise DecodeError("reserved block type 3")
            good_bits = pos * 8 - bitcnt

            # ---- hot loop: literal/length + distance symbols
            while True:
                if bitcnt < 32:
                    bitbuf |= from_bytes(buf[pos:pos + 4], "little") << bitcnt
                    pos += 4
                    bitcnt += 32
                e = lt[bitbuf & lmask]
                l = e & 15
                if not l:
                    raise DecodeError("invalid literal/length code")
                bitbuf >>= l
                bitcnt -= l
                sym = e >> 4
                if sym < 256:
                    if pos > n_real and pos * 8 - bitcnt > real_bits:
                        raise _Truncated()
                    out.append(sym)
                    continue
                if sym == 256:
                    if pos > n_real and pos * 8 - bitcnt > real_bits:
                        raise _Truncated()
                    break
                sym -= 257
                if sym > 28:
                    raise DecodeError("invalid length symbol")
                if sym == 28:
                    stats["len285"] += 1
                eb = len_extra[sym]
                length = len_base[sym]
                if eb:
                    length += bitbuf & ((1 << eb) - 1)
                    bitbuf >>= eb
                    bitcnt -= eb
                if bitcnt < 32:
                    bitbuf |= from_bytes(buf[pos:pos + 4], "little") << bitcnt
                    pos += 4
                    bitcnt += 32
                e = dt[bitbuf & dmask]
                l = e & 15
                if not l:
                    raise DecodeError("invalid distance code")
                bitbuf >>= l
                bitcnt -= l
                ds = e >> 4
                if ds >= n_dist:
                    raise DecodeError("invalid distance symbol %d" % ds)
                if ds >= 30:
                    stats["dist30" if ds == 30 else "dist31"] += 1
                eb = _DIST_EXTRA[ds]
                dist = _DIST_BASE[ds]
                if eb:
                    dist += bitbuf & ((1 << eb) - 1)
                    bitbuf >>= eb
                    bitcnt -= eb
                if pos > n_real and pos * 8 - bitcnt > real_bits:
                    raise _Truncated()
                olen = len(out)
                if dist > olen or dist > window:
                    raise DecodeError("distance %d beyond output/window" % dist)
                start = olen - dist
                if dist >= length:
                    out += out[start:start + length]
                else:
                    chunk = out[start:]
                    reps, rem = divmod(length, dist)
                    out += chunk * reps
                    if rem:
                        out += chunk[:rem]
                if limit >= 0 and olen >= limit:
                    break
            good_bits = pos * 8 - bitcnt
            if bfinal and sym == 256:
                complete = True
                break
            if limit >= 0 and len(out) >= limit:
                break
    except _Truncated:
        pass
    except IndexError as exc:  # pragma: no cover - malformed tables
        raise DecodeError("malformed stream: %s" % exc) from None
    return out, {"complete": complete, "consumed_bits": good_bits,
                 "blocks": blocks, "stats": stats}
