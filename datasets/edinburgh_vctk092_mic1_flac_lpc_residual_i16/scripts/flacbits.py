"""Independent FLAC residual decoder for verify.sh (mono 16-bit, fixed blocksize).

It shares no code with flacres.py. The whole stream is expanded once into a
'0'/'1' text string. Fields are read by slicing that string; unary codes are
found with str.find('1'). CRC tables, the metadata reader, the frame header
parser and the predictors are written separately. It returns the FIXED/LPC
residual sequence (warm-up excluded) and the PCM MD5. verify_samples.py
compares both with the built sample and with STREAMINFO.
"""
from __future__ import annotations

import hashlib
import struct
import sys
from array import array


class BitsError(Exception):
    pass


class RangeExceeded(BitsError):
    pass


def _crc_table(poly: int, width: int) -> list:
    out = []
    mask = (1 << width) - 1
    for i in range(256):
        c = i << (width - 8)
        for _ in range(8):
            c = (c << 1) ^ poly if c >> (width - 1) & 1 else c << 1
        out.append(c & mask)
    return out


CRC8 = _crc_table(0x07, 8)
CRC16 = _crc_table(0x8005, 16)


def crc8(buf: bytes) -> int:
    c = 0
    for b in buf:
        c = CRC8[c ^ b]
    return c


def crc16(buf: bytes) -> int:
    c = 0
    for b in buf:
        c = ((c << 8) & 0xFF00) ^ CRC16[(c >> 8) ^ b]
    return c


def metadata(d: bytes) -> dict:
    if not d.startswith(b"fLaC"):
        raise BitsError("missing fLaC marker")
    p = 4
    out = {}
    while True:
        t = d[p]
        ln = int.from_bytes(d[p + 1:p + 4], "big")
        body = d[p + 4:p + 4 + ln]
        if t & 0x7F == 0:
            mn, mx = struct.unpack(">HH", body[0:4])
            packed = int.from_bytes(body[10:18], "big")
            out.update(min_bs=mn, max_bs=mx, rate=packed >> 44, channels=((packed >> 41) & 7) + 1,
                       bps=((packed >> 36) & 31) + 1, total=packed & 0xFFFFFFFFF, md5=body[18:34].hex())
        elif t & 0x7F == 4:
            vlen = struct.unpack("<I", body[:4])[0]
            out["vendor"] = body[4:4 + vlen].decode("utf-8")
        p += 4 + ln
        if t & 0x80:
            break
    out["frames_at"] = p
    return out


def decode(d: bytes):
    """Return (meta, residuals array('h'), pcm_md5_hex, frame_count)."""
    meta = metadata(d)
    if (meta["channels"], meta["bps"], meta["rate"]) != (1, 16, 48000):
        raise BitsError("not 48 kHz mono 16-bit")
    nbits = len(d) * 8
    s = format(int.from_bytes(d, "big"), "0%db" % nbits) + "0" * 64
    find = s.find
    pos = meta["frames_at"]
    residuals = array("h")
    hasher = hashlib.md5()
    frame = 0
    done = 0
    while pos < len(d):
        # ---- frame header (byte-oriented) ----
        if d[pos:pos + 2] != b"\xff\xf8":
            raise BitsError(f"sync missing at {pos}")
        b2, b3 = d[pos + 2], d[pos + 3]
        if (b2 & 15) != 10 or b3 != 0x08:
            raise BitsError(f"frame {frame}: header codes {b2:02x} {b3:02x}")
        q = pos + 4
        first = d[q]
        if first < 0x80:
            num, extra = first, 0
        elif first >= 0xE0 and first < 0xF0:
            num, extra = first & 0x0F, 2
        elif first >= 0xC0 and first < 0xE0:
            num, extra = first & 0x1F, 1
        else:
            raise BitsError("frame number too large or malformed")
        q += 1
        for _ in range(extra):
            num = num * 64 + (d[q] & 0x3F)
            q += 1
        code = b2 >> 4
        # Fixed-size codes (RFC 9639 table): libFLAC uses them for the short
        # final frame when its length is exactly one of these sizes.
        fixed_sizes = {1: 192, 2: 576, 3: 1152, 4: 2304, 5: 4608,
                       8: 256, 9: 512, 10: 1024, 11: 2048, 12: 4096,
                       13: 8192, 14: 16384, 15: 32768}
        if code in fixed_sizes:
            bs = fixed_sizes[code]
        elif code == 6:
            bs = d[q] + 1
            q += 1
        elif code == 7:
            bs = d[q] * 256 + d[q + 1] + 1
            q += 2
        else:
            raise BitsError(f"frame {frame}: blocksize code {code}")
        if crc8(d[pos:q]) != d[q]:
            raise BitsError(f"frame {frame}: CRC-8")
        if num != frame:
            raise BitsError(f"frame number {num} != {frame}")
        if bs > 4096 or (bs != 4096 and done + bs != meta["total"]):
            raise BitsError(f"frame {frame}: short block {bs} before end")
        b = (q + 1) * 8
        # ---- subframe ----
        if s[b] != "0":
            raise BitsError("padding bit")
        kind = int(s[b + 1:b + 7], 2)
        b += 7
        shiftw = 0
        if s[b] == "1":
            one = find("1", b + 1)
            shiftw = one - b
            b = one + 1
        else:
            b += 1
        width = 16 - shiftw

        def signed(lo: int, n: int) -> int:
            v = int(s[lo:lo + n], 2)
            return v - (1 << n) if s[lo] == "1" else v

        if kind == 0:
            pcm = [signed(b, width)] * bs
            b += width
        elif kind == 1:
            pcm = [signed(b + i * width, width) for i in range(bs)]
            b += bs * width
        elif 8 <= kind <= 12 or kind >= 32:
            if kind >= 32:
                order = kind - 31
            else:
                order = kind - 8
            warm = [signed(b + i * width, width) for i in range(order)]
            b += order * width
            if kind >= 32:
                precision = int(s[b:b + 4], 2) + 1
                qshift = signed(b + 4, 5)
                b += 9
                if precision > 15 or qshift < 0:
                    raise BitsError("bad LPC precision/shift")
                coef = [signed(b + i * precision, precision) for i in range(order)]
                b += order * precision
            else:
                coef = {0: [], 1: [1], 2: [2, -1], 3: [3, -3, 1], 4: [4, -6, 4, -1]}[order]
                qshift = 0
            # residual
            rmethod = int(s[b:b + 2], 2)
            if rmethod > 1:
                raise BitsError("residual method")
            pw = 4 + rmethod
            escape = (1 << pw) - 1
            porder = int(s[b + 2:b + 6], 2)
            b += 6
            per = bs >> porder
            if per << porder != bs or per < order:
                raise BitsError("partition order")
            res = []
            push = res.append
            for part in range(1 << porder):
                cnt = per - order if part == 0 else per
                param = int(s[b:b + pw], 2)
                b += pw
                if param == escape:
                    raw = int(s[b:b + 5], 2)
                    b += 5
                    for _ in range(cnt):
                        push(signed(b, raw) if raw else 0)
                        b += raw
                elif param == 0:
                    for _ in range(cnt):
                        one = find("1", b)
                        u = one - b
                        b = one + 1
                        push(-(u + 1) // 2 if u & 1 else u // 2)
                else:
                    for _ in range(cnt):
                        one = find("1", b)
                        u = ((one - b) << param) | int(s[one + 1:one + 1 + param], 2)
                        b = one + 1 + param
                        push(-(u + 1) // 2 if u & 1 else u // 2)
                if b > nbits:
                    raise BitsError("residual runs past end of stream")
            pcm = list(warm)
            if order:
                rc = list(enumerate(coef))
                for e in res:
                    t = len(pcm)
                    acc = 0
                    for j, c in rc:
                        acc += c * pcm[t - 1 - j]
                    pcm.append(e + (acc >> qshift))
            else:
                pcm.extend(res)
            if res and (min(res) < -32768 or max(res) > 32767):
                raise RangeExceeded(f"frame {frame}: residual outside int16")
            residuals.extend(res)
        else:
            raise BitsError(f"subframe type {kind}")
        if len(pcm) != bs:
            raise BitsError("block length")
        end = (b + 7) // 8
        if end + 2 > len(d) or crc16(d[pos:end]) != int.from_bytes(d[end:end + 2], "big"):
            raise BitsError(f"frame {frame}: CRC-16")
        if shiftw:
            pcm = [v * (1 << shiftw) for v in pcm]
        block = array("h", pcm)
        if sys.byteorder == "big":
            block.byteswap()
        hasher.update(block.tobytes())
        done += bs
        frame += 1
        pos = end + 2
    if done != meta["total"]:
        raise BitsError(f"{done} samples decoded, STREAMINFO total {meta['total']}")
    return meta, residuals, hasher.hexdigest(), frame
