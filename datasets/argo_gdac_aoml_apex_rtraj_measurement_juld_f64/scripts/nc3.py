#!/usr/bin/env python3
"""Minimal pure-stdlib classic netCDF-3 reader (CDF-1 and CDF-2 / 64-bit offset).

Implements the header grammar of the netCDF classic format specification:
magic, numrecs (including the streaming value 0xFFFFFFFF), dim_list, gatt_list,
var_list with per-variable attributes, nc_type, vsize and begin (32-bit in
CDF-1, 64-bit in CDF-2).  Record variables are interleaved: record r of a
record variable starts at begin + r * recsize, where recsize is the sum of the
vsize of all record variables, except that a file with exactly ONE record
variable uses the unpadded per-record size (no record padding).
CDF-5 (64-bit data) and HDF5/netCDF-4 inputs are rejected.
"""
from __future__ import annotations

import struct

NC_BYTE, NC_CHAR, NC_SHORT, NC_INT, NC_FLOAT, NC_DOUBLE = 1, 2, 3, 4, 5, 6
TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 4, 6: 8}
TYPE_CODE = {1: "b", 3: "h", 4: "i", 5: "f", 6: "d"}
STREAMING = 0xFFFFFFFF


class NcError(ValueError):
    pass


class _Reader:
    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0

    def take(self, n: int) -> bytes:
        end = self.pos + n
        if n < 0 or end > len(self.data):
            raise NcError("netCDF header truncated")
        out = self.data[self.pos:end]
        self.pos = end
        return out

    def u32(self) -> int:
        return struct.unpack(">I", self.take(4))[0]

    def u64(self) -> int:
        return struct.unpack(">Q", self.take(8))[0]

    def name(self) -> str:
        n = self.u32()
        raw = self.take(n)
        self.take((-n) % 4)
        return raw.decode("utf-8", "strict")


def _values(nc_type: int, raw: bytes):
    if nc_type == NC_CHAR:
        return raw.decode("latin-1").rstrip("\x00")
    if nc_type not in TYPE_CODE:
        raise NcError(f"unsupported nc_type {nc_type}")
    count = len(raw) // TYPE_SIZE[nc_type]
    return list(struct.unpack(">" + TYPE_CODE[nc_type] * count, raw))


def _attrs(r: _Reader) -> dict:
    tag, count = r.u32(), r.u32()
    if tag == 0 and count == 0:
        return {}
    if tag != 12:
        raise NcError(f"bad attribute tag {tag}")
    out = {}
    for _ in range(count):
        name = r.name()
        nc_type, nelems = r.u32(), r.u32()
        if nc_type not in TYPE_SIZE:
            raise NcError(f"unsupported attribute type {nc_type}")
        nbytes = TYPE_SIZE[nc_type] * nelems
        raw = r.take(nbytes)
        r.take((-nbytes) % 4)
        out[name] = _values(nc_type, raw)
    return out


def parse_header(data: bytes, file_size: int | None = None) -> dict:
    """Parse a classic netCDF header from `data` (a prefix or the whole file)."""
    magic = data[:4]
    if magic == b"CDF\x05":
        raise NcError("CDF-5 is not supported")
    if magic not in (b"CDF\x01", b"CDF\x02"):
        raise NcError(f"not classic netCDF (magic {magic!r})")
    off64 = magic[3] == 2
    r = _Reader(data)
    r.take(4)
    numrecs = r.u32()
    tag, ndims = r.u32(), r.u32()
    dims = []
    if not (tag == 0 and ndims == 0):
        if tag != 10:
            raise NcError(f"bad dimension tag {tag}")
        for _ in range(ndims):
            dims.append((r.name(), r.u32()))
    gatts = _attrs(r)
    tag, nvars = r.u32(), r.u32()
    variables = {}
    order = []
    if not (tag == 0 and nvars == 0):
        if tag != 11:
            raise NcError(f"bad variable tag {tag}")
        for _ in range(nvars):
            name = r.name()
            rank = r.u32()
            dimids = [r.u32() for _ in range(rank)]
            for d in dimids:
                if d >= len(dims):
                    raise NcError(f"{name}: bad dimension id {d}")
            atts = _attrs(r)
            nc_type = r.u32()
            if nc_type not in TYPE_SIZE:
                raise NcError(f"{name}: unsupported type {nc_type}")
            vsize = r.u32()
            begin = r.u64() if off64 else r.u32()
            is_rec = bool(dimids) and dims[dimids[0]][1] == 0
            for d in dimids[1:]:
                if dims[d][1] == 0:
                    raise NcError(f"{name}: record dimension not outermost")
            inner = 1
            for d in (dimids[1:] if is_rec else dimids):
                inner *= dims[d][1]
            variables[name] = {
                "name": name, "dims": [dims[d][0] for d in dimids], "type": nc_type,
                "attrs": atts, "vsize": vsize, "begin": begin, "is_record": is_rec,
                "inner_count": inner, "inner_bytes": inner * TYPE_SIZE[nc_type],
            }
            order.append(name)
    rec_vars = [variables[n] for n in order if variables[n]["is_record"]]
    if len(rec_vars) == 1:
        recsize = rec_vars[0]["inner_bytes"]  # single record variable: no padding
    else:
        recsize = sum(v["vsize"] for v in rec_vars)
    rec_begin = min((v["begin"] for v in rec_vars), default=None)
    streaming = numrecs == STREAMING
    if streaming:
        if file_size is None or not rec_vars or recsize == 0:
            raise NcError("streaming numrecs needs the file size")
        numrecs = (file_size - rec_begin) // recsize
    return {
        "format": "CDF2" if off64 else "CDF1", "numrecs": numrecs, "streaming": streaming,
        "dims": dims, "gatts": gatts, "vars": variables, "order": order,
        "recsize": recsize, "rec_begin": rec_begin, "header_end": r.pos,
    }


def read_var_raw(data: bytes, hdr: dict, name: str) -> list[bytes]:
    """Return the variable's big-endian payload as a list of per-record chunks
    (record variable) or a single chunk (fixed variable)."""
    v = hdr["vars"][name]
    if not v["is_record"]:
        end = v["begin"] + v["inner_bytes"]
        if end > len(data):
            raise NcError(f"{name}: data truncated")
        return [data[v["begin"]:end]]
    n, step, size = hdr["numrecs"], hdr["recsize"], v["inner_bytes"]
    last = v["begin"] + (n - 1) * step + size if n else 0
    if last > len(data):
        raise NcError(f"{name}: record data truncated ({last} > {len(data)})")
    return [data[v["begin"] + i * step: v["begin"] + i * step + size] for i in range(n)]


def read_var(data: bytes, hdr: dict, name: str):
    v = hdr["vars"][name]
    raw = b"".join(read_var_raw(data, hdr, name))
    return _values(v["type"], raw)
