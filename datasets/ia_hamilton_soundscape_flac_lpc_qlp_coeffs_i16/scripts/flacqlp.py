"""Pure-stdlib FLAC metadata reader and frame walker that extracts the
quantized LPC coefficients (qlp_coeff) of every LPC subframe.

Only the fixed-size parts of each frame are parsed: frame header (CRC-8
checked), subframe header, warm-up samples (skipped), QLP precision/shift,
the qlp coefficients and the 2-bit residual coding method. Residuals are not
Rice-decoded. Frame boundaries are therefore found by searching the next
sync code, and a candidate boundary is accepted only when

  * the candidate header parses, has a valid CRC-8, the stream's fixed
    parameters, and frame number == previous + 1, and
  * the CRC-16 footer of the current frame (the two bytes right before the
    candidate header) matches the CRC-16 of every byte of the current frame.

The last frame must end exactly at end of file with a valid CRC-16, and the
sum of all block sizes must equal STREAMINFO total_samples.

This module is used by build_samples.py; verify_samples.py carries an
independent re-implementation.
"""
from __future__ import annotations

import struct

PROFILE = {
    "sample_rate": 48000,
    "channels": 1,
    "bits_per_sample": 16,
    "min_blocksize": 4096,
    "max_blocksize": 4096,
}
PINNED_VENDOR = "reference libFLAC 1.3.1 20141125"
EXPECTED_PRECISION = 12


class FlacError(Exception):
    pass


def _crc8_table():
    t = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = ((c << 1) ^ 0x07) & 0xFF if c & 0x80 else (c << 1) & 0xFF
        t.append(c)
    return t


def _crc16_table():
    t = []
    for i in range(256):
        c = i << 8
        for _ in range(8):
            c = ((c << 1) ^ 0x8005) & 0xFFFF if c & 0x8000 else (c << 1) & 0xFFFF
        t.append(c)
    return t


CRC8 = _crc8_table()
CRC16 = _crc16_table()


def crc8(buf) -> int:
    c = 0
    t = CRC8
    for b in buf:
        c = t[c ^ b]
    return c


def crc16(buf) -> int:
    c = 0
    t = CRC16
    for b in buf:
        c = ((c << 8) & 0xFFFF) ^ t[(c >> 8) ^ b]
    return c


def parse_metadata(data: bytes) -> dict:
    """Parse the fLaC marker and metadata blocks. Returns STREAMINFO fields,
    the VORBIS_COMMENT vendor string and the offset of the first frame."""
    if data[:4] != b"fLaC":
        raise FlacError("missing fLaC marker")
    p = 4
    out: dict = {"blocks": []}
    while True:
        if p + 4 > len(data):
            raise FlacError("truncated metadata")
        h = data[p]
        last, btype = h >> 7, h & 0x7F
        ln = int.from_bytes(data[p + 1:p + 4], "big")
        body = data[p + 4:p + 4 + ln]
        if len(body) != ln:
            raise FlacError("truncated metadata block")
        if btype == 0:
            if ln != 34 or out["blocks"]:
                raise FlacError("STREAMINFO must be the first block, 34 bytes")
            minb, maxb = struct.unpack(">HH", body[:4])
            x = int.from_bytes(body[10:18], "big")
            out.update(
                min_blocksize=minb,
                max_blocksize=maxb,
                min_framesize=int.from_bytes(body[4:7], "big"),
                max_framesize=int.from_bytes(body[7:10], "big"),
                sample_rate=x >> 44,
                channels=((x >> 41) & 7) + 1,
                bits_per_sample=((x >> 36) & 31) + 1,
                total_samples=x & ((1 << 36) - 1),
                audio_md5=body[18:34].hex(),
            )
        elif btype == 4:
            vl = struct.unpack("<I", body[:4])[0]
            out["vendor"] = body[4:4 + vl].decode("utf-8")
        elif btype == 127:
            raise FlacError("invalid metadata block type 127")
        out["blocks"].append((btype, ln))
        p += 4 + ln
        if last:
            break
    if "sample_rate" not in out:
        raise FlacError("no STREAMINFO")
    out["audio_offset"] = p
    return out


def check_profile(meta: dict, vendor: str = PINNED_VENDOR) -> None:
    for k, v in PROFILE.items():
        if meta.get(k) != v:
            raise FlacError(f"STREAMINFO {k}={meta.get(k)} expected {v}")
    if meta.get("vendor") != vendor:
        raise FlacError(f"vendor {meta.get('vendor')!r} expected {vendor!r}")


def _blocksize(code: int, data: bytes, q: int):
    if code == 0:
        return None, q
    if code == 1:
        return 192, q
    if 2 <= code <= 5:
        return 576 << (code - 2), q
    if code == 6:
        if q + 1 > len(data):
            return None, q
        return data[q] + 1, q + 1
    if code == 7:
        if q + 2 > len(data):
            return None, q
        return int.from_bytes(data[q:q + 2], "big") + 1, q + 2
    return 256 << (code - 8), q


def try_header(data: bytes, pos: int):
    """Parse a frame header at pos for this stream profile (fixed-blocksize,
    48 kHz, mono, 16-bit). Returns (frame_number, blocksize, header_end) or
    None when the bytes at pos are not a valid header."""
    n = len(data)
    if pos + 6 > n or data[pos] != 0xFF or data[pos + 1] != 0xF8:
        return None
    b2, b3 = data[pos + 2], data[pos + 3]
    bs_code, sr_code = b2 >> 4, b2 & 0x0F
    if sr_code != 0x0A:  # 48 kHz
        return None
    if b3 != 0x08:  # channel assignment 0 (mono), sample size code 4 (16 bit), reserved 0
        return None
    if bs_code not in (6, 7, 12):
        return None
    q = pos + 4
    c = data[q]
    if c < 0x80:
        fn, extra = c, 0
    elif 0xC0 <= c < 0xE0:
        fn, extra = c & 0x1F, 1
    elif 0xE0 <= c < 0xF0:
        fn, extra = c & 0x0F, 2
    elif 0xF0 <= c < 0xF8:
        fn, extra = c & 0x07, 3
    elif 0xF8 <= c < 0xFC:
        fn, extra = c & 0x03, 4
    elif 0xFC <= c < 0xFE:
        fn, extra = c & 0x01, 5
    else:
        return None
    q += 1
    if q + extra > n:
        return None
    for _ in range(extra):
        cc = data[q]
        if cc & 0xC0 != 0x80:
            return None
        fn = (fn << 6) | (cc & 0x3F)
        q += 1
    bs, q = _blocksize(bs_code, data, q)
    if bs is None or q >= n:
        return None
    if crc8(data[pos:q]) != data[q]:
        return None
    return fn, bs, q + 1


def parse_subframe(data: bytes, pos: int, bps: int = 16, limit: int | None = None) -> dict:
    """Parse the subframe header starting at byte pos (subframes start byte
    aligned after the frame header in a mono stream). The header must end
    before byte offset limit (the frame's CRC-16 footer)."""
    if limit is None:
        limit = len(data)
    window = data[pos:min(pos + 160, limit)]
    nbits = len(window) * 8
    v = int.from_bytes(window, "big")
    bitpos = 0

    def take(k: int) -> int:
        nonlocal bitpos
        if bitpos + k > nbits:
            raise FlacError("subframe header runs past window")
        r = (v >> (nbits - bitpos - k)) & ((1 << k) - 1)
        bitpos += k
        return r

    if take(1) != 0:
        raise FlacError("subframe padding bit set")
    stype = take(6)
    wasted = 0
    if take(1):
        wasted = 1
        while take(1) == 0:
            wasted += 1
    eff = bps - wasted
    if eff <= 0:
        raise FlacError(f"wasted bits {wasted} >= bps")
    out = {"wasted": wasted}
    if stype == 0:
        out["kind"] = "CONSTANT"
    elif stype == 1:
        out["kind"] = "VERBATIM"
    elif 8 <= stype <= 12:
        out["kind"] = "FIXED"
        out["order"] = stype - 8
    elif stype >= 32:
        order = (stype & 31) + 1
        take(order * eff)  # warm-up samples, not emitted
        prec = take(4)
        if prec == 15:
            raise FlacError("invalid QLP precision code 15")
        prec += 1
        shift = take(5)
        if shift >= 16:
            shift -= 32
        coeffs = []
        half = 1 << (prec - 1)
        full = 1 << prec
        for _ in range(order):
            c = take(prec)
            coeffs.append(c - full if c >= half else c)
        method = take(2)
        if method > 1:
            raise FlacError(f"reserved residual coding method {method}")
        out.update(kind="LPC", order=order, precision=prec, shift=shift, coeffs=coeffs, residual_method=method)
    else:
        raise FlacError(f"reserved subframe type {stype}")
    return out


def walk(data: bytes, meta: dict, partial: bool = False):
    """Yield (frame_number, blocksize, subframe_dict) for every frame.

    partial=True is only for discovery probes on a range prefix: the walk
    stops silently at the last frame whose successor header was found."""
    pos = meta["audio_offset"]
    n = len(data)
    expect = 0
    total = 0
    while pos < n:
        h = try_header(data, pos)
        if h is None:
            raise FlacError(f"no valid frame header at offset {pos}")
        fn, bs, hend = h
        if fn != expect:
            raise FlacError(f"frame number {fn} at offset {pos}, expected {expect}")
        search = hend + 1
        end = None
        while True:
            j = data.find(b"\xff\xf8", search)
            if j < 0:
                break
            h2 = try_header(data, j)
            if h2 is not None and h2[0] == fn + 1 and j - 2 > hend:
                if crc16(data[pos:j - 2]) == int.from_bytes(data[j - 2:j], "big"):
                    end = j
                    break
            search = j + 1
        if end is None:
            if partial:
                return
            if crc16(data[pos:n - 2]) != int.from_bytes(data[n - 2:n], "big"):
                raise FlacError(f"last frame {fn} at offset {pos}: CRC-16 mismatch at end of file")
            end = n
        if end != n and bs != meta["max_blocksize"]:
            raise FlacError(f"frame {fn}: non-final frame with blocksize {bs}")
        # The subframe header must lie inside this frame (before the CRC-16).
        sub = parse_subframe(data, hend, limit=end - 2)
        total += bs
        yield fn, bs, sub
        pos = end
        expect += 1
    if not partial and total != meta["total_samples"]:
        raise FlacError(f"sum of block sizes {total} != total_samples {meta['total_samples']}")
