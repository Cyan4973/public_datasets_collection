#!/usr/bin/env python3
"""Minimal pure-stdlib Explicit VR Little Endian DICOM walker.

Walks the top-level data set of a Part 10 file element by element. Sequences
(defined or undefined length) and their items (defined or undefined length)
are traversed structurally, so tag bytes that happen to appear inside nested
values are never mistaken for top-level elements. Only the top-level elements
are returned.
"""
from __future__ import annotations

import struct

LONG_VR = {
    b"OB", b"OD", b"OF", b"OL", b"OV", b"OW", b"SQ", b"SV", b"UC", b"UN",
    b"UR", b"UT", b"UV",
}
UNDEFINED = 0xFFFFFFFF
ITEM = (0xFFFE, 0xE000)
ITEM_DELIM = (0xFFFE, 0xE00D)
SEQ_DELIM = (0xFFFE, 0xE0DD)


class DicomError(ValueError):
    pass


def _header(data: bytes, offset: int) -> tuple[tuple[int, int], bytes, int, int]:
    """Return (tag, vr, value_offset, length) for the element at offset."""
    if offset + 8 > len(data):
        raise DicomError(f"truncated element header at {offset}")
    group, element = struct.unpack_from("<HH", data, offset)
    tag = (group, element)
    if group == 0xFFFE:
        length = struct.unpack_from("<I", data, offset + 4)[0]
        return tag, b"", offset + 8, length
    vr = data[offset + 4:offset + 6]
    if len(vr) != 2 or not all(65 <= byte <= 90 for byte in vr):
        raise DicomError(f"invalid VR {vr!r} for tag {group:04X},{element:04X} at {offset}")
    if vr in LONG_VR:
        if offset + 12 > len(data):
            raise DicomError(f"truncated long-VR header at {offset}")
        if data[offset + 6:offset + 8] != b"\0\0":
            raise DicomError(f"non-zero reserved bytes at {offset}")
        return tag, vr, offset + 12, struct.unpack_from("<I", data, offset + 8)[0]
    return tag, vr, offset + 8, struct.unpack_from("<H", data, offset + 6)[0]


def _skip_item_body(data: bytes, offset: int, end: int | None) -> int:
    """Skip the elements of one item. end=None means undefined length."""
    while True:
        if end is not None and offset == end:
            return offset
        if end is not None and offset > end:
            raise DicomError("item body overruns its defined length")
        tag, vr, value_offset, length = _header(data, offset)
        if tag == ITEM_DELIM:
            if end is not None:
                raise DicomError("item delimiter inside defined-length item")
            if length != 0:
                raise DicomError("non-zero item delimiter length")
            return value_offset
        if tag[0] == 0xFFFE:
            raise DicomError(f"unexpected delimiter {tag} inside item")
        offset = _skip_value(data, tag, vr, value_offset, length)


def _skip_sequence(data: bytes, offset: int, length: int) -> int:
    end = None if length == UNDEFINED else offset + length
    while True:
        if end is not None and offset == end:
            return offset
        if end is not None and offset > end:
            raise DicomError("sequence overruns its defined length")
        tag, _, value_offset, item_length = _header(data, offset)
        if tag == SEQ_DELIM:
            if end is not None:
                raise DicomError("sequence delimiter inside defined-length sequence")
            if item_length != 0:
                raise DicomError("non-zero sequence delimiter length")
            return value_offset
        if tag != ITEM:
            raise DicomError(f"expected item tag in sequence, found {tag}")
        if item_length == UNDEFINED:
            offset = _skip_item_body(data, value_offset, None)
        else:
            if value_offset + item_length > len(data):
                raise DicomError("item overruns file")
            offset = _skip_item_body(data, value_offset, value_offset + item_length)


def _skip_value(data: bytes, tag: tuple[int, int], vr: bytes, value_offset: int, length: int) -> int:
    if vr == b"SQ" or (vr == b"UN" and length == UNDEFINED):
        return _skip_sequence(data, value_offset, length)
    if length == UNDEFINED:
        raise DicomError(f"undefined length on non-sequence element {tag} (encapsulated data?)")
    if value_offset + length > len(data):
        raise DicomError(f"element {tag} overruns file")
    return value_offset + length


def walk(data: bytes) -> list[tuple[tuple[int, int], bytes, int, int]]:
    """Return top-level (tag, vr, value_offset, length) for the whole file.

    Raises DicomError unless the walk consumes the file exactly to its end.
    """
    if len(data) < 132 or data[128:132] != b"DICM":
        raise DicomError("missing DICM preamble")
    elements = []
    offset = 132
    previous = (0, 0)
    while offset < len(data):
        tag, vr, value_offset, length = _header(data, offset)
        if tag[0] == 0xFFFE:
            raise DicomError(f"delimiter {tag} at top level")
        if tag <= previous:
            raise DicomError(f"top-level tags out of order at {tag}")
        previous = tag
        end = _skip_value(data, tag, vr, value_offset, length)
        elements.append((tag, vr, value_offset, length))
        offset = end
    if offset != len(data):
        raise DicomError("walk did not end at file end")
    return elements


def as_dict(data: bytes, elements) -> dict[tuple[int, int], tuple[bytes, int, int]]:
    return {tag: (vr, value_offset, length) for tag, vr, value_offset, length in elements}


def text(data: bytes, table, tag: tuple[int, int]) -> str | None:
    if tag not in table:
        return None
    _, value_offset, length = table[tag]
    return data[value_offset:value_offset + length].decode("ascii", "strict").strip("\0 ")


def u16(data: bytes, table, tag: tuple[int, int]) -> int | None:
    if tag not in table:
        return None
    vr, value_offset, length = table[tag]
    if vr != b"US" or length != 2:
        raise DicomError(f"tag {tag} is not a single US value")
    return struct.unpack_from("<H", data, value_offset)[0]
