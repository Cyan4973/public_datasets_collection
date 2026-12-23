"""FLAC residual decoder used by download.sh and build.sh.

Mono 16-bit fixed-blocksize streams only. This module is adapted from the
accepted ia_hamilton_soundscape_flac_lpc_qlp_coeffs_i16 scripts/flacfull.py.
It decodes every subframe completely: warm-up samples, Rice/Rice2 residual
partitions with escape codes, FIXED and LPC prediction, and wasted bits.
Frame ends therefore follow from the bitstream itself. Every frame header
must pass CRC-8 and every frame must pass CRC-16. The reconstructed PCM is
hashed with MD5 and must equal the STREAMINFO MD5.

It also keeps the residual e[n] of every FIXED and LPC subframe, in frame
order and without warm-up samples. These are the integers that the
Rice-coded partitions store, in the subframe's own sample domain (after the
wasted-bits shift).
"""
from __future__ import annotations

import hashlib
import struct
import sys
from array import array
from operator import mul

PINNED_VENDOR = "reference libFLAC 1.3.1 20141125"
BLOCKSIZE = 4096
INT16_MIN, INT16_MAX = -32768, 32767


class FlacError(Exception):
    pass


class ResidualRangeError(FlacError):
    """A residual does not fit in int16. The file is dropped and logged."""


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


def read_metadata(d: bytes) -> dict:
    """Parse the metadata blocks. Works on a prefix that holds them all."""
    if d[0:4] != b"fLaC":
        raise FlacError("not a FLAC stream (no fLaC marker)")
    off = 4
    info = None
    vendor = None
    is_last = False
    kinds = []
    while not is_last:
        if off + 4 > len(d):
            raise FlacError("metadata truncated")
        hdr = d[off]
        is_last = bool(hdr & 0x80)
        kind = hdr & 0x7F
        size = (d[off + 1] << 16) | (d[off + 2] << 8) | d[off + 3]
        kinds.append(kind)
        if kind in (0, 4) and off + 4 + size > len(d):
            raise FlacError("metadata block truncated")
        blk = d[off + 4:off + 4 + size]
        if kind == 0:
            if size != 34:
                raise FlacError("bad STREAMINFO size")
            bits = int.from_bytes(blk, "big")  # 272 bits
            info = {
                "min_blocksize": bits >> 256,
                "max_blocksize": (bits >> 240) & 0xFFFF,
                "sample_rate": (bits >> 172) & 0xFFFFF,
                "channels": ((bits >> 169) & 7) + 1,
                "bits_per_sample": ((bits >> 164) & 31) + 1,
                "total_samples": (bits >> 128) & ((1 << 36) - 1),
                "md5": bytes(blk[18:34]).hex(),
            }
        elif kind == 4:
            (n,) = struct.unpack_from("<I", blk, 0)
            vendor = bytes(blk[4:4 + n]).decode("utf-8")
        elif kind == 127:
            raise FlacError("invalid metadata block type 127")
        off += 4 + size
    if info is None or kinds[0] != 0:
        raise FlacError("STREAMINFO missing or not first")
    info["vendor"] = vendor
    info["first_frame"] = off
    info["block_types"] = kinds
    return info


def check_profile(info: dict) -> None:
    problems = []
    if info.get("vendor") != PINNED_VENDOR:
        problems.append(f"vendor {info.get('vendor')!r}")
    if info["sample_rate"] != 48000:
        problems.append(f"sample_rate {info['sample_rate']}")
    if info["channels"] != 1:
        problems.append(f"channels {info['channels']}")
    if info["bits_per_sample"] != 16:
        problems.append(f"bits_per_sample {info['bits_per_sample']}")
    if (info["min_blocksize"], info["max_blocksize"]) != (BLOCKSIZE, BLOCKSIZE):
        problems.append(f"blocksize {info['min_blocksize']}/{info['max_blocksize']}")
    if info["total_samples"] <= 0:
        problems.append("total_samples 0")
    if problems:
        raise FlacError("profile mismatch: " + ", ".join(problems))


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
                raise FlacError("unary code runs past end of stream")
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


def _residuals(bits: Bits, blocksize: int, order: int, limit_bits: int, stats: dict) -> list:
    method = bits.read(2)
    if method == 0:
        pbits, esc = 4, 15
    elif method == 1:
        pbits, esc = 5, 31
    else:
        raise FlacError("reserved residual coding method")
    porder = bits.read(4)
    nparts = 1 << porder
    if blocksize % nparts or (blocksize >> porder) < order:
        raise FlacError("bad partition order")
    res: list = []
    for part in range(nparts):
        n = (blocksize >> porder) - (order if part == 0 else 0)
        k = bits.read(pbits)
        if k == esc:
            stats["escape_partitions"] += 1
            width = bits.read(5)
            res.extend(bits.sread(width) for _ in range(n))
        else:
            stats["rice_partitions"] += 1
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
    if pos + 16 > len(d) or d[pos] != 0xFF or d[pos + 1] != 0xF8:
        raise FlacError(f"no fixed-blocksize frame sync at byte {pos}")
    bscode = d[pos + 2] >> 4
    rate = d[pos + 2] & 15
    chan = d[pos + 3] >> 4
    size = (d[pos + 3] >> 1) & 7
    if d[pos + 3] & 1:
        raise FlacError("reserved frame header bit set")
    i = pos + 4
    lead = d[i]
    nfollow = 0
    mask = 0x80
    while lead & mask:
        nfollow += 1
        mask >>= 1
    if nfollow == 1 or nfollow > 7:
        raise FlacError("bad UTF-8 frame number")
    num = lead & (mask - 1) if nfollow else lead
    if nfollow:
        nfollow -= 1
    i += 1
    for _ in range(nfollow):
        if d[i] >> 6 != 2:
            raise FlacError("bad UTF-8 continuation byte")
        num = (num << 6) | (d[i] & 63)
        i += 1
    if bscode == 6:
        bs = d[i] + 1
        i += 1
    elif bscode == 7:
        bs = (d[i] << 8 | d[i + 1]) + 1
        i += 2
    elif bscode >= 8:
        bs = 256 << (bscode - 8)
    elif bscode == 1:
        bs = 192
    elif 2 <= bscode <= 5:
        bs = 576 << (bscode - 2)
    else:
        raise FlacError("reserved blocksize code")
    if rate == 12:
        i += 1
    elif rate in (13, 14):
        i += 2
    elif rate == 15:
        raise FlacError("invalid sample rate code")
    if crc8_of(d[pos:i]) != d[i]:
        raise FlacError(f"frame header CRC-8 mismatch at byte {pos}")
    return {"number": num, "blocksize": bs, "rate_code": rate, "chan": chan, "size_code": size, "end": i + 1}


def new_stats() -> dict:
    return {"frames": 0, "CONSTANT": 0, "VERBATIM": 0, "FIXED": 0, "LPC": 0,
            "wasted_bits_subframes": 0, "warmup_values": 0, "rice_partitions": 0,
            "escape_partitions": 0, "fixed_orders": {}, "lpc_orders": {}, "lpc_precisions": {}}


def decode_residuals(d: bytes):
    """Decode a whole stream; return (info, residuals array('h'), stats).

    Raises FlacError on any structural problem, ResidualRangeError if a
    FIXED/LPC residual does not fit in int16.
    """
    info = read_metadata(d)
    check_profile(info)
    md5 = hashlib.md5()
    out = array("h")
    stats = new_stats()
    pos = info["first_frame"]
    n = len(d)
    padded = d + b"\x00" * 16
    limit = n * 8
    frame_no = 0
    samples = 0
    total = info["total_samples"]
    while pos < n:
        h = _frame_header(d, pos)
        if h["number"] != frame_no:
            raise FlacError(f"frame number {h['number']}, expected {frame_no}")
        if h["rate_code"] != 10 or h["chan"] != 0 or h["size_code"] != 4:
            raise FlacError(f"frame {frame_no}: unexpected rate/channel/size codes")
        bs = h["blocksize"]
        last = samples + bs >= total
        if (not last and bs != BLOCKSIZE) or bs > BLOCKSIZE:
            raise FlacError(f"frame {frame_no}: blocksize {bs}")
        bits = Bits(padded, h["end"])
        if bits.read(1):
            raise FlacError("subframe padding bit set")
        st = bits.read(6)
        wasted = 0
        if bits.read(1):
            wasted = 1
            while not bits.read(1):
                wasted += 1
            stats["wasted_bits_subframes"] += 1
        w = 16 - wasted
        res = None
        if st == 0:
            stats["CONSTANT"] += 1
            x = [bits.sread(w)] * bs
        elif st == 1:
            stats["VERBATIM"] += 1
            x = [bits.sread(w) for _ in range(bs)]
        elif 8 <= st <= 12:
            stats["FIXED"] += 1
            order = st - 8
            key = str(order)
            stats["fixed_orders"][key] = stats["fixed_orders"].get(key, 0) + 1
            warm = [bits.sread(w) for _ in range(order)]
            res = _residuals(bits, bs, order, limit, stats)
            x = _predict(warm, res, _FIXED[order], 0)
        elif st >= 32:
            stats["LPC"] += 1
            order = (st & 31) + 1
            key = str(order)
            stats["lpc_orders"][key] = stats["lpc_orders"].get(key, 0) + 1
            warm = [bits.sread(w) for _ in range(order)]
            prec = bits.read(4) + 1
            if prec == 16:
                raise FlacError("invalid QLP precision")
            key = str(prec)
            stats["lpc_precisions"][key] = stats["lpc_precisions"].get(key, 0) + 1
            shift = bits.sread(5)
            if shift < 0:
                raise FlacError("negative QLP shift")
            q = [bits.sread(prec) for _ in range(order)]
            res = _residuals(bits, bs, order, limit, stats)
            x = _predict(warm, res, q[::-1], shift)
        else:
            raise FlacError(f"reserved subframe type {st}")
        if len(x) != bs:
            raise FlacError("sample count mismatch")
        end = ((bits.p + 7) & ~7) >> 3
        if end + 2 > n:
            raise FlacError("frame runs past end of stream")
        if crc16_of(d[pos:end]) != (d[end] << 8 | d[end + 1]):
            raise FlacError(f"frame {frame_no}: CRC-16 mismatch")
        if res is not None:
            stats["warmup_values"] += bs - len(res)
            if res and (min(res) < INT16_MIN or max(res) > INT16_MAX):
                raise ResidualRangeError(f"frame {frame_no}: residual range [{min(res)}, {max(res)}] exceeds int16")
            out.extend(res)
        if wasted:
            x = [v << wasted for v in x]
        a = array("h", x)
        if sys.byteorder != "little":
            a.byteswap()
        md5.update(a.tobytes())
        samples += bs
        frame_no += 1
        pos = end + 2
    stats["frames"] = frame_no
    stats["samples"] = samples
    stats["residual_values"] = len(out)
    if samples != total:
        raise FlacError(f"decoded {samples} samples, STREAMINFO says {total}")
    if md5.hexdigest() != info["md5"]:
        raise FlacError(f"PCM MD5 {md5.hexdigest()} != STREAMINFO MD5 {info['md5']}")
    return info, out, stats
