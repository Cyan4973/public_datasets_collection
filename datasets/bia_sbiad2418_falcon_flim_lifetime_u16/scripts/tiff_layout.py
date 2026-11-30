#!/usr/bin/env python3
"""Pure-stdlib parser for the S-BIAD2418 ImageJ two-plane TIFF layout.

The raw FLIM TIFFs are classic little-endian TIFF files written by ImageJ
1.48v: an 8-byte header, plane 0 (photon counts), plane 1 (fast-FLIM
lifetime), then the IFD chain at the file tail.  This module parses the IFD
chain from the header and a tail buffer (bytes ``[tail_base, file_size)``)
and validates that both IFDs describe an uncompressed 16-bit single-sample
plane whose strips are contiguous and laid out exactly as

    plane 0: [8, 8 + W*H*2)
    plane 1: [8 + W*H*2, 8 + 2*W*H*2)

Usage as a script:  tiff_layout.py HEADER8 TAIL TAIL_BASE FILE_SIZE
prints the validated layout as JSON.
"""
from __future__ import annotations

import json
import struct
import sys

TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 16: 8}
TYPE_FMT = {1: "B", 3: "H", 4: "I", 6: "b", 8: "h", 9: "i", 16: "Q"}


class LayoutError(ValueError):
    pass


def _read(tail: bytes, tail_base: int, offset: int, length: int) -> bytes:
    start = offset - tail_base
    if start < 0 or start + length > len(tail):
        raise LayoutError(f"IFD data at {offset}+{length} outside fetched tail [{tail_base}, {tail_base + len(tail)})")
    return tail[start : start + length]


def parse_ifds(header: bytes, tail: bytes, tail_base: int) -> list[dict[int, tuple]]:
    if len(header) < 8 or header[:4] != b"II*\x00":
        raise LayoutError("not a classic little-endian TIFF header")
    (offset,) = struct.unpack_from("<I", header, 4)
    ifds: list[dict[int, tuple]] = []
    seen = set()
    while offset:
        if offset in seen or len(ifds) > 16:
            raise LayoutError("IFD loop or too many IFDs")
        seen.add(offset)
        (count,) = struct.unpack("<H", _read(tail, tail_base, offset, 2))
        raw = _read(tail, tail_base, offset + 2, count * 12 + 4)
        entries: dict[int, tuple] = {}
        for i in range(count):
            tag, typ, n, val = struct.unpack_from("<HHI4s", raw, i * 12)
            size = TYPE_SIZES.get(typ)
            if size is None:
                raise LayoutError(f"unknown TIFF type {typ} for tag {tag}")
            nbytes = size * n
            data = val[:nbytes] if nbytes <= 4 else _read(tail, tail_base, struct.unpack("<I", val)[0], nbytes)
            if typ == 2:
                entries[tag] = (data.rstrip(b"\x00").decode("latin-1"),)
            elif typ in (5, 10):
                fmt = "<" + ("I" if typ == 5 else "i") * (2 * n)
                v = struct.unpack(fmt, data)
                entries[tag] = tuple(zip(v[0::2], v[1::2]))
            elif typ in TYPE_FMT:
                entries[tag] = struct.unpack("<" + TYPE_FMT[typ] * n, data)
            else:
                entries[tag] = (data,)
        ifds.append(entries)
        (offset,) = struct.unpack_from("<I", raw, count * 12)
    return ifds


def validate_layout(header: bytes, tail: bytes, tail_base: int, file_size: int) -> dict:
    ifds = parse_ifds(header, tail, tail_base)
    if len(ifds) != 2:
        raise LayoutError(f"expected 2 IFDs (counts, lifetime), found {len(ifds)}")
    first = ifds[0]
    width = first.get(256, (0,))[0]
    height = first.get(257, (0,))[0]
    if width <= 0 or height <= 0:
        raise LayoutError("missing image dimensions")
    plane_bytes = width * height * 2
    description = first.get(270, ("",))[0]
    for key in ("ImageJ=", "images=2", "channels=2"):
        if key not in description:
            raise LayoutError(f"ImageJ description lacks {key!r}: {description!r}")
    for index, ifd in enumerate(ifds):
        def tag(t, default=None):
            v = ifd.get(t)
            return default if v is None else v[0]
        if tag(256) != width or tag(257) != height:
            raise LayoutError(f"IFD{index} dimensions differ from IFD0")
        if tag(258) != 16:
            raise LayoutError(f"IFD{index} BitsPerSample={tag(258)} != 16")
        if tag(259, 1) != 1:
            raise LayoutError(f"IFD{index} Compression={tag(259)} != 1")
        if tag(277, 1) != 1:
            raise LayoutError(f"IFD{index} SamplesPerPixel={tag(277)} != 1")
        if tag(339, 1) != 1:
            raise LayoutError(f"IFD{index} SampleFormat={tag(339)} != 1 (unsigned)")
        if tag(284, 1) != 1:
            raise LayoutError(f"IFD{index} PlanarConfiguration={tag(284)} != 1")
        offsets = ifd.get(273)
        counts = ifd.get(279)
        if not offsets or not counts or len(offsets) != len(counts):
            raise LayoutError(f"IFD{index} strip tables missing or inconsistent")
        expected = 8 + index * plane_bytes
        for off, cnt in zip(offsets, counts):
            if off != expected:
                raise LayoutError(f"IFD{index} strip at {off}, expected contiguous {expected}")
            expected += cnt
        if expected != 8 + (index + 1) * plane_bytes:
            raise LayoutError(f"IFD{index} strips cover {expected - 8 - index * plane_bytes} bytes, expected {plane_bytes}")
    (ifd0_offset,) = struct.unpack_from("<I", header, 4)
    if ifd0_offset < 8 + 2 * plane_bytes or ifd0_offset > file_size:
        raise LayoutError("IFD0 overlaps pixel data or lies beyond EOF")
    return {
        "width": width,
        "height": height,
        "plane_bytes": plane_bytes,
        "plane0_offset": 8,
        "plane1_offset": 8 + plane_bytes,
        "ifd0_offset": ifd0_offset,
        "strips_per_plane": len(ifds[0][273]),
        "image_description": description,
    }


def main(argv: list[str]) -> int:
    header = open(argv[1], "rb").read(8)
    tail = open(argv[2], "rb").read()
    print(json.dumps(validate_layout(header, tail, int(argv[3]), int(argv[4])), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
