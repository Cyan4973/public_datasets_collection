#!/usr/bin/env python3
"""Independent global_gain extractor used by verify.sh.

Deliberately shares no code with mp3_side_info.py: frame headers are checked
with a fixed 32-bit mask comparison, global_gain is taken by byte arithmetic
(side-info bits 30..37 for MPEG-2 mono), and tags are located independently.
"""
from __future__ import annotations

import struct

# MPEG-2 Layer III, 64 kbit/s, 22050 Hz, mono. Mask covers sync, version,
# layer, bitrate index, sample-rate index and channel mode; protection,
# padding, private, mode-extension, copyright, original, emphasis are free.
HEADER_MASK = 0xFFFEFCC0
HEADER_VALUE = 0xFFF280C0


class VerifyError(ValueError):
    pass


def _ss(b: bytes) -> int:
    return (b[0] & 0x7F) << 21 | (b[1] & 0x7F) << 14 | (b[2] & 0x7F) << 7 | (b[3] & 0x7F)


def extract(data: bytes) -> tuple[bytes, dict]:
    p = 0
    while data.startswith(b"ID3", p):
        footer = 10 if data[p + 3] == 4 and data[p + 5] & 0x10 else 0
        p += 10 + _ss(data[p + 6:p + 10]) + footer
        while data[p] == 0:
            p += 1
    end = len(data)
    changed = True
    while changed:
        changed = False
        if data[end - 128:end - 125] == b"TAG":
            end -= 128
            changed = True
        elif data[end - 9:end] == b"LYRICS200":
            end -= int(data[end - 15:end - 9]) + 15
            changed = True
        elif data[end - 32:end - 24] == b"APETAGEX":
            size, _n, flags = struct.unpack("<III", data[end - 20:end - 8])
            end -= size + (32 if flags >> 31 else 0)
            changed = True
        elif data[end - 10:end - 7] == b"3DI":
            end -= _ss(data[end - 4:end]) + 20
            changed = True
    start = p
    out = bytearray()
    first = True
    info = {}
    while p < end:
        if data.startswith(b"TAG", p) and 128 < end - p <= 512:
            info["oversized_id3v1"] = end - p  # UTF-8-inflated ID3v1 written by the archive's tagger
            end = p
            break
        h = int.from_bytes(data[p:p + 4], "big")
        if h & HEADER_MASK != HEADER_VALUE:
            raise VerifyError(f"bad frame header {h:08x} at {p}")
        length = 208 + ((h >> 9) & 1)
        if p + length > end:
            raise VerifyError("truncated frame")
        si = p + 4 + (0 if h & 0x10000 else 2)
        if first:
            first = False
            if data[si + 9:si + 13] in (b"Info", b"Xing"):
                flags = struct.unpack(">I", data[si + 13:si + 17])[0]
                if flags & 3 == 3:
                    info["frames"], info["bytes"] = struct.unpack(">II", data[si + 17:si + 25])
                lame_at = si + 17 + 4 * (flags & 1) + 4 * ((flags >> 1) & 1) + 100 * ((flags >> 2) & 1) + 4 * ((flags >> 3) & 1)
                info["encoder"] = data[lame_at:lame_at + 9].decode("latin-1")
                p += length
                continue
        out.append(((data[si + 3] & 0x03) << 6) | (data[si + 4] >> 2))
        p += length
    info["audio_bytes"] = end - start
    return bytes(out), info
