"""Full FLAC decoder (mono, 16-bit, fixed blocksize), pure stdlib.

Copied from datasets/ia_hamilton_soundscape_flac_lpc_qlp_coeffs_i16/scripts/
flacfull.py and adapted for Vallen AMSY .tradb transient-recorder BLOBs
(DataFormat 2 = one complete FLAC stream per hit). Only these changes:
  1. any frame-header sample-rate code is accepted (Vallen writes code 9 =
     44.1 kHz as a placeholder; the true rate is tr_data.SampleRate);
     code 15 (invalid) is still rejected by the header parser;
  2. frame-header sample-size code 0 (from STREAMINFO) or 4 (16 bit);
  3. the PCM MD5 check is skipped only when the STREAMINFO MD5 is all zeros
     ("not computed", as Vallen writes it); CRC-8, CRC-16, frame numbering
     and the decoded-total == STREAMINFO total check are kept;
  4. decode() can also return the decoded PCM (wasted bits re-applied).

Original description:

Unlike flacqlp.py (which skips residuals and finds frame ends by sync search
plus CRC-16), this module decodes every subframe completely (warm-up,
Rice/Rice2 residual partitions with escape codes, FIXED and LPC prediction,
wasted bits), so the end of each frame follows from the bitstream itself.
The decoded PCM is hashed with MD5 and must equal the STREAMINFO MD5, which
proves every qlp coefficient and every frame boundary bit-exact.

It shares no code with flacqlp.py: own metadata reader, header parser, CRCs
and bit reader.
"""
from __future__ import annotations

import hashlib
import struct
import sys
from array import array
from operator import mul


class DecodeError(Exception):
    pass


def _table(width: int, poly: int):
    top = 1 << (width - 1)
    mask = (1 << width) - 1
    tab = []
    for byte in range(256):
        reg = byte << (width - 8)
        for _ in range(8):
            reg = ((reg << 1) ^ poly) if reg & top else (reg << 1)
            reg &= mask
        tab.append(reg)
    return tab


_T8 = _table(8, 0x07)
_T16 = _table(16, 0x8005)


def crc8_of(b) -> int:
    r = 0
    for x in b:
        r = _T8[r ^ x]
    return r


def crc16_of(b) -> int:
    r = 0
    for x in b:
        r = (_T16[((r >> 8) ^ x) & 0xFF] ^ (r << 8)) & 0xFFFF
    return r


def read_streaminfo(d: bytes):
    if d[0:4] != b"fLaC":
        raise DecodeError("not a FLAC stream")
    off = 4
    info = None
    vendor = None
    is_last = False
    while not is_last:
        hdr = d[off]
        is_last = bool(hdr & 0x80)
        kind = hdr & 0x7F
        size = (d[off + 1] << 16) | (d[off + 2] << 8) | d[off + 3]
        blk = d[off + 4:off + 4 + size]
        if kind == 0:
            bits = int.from_bytes(blk, "big")  # 272 bits
            info = {
                "min_blocksize": bits >> 256,
                "max_blocksize": (bits >> 240) & 0xFFFF,
                "sample_rate": (bits >> 172) & 0xFFFFF,
                "channels": ((bits >> 169) & 7) + 1,
                "bits_per_sample": ((bits >> 164) & 31) + 1,
                "total_samples": (bits >> 128) & ((1 << 36) - 1),
                "md5": blk[18:34].hex(),
            }
        elif kind == 4:
            (n,) = struct.unpack_from("<I", blk, 0)
            vendor = bytes(blk[4:4 + n]).decode("utf-8")
        off += 4 + size
    if info is None:
        raise DecodeError("STREAMINFO missing")
    info["vendor"] = vendor
    info["first_frame"] = off
    return info


class Bits:
    __slots__ = ("d", "p")

    def __init__(self, padded: bytes, byte_pos: int):
        # padded = stream bytes followed by 16 zero bytes (built once per file)
        self.d = padded
        self.p = byte_pos * 8

    def read(self, n: int) -> int:
        if n == 0:
            return 0
        p = self.p
        start = p >> 3
        end = (p + n + 7) >> 3
        val = int.from_bytes(self.d[start:end], "big")
        self.p = p + n
        return (val >> ((end << 3) - p - n)) & ((1 << n) - 1)

    def sread(self, n: int) -> int:
        v = self.read(n)
        if n and v >> (n - 1):
            v -= 1 << n
        return v


def _rice(bits: Bits, out: list, count: int, k: int, limit_bits: int) -> None:
    d = bits.d
    p = bits.p
    m64 = (1 << 64) - 1
    kmask = (1 << k) - 1
    append = out.append
    for _ in range(count):
        # unary quotient: count zero bits before the next one bit
        q = 0
        while True:
            b0 = p >> 3
            w = (int.from_bytes(d[b0:b0 + 8], "big") << (p & 7)) & m64
            if w:
                z = 64 - w.bit_length()
                q += z
                p += z + 1
                break
            z = 64 - (p & 7)
            q += z
            p += z
            if p > limit_bits:
                raise DecodeError("unary code runs past frame")
        if k:
            b0 = p >> 3
            end = (p + k + 7) >> 3
            r = (int.from_bytes(d[b0:end], "big") >> ((end << 3) - p - k)) & kmask
            p += k
            u = (q << k) | r
        else:
            u = q
        append((u >> 1) ^ -(u & 1))
    bits.p = p


def _residuals(bits: Bits, blocksize: int, order: int, limit_bits: int) -> list:
    method = bits.read(2)
    if method == 0:
        pbits, esc = 4, 15
    elif method == 1:
        pbits, esc = 5, 31
    else:
        raise DecodeError("reserved residual method")
    porder = bits.read(4)
    nparts = 1 << porder
    if blocksize % nparts or (blocksize >> porder) < order:
        raise DecodeError("bad partition order")
    res: list = []
    for part in range(nparts):
        n = (blocksize >> porder) - (order if part == 0 else 0)
        k = bits.read(pbits)
        if k == esc:
            width = bits.read(5)
            res.extend(bits.sread(width) for _ in range(n))
        else:
            _rice(bits, res, n, k, limit_bits)
    return res


_FIXED = {0: [], 1: [1], 2: [-1, 2], 3: [1, -3, 3], 4: [-1, 4, -6, 4]}  # oldest-first


def _predict(warm: list, res: list, coefs_oldest_first: list, shift: int) -> list:
    x = warm
    order = len(coefs_oldest_first)
    if order == 0:
        x.extend(res)
        return x
    c = coefs_oldest_first
    i = order
    for r in res:
        x.append(r + (sum(map(mul, c, x[i - order:i])) >> shift))
        i += 1
    return x


def _frame_header(d: bytes, pos: int):
    if d[pos] != 0xFF or d[pos + 1] != 0xF8:
        raise DecodeError(f"no fixed-blocksize sync at {pos}")
    bscode = d[pos + 2] >> 4
    rate = d[pos + 2] & 15
    chan = d[pos + 3] >> 4
    size = (d[pos + 3] >> 1) & 7
    if d[pos + 3] & 1:
        raise DecodeError("reserved header bit")
    i = pos + 4
    lead = d[i]
    nfollow = 0
    mask = 0x80
    while lead & mask:
        nfollow += 1
        mask >>= 1
    if nfollow == 1 or nfollow > 7:
        raise DecodeError("bad UTF-8 frame number")
    num = lead & (mask - 1) if nfollow else lead
    if nfollow:
        nfollow -= 1
    i += 1
    for _ in range(nfollow):
        if d[i] >> 6 != 2:
            raise DecodeError("bad UTF-8 continuation")
        num = (num << 6) | (d[i] & 63)
        i += 1
    if bscode == 6:
        bs = d[i] + 1
        i += 1
    elif bscode == 7:
        bs = (d[i] << 8 | d[i + 1]) + 1
        i += 2
    elif bscode >= 8:
        bs = 1 << bscode
    elif bscode == 1:
        bs = 192
    elif 2 <= bscode <= 5:
        bs = 576 * (1 << (bscode - 2))
    else:
        raise DecodeError("reserved blocksize code")
    if rate == 12:
        i += 1
    elif rate in (13, 14):
        i += 2
    elif rate == 15:
        raise DecodeError("invalid sample rate code")
    if crc8_of(d[pos:i]) != d[i]:
        raise DecodeError(f"header CRC-8 mismatch at {pos}")
    return {"number": num, "blocksize": bs, "rate_code": rate, "chan": chan, "size_code": size, "end": i + 1}


def decode(d: bytes, want_pcm_md5: bool = True, want_pcm: bool = False):
    """Decode the whole stream. Returns (info, coef_values, orders, stats[, pcm])."""
    info = read_streaminfo(d)
    if info["channels"] != 1 or info["bits_per_sample"] != 16:
        raise DecodeError("only mono 16-bit streams are handled")
    md5 = hashlib.md5()
    md5_unset = info["md5"] == "0" * 32
    pcm = array("h")
    coef_values = array("h")
    orders = array("B")
    stats = {"frames": 0, "CONSTANT": 0, "VERBATIM": 0, "FIXED": 0, "LPC": 0, "wasted_bits_frames": 0,
             "precisions": {}, "shifts": {}, "orders": {}}
    pos = info["first_frame"]
    n = len(d)
    padded = d + b"\x00" * 16
    frame_no = 0
    samples = 0
    while pos < n:
        h = _frame_header(d, pos)
        if h["number"] != frame_no:
            raise DecodeError(f"frame number {h['number']} expected {frame_no}")
        if h["chan"] != 0 or h["size_code"] not in (0, 4):
            raise DecodeError(f"frame {frame_no}: unexpected rate/channel/size codes")
        bs = h["blocksize"]
        bits = Bits(padded, h["end"])
        limit = n * 8
        if bits.read(1):
            raise DecodeError("subframe pad bit")
        st = bits.read(6)
        wasted = 0
        if bits.read(1):
            wasted = 1
            while not bits.read(1):
                wasted += 1
            stats["wasted_bits_frames"] += 1
        w = 16 - wasted
        if st == 0:
            stats["CONSTANT"] += 1
            x = [bits.sread(w)] * bs
        elif st == 1:
            stats["VERBATIM"] += 1
            x = [bits.sread(w) for _ in range(bs)]
        elif 8 <= st <= 12:
            stats["FIXED"] += 1
            order = st - 8
            warm = [bits.sread(w) for _ in range(order)]
            res = _residuals(bits, bs, order, limit)
            x = _predict(warm, res, _FIXED[order], 0)
        elif st >= 32:
            stats["LPC"] += 1
            order = (st & 31) + 1
            warm = [bits.sread(w) for _ in range(order)]
            prec = bits.read(4) + 1
            if prec == 16:
                raise DecodeError("invalid precision")
            shift = bits.sread(5)
            if shift < 0:
                raise DecodeError("negative shift")
            q = [bits.sread(prec) for _ in range(order)]
            res = _residuals(bits, bs, order, limit)
            x = _predict(warm, res, q[::-1], shift)
            coef_values.extend(q)
            orders.append(order)
            for key, val in (("precisions", prec), ("shifts", shift), ("orders", order)):
                stats[key][val] = stats[key].get(val, 0) + 1
        else:
            raise DecodeError(f"reserved subframe type {st}")
        if len(x) != bs:
            raise DecodeError("sample count mismatch")
        end_bit = (bits.p + 7) & ~7
        end = end_bit >> 3
        if end + 2 > n:
            raise DecodeError("frame runs past end of file")
        if crc16_of(d[pos:end]) != (d[end] << 8 | d[end + 1]):
            raise DecodeError(f"frame {frame_no}: CRC-16 mismatch")
        if want_pcm_md5 or want_pcm:
            if wasted:
                x = [v << wasted for v in x]
            a = array("h", x)
            if want_pcm:
                pcm.extend(a)
            if want_pcm_md5 and not md5_unset:
                if sys.byteorder != "little":
                    a.byteswap()
                md5.update(a.tobytes())
        samples += bs
        frame_no += 1
        pos = end + 2
    stats["frames"] = frame_no
    stats["samples"] = samples
    if samples != info["total_samples"]:
        raise DecodeError(f"decoded {samples} samples, STREAMINFO says {info['total_samples']}")
    stats["md5_checked"] = bool(want_pcm_md5 and not md5_unset)
    if stats["md5_checked"] and md5.hexdigest() != info["md5"]:
        raise DecodeError(f"PCM MD5 {md5.hexdigest()} != STREAMINFO {info['md5']}")
    if want_pcm:
        return info, coef_values, orders, stats, pcm
    return info, coef_values, orders, stats
