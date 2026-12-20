#!/usr/bin/env python3
"""Minimal pure-stdlib reader for netCDF-3 files (classic and 64-bit offset).

Scope (reference: "NetCDF Classic and 64-bit Offset File Formats", Unidata
NetCDF Users Guide, file format specification):

* magic ``CDF\\x01`` (classic, 4-byte ``begin`` offsets) or ``CDF\\x02``
  (64-bit offset, 8-byte ``begin`` offsets); anything else is rejected
  (netCDF-4/HDF5 ``\\x89HDF`` and CDF-5 ``CDF\\x05`` included);
* ``numrecs`` either a non-negative count or STREAMING (0xFFFFFFFF), in which
  case it is derived from the file size;
* dimension, global attribute and variable lists (ABSENT lists accepted);
* external types NC_BYTE..NC_DOUBLE (1..6), all big-endian.

Record variables are those whose first dimension is the unlimited one. The
record size is the sum of every record variable's per-record ``vsize``
(each padded to 4 bytes), except that a file with exactly one record
variable stores its records unpadded. Every variable's ``vsize`` is
recomputed from its shape and compared with the header value; data extents
must lie inside the file. Anything outside this scope raises ``NC3Error``.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

NC_DIMENSION = 0x0A
NC_VARIABLE = 0x0B
NC_ATTRIBUTE = 0x0C
STREAMING = 0xFFFFFFFF

TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 4, 6: 8}
TYPE_FMT = {1: "b", 3: "h", 4: "i", 5: "f", 6: "d"}
TYPE_NAME = {1: "byte", 2: "char", 3: "short", 4: "int", 5: "float", 6: "double"}


class NC3Error(ValueError):
    pass


def _pad4(n: int) -> int:
    return (n + 3) & ~3


@dataclass
class Variable:
    name: str
    dimids: list
    shape: list            # dimension lengths; unlimited dim reported as 0
    attrs: dict
    nc_type: int
    vsize: int
    begin: int
    is_record: bool = False
    nvals_per_record: int = 0   # product of non-record dims (or all dims)


@dataclass
class NC3File:
    path: str
    version: int
    numrecs: int
    numrecs_streaming: bool
    dims: list              # [(name, length)], length 0 = unlimited
    unlimited_dimid: int
    gattrs: dict
    variables: dict = field(default_factory=dict)
    recsize: int = 0
    file_size: int = 0
    header_end: int = 0

    def var(self, name: str) -> Variable:
        if name not in self.variables:
            raise NC3Error(f"variable {name!r} not found")
        return self.variables[name]

    def read_bytes(self, fh, name: str) -> bytes:
        """Raw big-endian bytes of the full variable, in C (row-major) order."""
        v = self.var(name)
        esz = TYPE_SIZE[v.nc_type]
        n = v.nvals_per_record * esz
        if not v.is_record:
            fh.seek(v.begin)
            b = fh.read(n)
            if len(b) != n:
                raise NC3Error(f"{name}: short read")
            return b
        out = bytearray()
        for r in range(self.numrecs):
            fh.seek(v.begin + r * self.recsize)
            b = fh.read(n)
            if len(b) != n:
                raise NC3Error(f"{name}: short read in record {r}")
            out += b
        return bytes(out)

    def read_values(self, fh, name: str) -> list:
        v = self.var(name)
        if v.nc_type == 2:
            raise NC3Error(f"{name}: char variable has no numeric values")
        b = self.read_bytes(fh, name)
        n = len(b) // TYPE_SIZE[v.nc_type]
        return list(struct.unpack(f">{n}{TYPE_FMT[v.nc_type]}", b))


class _Cursor:
    def __init__(self, buf: bytes):
        self.buf = buf
        self.pos = 0

    def take(self, n: int) -> bytes:
        if n < 0 or self.pos + n > len(self.buf):
            raise NC3Error("header truncated")
        b = self.buf[self.pos:self.pos + n]
        self.pos += n
        return b

    def u32(self) -> int:
        return struct.unpack(">I", self.take(4))[0]

    def u64(self) -> int:
        return struct.unpack(">Q", self.take(8))[0]

    def name(self) -> str:
        n = self.u32()
        if n > 1 << 16:
            raise NC3Error("implausible name length")
        s = self.take(n)
        self.take(_pad4(n) - n)
        try:
            return s.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise NC3Error("name is not UTF-8") from exc

    def attrs(self) -> dict:
        tag = self.u32()
        nelems = self.u32()
        if tag == 0:
            if nelems != 0:
                raise NC3Error("malformed ABSENT attribute list")
            return {}
        if tag != NC_ATTRIBUTE:
            raise NC3Error(f"expected NC_ATTRIBUTE tag, got {tag:#x}")
        out = {}
        for _ in range(nelems):
            nm = self.name()
            t = self.u32()
            if t not in TYPE_SIZE:
                raise NC3Error(f"attribute {nm}: bad nc_type {t}")
            n = self.u32()
            raw = self.take(n * TYPE_SIZE[t])
            self.take(_pad4(len(raw)) - len(raw))
            if t == 2:
                out[nm] = raw.split(b"\0", 1)[0].decode("latin-1")
            else:
                out[nm] = list(struct.unpack(f">{n}{TYPE_FMT[t]}", raw))
        return out


def parse(path: str, header_bytes: bytes | None = None, file_size: int | None = None) -> NC3File:
    """Parse the header of a netCDF-3 file.

    If ``header_bytes`` is given (a prefix of the file) it is used instead of
    reading the file; ``file_size`` must then be the full object size.
    """
    import os
    if header_bytes is None:
        file_size = os.path.getsize(path)
        with open(path, "rb") as fh:
            header_bytes = fh.read(min(file_size, 1 << 20))
    if file_size is None:
        raise NC3Error("file_size required with header_bytes")
    c = _Cursor(header_bytes)
    magic = c.take(4)
    if magic[:3] != b"CDF" or magic[3] not in (1, 2):
        raise NC3Error(f"not a netCDF-3 classic/64-bit-offset file (magic {magic!r})")
    version = magic[3]
    numrecs = c.u32()
    streaming = numrecs == STREAMING

    tag = c.u32()
    nd = c.u32()
    dims = []
    if tag == 0:
        if nd != 0:
            raise NC3Error("malformed ABSENT dim list")
    elif tag == NC_DIMENSION:
        for _ in range(nd):
            dims.append((c.name(), c.u32()))
    else:
        raise NC3Error(f"expected NC_DIMENSION tag, got {tag:#x}")
    unl = [i for i, (_, ln) in enumerate(dims) if ln == 0]
    if len(unl) > 1:
        raise NC3Error("more than one unlimited dimension")
    unlimited = unl[0] if unl else -1

    gattrs = c.attrs()

    tag = c.u32()
    nv = c.u32()
    variables: dict = {}
    if tag == 0:
        if nv != 0:
            raise NC3Error("malformed ABSENT var list")
    elif tag != NC_VARIABLE:
        raise NC3Error(f"expected NC_VARIABLE tag, got {tag:#x}")
    order = []
    for _ in range(nv):
        nm = c.name()
        ndims = c.u32()
        dimids = [c.u32() for _ in range(ndims)]
        for d in dimids:
            if d >= len(dims):
                raise NC3Error(f"{nm}: bad dimid {d}")
        vat = c.attrs()
        t = c.u32()
        if t not in TYPE_SIZE:
            raise NC3Error(f"{nm}: bad nc_type {t}")
        vsize = c.u32()
        begin = c.u32() if version == 1 else c.u64()
        shape = [dims[d][1] for d in dimids]
        is_rec = bool(dimids) and dimids[0] == unlimited
        for d in dimids[1:]:
            if d == unlimited:
                raise NC3Error(f"{nm}: unlimited dimension not first")
        n = 1
        for ln in (shape[1:] if is_rec else shape):
            n *= ln
        if nm in variables:
            raise NC3Error(f"duplicate variable {nm}")
        variables[nm] = Variable(nm, dimids, shape, vat, t, vsize, begin, is_rec, n)
        order.append(nm)
    header_end = c.pos

    recvars = [variables[n] for n in order if variables[n].is_record]
    for v in variables.values():
        raw = v.nvals_per_record * TYPE_SIZE[v.nc_type]
        want = _pad4(raw)
        if v.vsize != want and not (v.vsize == 0xFFFFFFFF and want >= 1 << 32):
            raise NC3Error(f"{v.name}: header vsize {v.vsize} != computed {want}")
        if v.begin < header_end:
            raise NC3Error(f"{v.name}: begin {v.begin} inside header ({header_end})")
    if len(recvars) == 1:
        recsize = recvars[0].nvals_per_record * TYPE_SIZE[recvars[0].nc_type]
    else:
        recsize = sum(v.vsize for v in recvars)

    if streaming:
        if not recvars or recsize == 0:
            raise NC3Error("STREAMING numrecs without record variables")
        rec_begin = min(v.begin for v in recvars)
        if file_size < rec_begin:
            raise NC3Error("file shorter than record section start")
        numrecs = (file_size - rec_begin) // recsize

    nc = NC3File(path, version, numrecs, streaming, dims, unlimited, gattrs,
                 variables, recsize, file_size, header_end)
    for v in variables.values():
        esz = TYPE_SIZE[v.nc_type]
        if v.is_record:
            end = v.begin + (numrecs - 1) * recsize + v.nvals_per_record * esz if numrecs else v.begin
        else:
            end = v.begin + v.nvals_per_record * esz
        if end > file_size:
            raise NC3Error(f"{v.name}: data extends past end of file ({end} > {file_size})")
    if recvars:
        offs = sorted(v.begin for v in recvars)
        if offs[-1] - offs[0] >= recsize and len(recvars) > 1:
            raise NC3Error("record variable offsets exceed record size")
    return nc


# --------------------------------------------------------------------------
# Synthetic writer used only by the self-test.

def _w_name(s: str) -> bytes:
    b = s.encode()
    return struct.pack(">I", len(b)) + b + b"\0" * (_pad4(len(b)) - len(b))


def _w_attrs(attrs: list) -> bytes:
    if not attrs:
        return struct.pack(">II", 0, 0)
    out = struct.pack(">II", NC_ATTRIBUTE, len(attrs))
    for nm, t, val in attrs:
        if t == 2:
            raw = val.encode()
            n = len(raw)
        else:
            n = len(val)
            raw = struct.pack(f">{n}{TYPE_FMT[t]}", *val)
        out += _w_name(nm) + struct.pack(">II", t, n) + raw + b"\0" * (_pad4(len(raw)) - len(raw))
    return out


def write_synthetic(dims: list, gattrs: list, variables: list, numrecs: int,
                    version: int = 1, streaming: bool = False) -> bytes:
    """Write a netCDF-3 file. variables: [(name, dimids, attrs, nc_type, values)]
    where values is a flat list (record vars: numrecs * per-record values)."""
    unl = [i for i, (_, ln) in enumerate(dims) if ln == 0]
    unlimited = unl[0] if unl else -1

    def nper(dimids):
        n = 1
        for d in dimids:
            if d != unlimited:
                n *= dims[d][1]
        return n

    infos = []
    for nm, dimids, attrs, t, vals in variables:
        isrec = bool(dimids) and dimids[0] == unlimited
        raw = nper(dimids) * TYPE_SIZE[t]
        infos.append((nm, dimids, attrs, t, vals, isrec, raw, _pad4(raw)))
    boff = 4 if version == 1 else 8

    def header(begins):
        h = b"CDF" + bytes([version])
        h += struct.pack(">I", STREAMING if streaming else numrecs)
        h += struct.pack(">II", NC_DIMENSION, len(dims)) if dims else struct.pack(">II", 0, 0)
        for nm, ln in dims:
            h += _w_name(nm) + struct.pack(">I", ln)
        h += _w_attrs(gattrs)
        h += struct.pack(">II", NC_VARIABLE, len(infos))
        for (nm, dimids, attrs, t, vals, isrec, raw, vs), b in zip(infos, begins):
            h += _w_name(nm) + struct.pack(">I", len(dimids))
            h += b"".join(struct.pack(">I", d) for d in dimids)
            h += _w_attrs(attrs) + struct.pack(">II", t, vs)
            h += struct.pack(">I" if version == 1 else ">Q", b)
        return h

    hlen = len(header([0] * len(infos)))
    begins = [0] * len(infos)
    pos = hlen
    for i, inf in enumerate(infos):
        if not inf[5]:
            begins[i] = pos
            pos += inf[7]
    recvars = [i for i, inf in enumerate(infos) if inf[5]]
    single = len(recvars) == 1
    recsize = infos[recvars[0]][6] if single else sum(infos[i][7] for i in recvars)
    for i in recvars:
        begins[i] = pos
        pos += infos[i][6] if single else infos[i][7]
    body = bytearray(header(begins))
    assert len(body) == hlen
    for i, inf in enumerate(infos):
        if not inf[5]:
            nm, dimids, attrs, t, vals = inf[:5]
            raw = struct.pack(f">{len(vals)}{TYPE_FMT[t]}", *vals)
            body += raw + b"\0" * (inf[7] - len(raw))
    for r in range(numrecs):
        for i in recvars:
            nm, dimids, attrs, t, vals = infos[i][:5]
            n = nper(dimids)
            raw = struct.pack(f">{n}{TYPE_FMT[t]}", *vals[r * n:(r + 1) * n])
            body += raw + (b"" if single else b"\0" * (infos[i][7] - len(raw)))
    return bytes(body)
