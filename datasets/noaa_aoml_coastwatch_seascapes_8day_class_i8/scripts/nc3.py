"""Minimal pure-stdlib netCDF-3 classic / 64-bit-offset header parser.

Only what this recipe needs: dimensions, global and per-variable attributes,
and per-variable (name, dim ids, nc_type, vsize, begin).  Follows the netCDF
classic format specification (big-endian, 4-byte aligned names/values).
"""
from __future__ import annotations

import struct

NC_DIMENSION = 0x0A
NC_VARIABLE = 0x0B
NC_ATTRIBUTE = 0x0C
ABSENT = 0
# nc_type -> (name, element size, struct code)
NC_TYPES = {
    1: ("byte", 1, "b"),
    2: ("char", 1, "c"),
    3: ("short", 2, "h"),
    4: ("int", 4, "i"),
    5: ("float", 4, "f"),
    6: ("double", 8, "d"),
}


class NcError(Exception):
    pass


def _pad4(n: int) -> int:
    return (n + 3) & ~3


class _Reader:
    def __init__(self, data: bytes, offset_size: int):
        self.data = data
        self.pos = 0
        self.offset_size = offset_size

    def take(self, n: int) -> bytes:
        if n < 0 or self.pos + n > len(self.data):
            raise NcError(f"header truncated at {self.pos} (need {n} bytes)")
        out = self.data[self.pos:self.pos + n]
        self.pos += n
        return out

    def u32(self) -> int:
        return struct.unpack(">I", self.take(4))[0]

    def offset(self) -> int:
        if self.offset_size == 8:
            return struct.unpack(">Q", self.take(8))[0]
        return self.u32()

    def name(self) -> str:
        n = self.u32()
        if n == 0 or n > 4096:
            raise NcError(f"implausible name length {n} at {self.pos}")
        raw = self.take(_pad4(n))
        return raw[:n].decode("utf-8")

    def attrs(self) -> dict:
        tag = self.u32()
        count = self.u32()
        if tag == ABSENT:
            if count != 0:
                raise NcError("ABSENT attribute list with nonzero count")
            return {}
        if tag != NC_ATTRIBUTE:
            raise NcError(f"expected NC_ATTRIBUTE tag, got {tag:#x}")
        out = {}
        for _ in range(count):
            name = self.name()
            nc_type = self.u32()
            nelems = self.u32()
            if nc_type not in NC_TYPES:
                raise NcError(f"attribute {name}: bad nc_type {nc_type}")
            tname, size, code = NC_TYPES[nc_type]
            raw = self.take(_pad4(nelems * size))[: nelems * size]
            if nc_type == 2:
                value = raw.decode("utf-8")
            else:
                value = list(struct.unpack(f">{nelems}{code}", raw))
            if name in out:
                raise NcError(f"duplicate attribute {name}")
            out[name] = (tname, value)
        return out


def parse_header(data: bytes) -> dict:
    """Parse a netCDF-3 header from the start of ``data``.

    Returns {"version", "numrecs", "dims": [(name, len)], "gatts": {...},
    "vars": {name: {"dims": [...ids], "atts": {...}, "type": str, "nc_type": int,
    "vsize": int, "begin": int}}, "var_order": [names], "header_end": int}.
    """
    if len(data) < 8 or data[:3] != b"CDF" or data[3] not in (1, 2):
        raise NcError("not a netCDF-3 classic/64-bit-offset file")
    version = data[3]
    r = _Reader(data, 8 if version == 2 else 4)
    r.take(4)
    numrecs = r.u32()
    tag, count = r.u32(), r.u32()
    dims = []
    if tag == NC_DIMENSION:
        for _ in range(count):
            dims.append((r.name(), r.u32()))
    elif not (tag == ABSENT and count == 0):
        raise NcError(f"bad dim_list tag {tag:#x}")
    gatts = r.attrs()
    tag, count = r.u32(), r.u32()
    variables = {}
    order = []
    if tag == NC_VARIABLE:
        for _ in range(count):
            name = r.name()
            ndims = r.u32()
            dimids = [r.u32() for _ in range(ndims)]
            for d in dimids:
                if d >= len(dims):
                    raise NcError(f"variable {name}: dim id {d} out of range")
            atts = r.attrs()
            nc_type = r.u32()
            if nc_type not in NC_TYPES:
                raise NcError(f"variable {name}: bad nc_type {nc_type}")
            vsize = r.u32()
            begin = r.offset()
            if name in variables:
                raise NcError(f"duplicate variable {name}")
            variables[name] = {"dims": dimids, "atts": atts, "type": NC_TYPES[nc_type][0],
                               "nc_type": nc_type, "vsize": vsize, "begin": begin}
            order.append(name)
    elif not (tag == ABSENT and count == 0):
        raise NcError(f"bad var_list tag {tag:#x}")
    return {"version": version, "numrecs": numrecs, "dims": dims, "gatts": gatts,
            "vars": variables, "var_order": order, "header_end": r.pos}


def _encode_name(name: str) -> bytes:
    raw = name.encode("utf-8")
    return struct.pack(">I", len(raw)) + raw + b"\0" * (_pad4(len(raw)) - len(raw))


def _encode_attrs(atts: list) -> bytes:
    if not atts:
        return struct.pack(">II", ABSENT, 0)
    out = struct.pack(">II", NC_ATTRIBUTE, len(atts))
    for name, nc_type, value in atts:
        _, size, code = NC_TYPES[nc_type]
        if nc_type == 2:
            raw = value.encode("utf-8")
            n = len(raw)
        else:
            raw = struct.pack(f">{len(value)}{code}", *value)
            n = len(value)
        out += _encode_name(name) + struct.pack(">II", nc_type, n) + raw + b"\0" * (_pad4(len(raw)) - len(raw))
    return out


def encode_classic(dims: list, gatts: list, variables: list) -> bytes:
    """Write a non-record netCDF-3 classic file (used only by the self-test).

    variables: [(name, [dimids], atts, nc_type, payload_bytes)]; payloads are
    laid out in order, each padded to 4 bytes.
    """
    def header(begins):
        h = b"CDF\x01" + struct.pack(">I", 0)
        h += struct.pack(">II", NC_DIMENSION, len(dims)) if dims else struct.pack(">II", 0, 0)
        for name, length in dims:
            h += _encode_name(name) + struct.pack(">I", length)
        h += _encode_attrs(gatts)
        h += struct.pack(">II", NC_VARIABLE, len(variables)) if variables else struct.pack(">II", 0, 0)
        for (name, dimids, atts, nc_type, payload), begin in zip(variables, begins):
            h += _encode_name(name) + struct.pack(">I", len(dimids))
            h += b"".join(struct.pack(">I", d) for d in dimids)
            h += _encode_attrs(atts) + struct.pack(">III", nc_type, _pad4(len(payload)), begin)
        return h

    hlen = len(header([0] * len(variables)))
    begins, pos = [], hlen
    for v in variables:
        begins.append(pos)
        pos += _pad4(len(v[4]))
    body = b"".join(v[4] + b"\0" * (_pad4(len(v[4])) - len(v[4])) for v in variables)
    return header(begins) + body
