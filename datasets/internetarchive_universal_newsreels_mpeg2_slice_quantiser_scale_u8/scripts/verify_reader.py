#!/usr/bin/env python3
"""Independent second reader used only by verify.sh.

Written separately from mpeg2_slices.py: it walks the program stream with
struct.unpack_from over a memoryview, accepts only MPEG-2 PES headers, finds
elementary-stream start codes with a compiled regular expression, and maps
quantiser_scale_code to quantiser_scale with the piecewise formula of
ISO/IEC 13818-2 Table 7-6 instead of a lookup table.
"""
from __future__ import annotations

import re
import struct

START = re.compile(rb"\x00\x00\x01(.)", re.S)


class VerifyError(Exception):
    pass


def scale(code: int, q_scale_type: int) -> int:
    if not 1 <= code <= 31:
        raise VerifyError(f"quantiser_scale_code {code} out of 1..31")
    if q_scale_type == 0:
        return code << 1
    if code <= 8:
        return code
    if code <= 16:
        return 2 * code - 8
    if code <= 24:
        return 4 * code - 40
    return 8 * code - 136


def video_es(raw: bytes) -> bytes:
    mv = memoryview(raw)
    size = len(raw)
    parts = []
    i = 0
    while i < size:
        if size - i < 4:
            raise VerifyError("dangling bytes at end of program stream")
        (word,) = struct.unpack_from(">I", mv, i)
        if word >> 8 != 1:
            raise VerifyError(f"no start code at offset {i}")
        sid = word & 0xFF
        if sid == 0xBA:
            if size - i < 14 or (raw[i + 4] & 0xC0) != 0x40:
                raise VerifyError(f"bad pack header at {i}")
            i += 14 + (raw[i + 13] & 0x07)
        elif sid == 0xB9:
            i += 4
        elif sid >= 0xBB:
            if size - i < 6:
                raise VerifyError("truncated packet")
            (plen,) = struct.unpack_from(">H", mv, i + 4)
            nxt = i + 6 + plen
            if nxt > size:
                raise VerifyError(f"packet at {i} overruns file")
            if sid == 0xE0:
                if (raw[i + 6] & 0xC0) != 0x80:
                    raise VerifyError(f"non-MPEG-2 video PES header at {i}")
                body = i + 9 + raw[i + 8]
                if body > nxt:
                    raise VerifyError(f"video PES header overruns packet at {i}")
                parts.append(mv[body:nxt])
            i = nxt
        else:
            raise VerifyError(f"start code 0x{sid:02X} where a pack/packet was expected at {i}")
    return b"".join(parts)


def extract(raw: bytes) -> tuple[bytearray, dict]:
    es = video_es(raw)
    out = bytearray()
    info = {"pictures": 0, "seq": set(), "seq_ext": set(), "structures": set(), "qst": [0, 0]}
    picture = None  # [q_scale_type or None, expected next row]
    rows_per_picture = None

    def finish() -> None:
        if picture is not None:
            if picture[1] != rows_per_picture + 1:
                raise VerifyError(f"picture {info['pictures']} ended after row {picture[1] - 1}")
            info["pictures"] += 1

    for mt in START.finditer(es):
        code = mt.group(1)[0]
        p = mt.end()
        if 1 <= code <= 0xAF:
            if picture is None or picture[0] is None:
                raise VerifyError("slice without picture / picture coding extension")
            if code != picture[1]:
                raise VerifyError(f"slice row {code}, expected {picture[1]} in picture {info['pictures']}")
            out.append(scale(es[p] >> 3, picture[0]))
            picture[1] += 1
            continue
        if code == 0xB5:
            ext = es[p] >> 4
            if ext == 8:
                if picture is None:
                    raise VerifyError("picture coding extension outside picture")
                bits = int.from_bytes(es[p:p + 4], "big")
                picture[0] = (bits >> 4) & 1
                info["structures"].add((bits >> 8) & 3)
                info["qst"][picture[0]] += 1
            elif ext == 1:
                bits = int.from_bytes(es[p:p + 6], "big")
                info["seq_ext"].add(((bits >> 36) & 0xFF, (bits >> 35) & 1, (bits >> 33) & 3,
                                     (bits >> 31) & 3, (bits >> 29) & 3))
            continue
        if code == 0xB2:
            continue
        finish()
        picture = None
        if code == 0xB3:
            bits = int.from_bytes(es[p:p + 4], "big")
            w, h = bits >> 20, (bits >> 8) & 0xFFF
            info["seq"].add((w, h, (bits >> 4) & 0xF, bits & 0xF))
            rows_per_picture = (h + 15) // 16
        elif code == 0x00:
            ptype = (es[p + 1] >> 3) & 7
            if ptype not in (1, 2, 3):
                raise VerifyError(f"picture_coding_type {ptype}")
            if rows_per_picture is None or not info["seq_ext"]:
                raise VerifyError("picture before sequence header + extension")
            picture = [None, 1]
    finish()
    return out, info
