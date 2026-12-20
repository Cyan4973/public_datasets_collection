"""Minimal pure-stdlib netCDF-3 header parser (classic CDF-1 and 64-bit-offset CDF-2).

Grammar (NetCDF Classic Format Specification):
  header   = magic numrecs dim_list gatt_list var_list
  magic    = 'C' 'D' 'F' VERSION            (VERSION 1 = classic, 2 = 64-bit offset)
  numrecs  = NON_NEG | STREAMING            (4-byte big-endian)
  dim_list = ABSENT | NC_DIMENSION nelems [dim ...]
  gatt_list, vatt_list = ABSENT | NC_ATTRIBUTE nelems [attr ...]
  var_list = ABSENT | NC_VARIABLE nelems [var ...]
  dim  = name dim_length                    (0 = record dimension)
  attr = name nc_type nelems [values, padded to 4 bytes]
  var  = name nelems [dimid ...] vatt_list nc_type vsize begin
         (begin is a 4-byte OFFSET for CDF-1, 8-byte for CDF-2)
  name = nelems namestring (padded to 4 bytes)
  ABSENT = ZERO ZERO (8 zero bytes); tags: 0x0A dim, 0x0B var, 0x0C attr.
All integers are big-endian.  CDF-5 (VERSION 5) is rejected.

parse_header(buf) returns a dict, or raises Truncated if buf ends before the
header does (callers then fetch a longer prefix), or ValueError if malformed.
"""
import struct

NC_DIMENSION, NC_VARIABLE, NC_ATTRIBUTE = 0x0A, 0x0B, 0x0C
TYPES = {1: ("b", 1), 2: ("c", 1), 3: ("h", 2), 4: ("i", 4), 5: ("f", 4), 6: ("d", 8)}
TYPE_NAMES = {1: "byte", 2: "char", 3: "short", 4: "int", 5: "float", 6: "double"}


class Truncated(Exception):
    pass


class _R:
    def __init__(self, buf):
        self.b = buf
        self.p = 0

    def take(self, n):
        if n < 0:
            raise ValueError("negative length")
        if self.p + n > len(self.b):
            raise Truncated("header extends past %d bytes" % len(self.b))
        out = self.b[self.p:self.p + n]
        self.p += n
        return out

    def u32(self):
        return struct.unpack(">I", self.take(4))[0]

    def u64(self):
        return struct.unpack(">Q", self.take(8))[0]

    def name(self):
        n = self.u32()
        if n > 1 << 16:
            raise ValueError("implausible name length %d" % n)
        s = self.take(n)
        self.take((4 - n % 4) % 4)
        return s.decode("utf-8")


def _attrs(r):
    tag, n = r.u32(), r.u32()
    if tag == 0 and n == 0:
        return {}
    if tag != NC_ATTRIBUTE:
        raise ValueError("expected NC_ATTRIBUTE tag, got 0x%x" % tag)
    out = {}
    for _ in range(n):
        nm = r.name()
        t = r.u32()
        if t not in TYPES:
            raise ValueError("bad attribute type %d for %s" % (t, nm))
        cnt = r.u32()
        code, sz = TYPES[t]
        raw = r.take(cnt * sz)
        r.take((4 - (cnt * sz) % 4) % 4)
        if t == 2:
            val = raw.decode("latin-1").rstrip("\x00")
        else:
            val = list(struct.unpack(">%d%s" % (cnt, code), raw))
        out[nm] = val
    return out


def parse_header(buf):
    r = _R(buf)
    magic = r.take(4)
    if magic[:3] != b"CDF":
        raise ValueError("not a netCDF classic file (magic %r)" % magic)
    version = magic[3]
    if version not in (1, 2):
        raise ValueError("unsupported netCDF version byte %d (only CDF-1/CDF-2)" % version)
    numrecs = r.u32()
    tag, n = r.u32(), r.u32()
    dims = []
    if not (tag == 0 and n == 0):
        if tag != NC_DIMENSION:
            raise ValueError("expected NC_DIMENSION tag, got 0x%x" % tag)
        for _ in range(n):
            nm = r.name()
            dims.append((nm, r.u32()))
    gatts = _attrs(r)
    tag, n = r.u32(), r.u32()
    variables = {}
    order = []
    if not (tag == 0 and n == 0):
        if tag != NC_VARIABLE:
            raise ValueError("expected NC_VARIABLE tag, got 0x%x" % tag)
        for _ in range(n):
            nm = r.name()
            nd = r.u32()
            dimids = [r.u32() for _ in range(nd)]
            for d in dimids:
                if d >= len(dims):
                    raise ValueError("variable %s references dimid %d" % (nm, d))
            vatts = _attrs(r)
            t = r.u32()
            if t not in TYPES:
                raise ValueError("bad variable type %d for %s" % (t, nm))
            vsize = r.u32()
            begin = r.u32() if version == 1 else r.u64()
            is_rec = bool(dimids) and dims[dimids[0]][1] == 0
            variables[nm] = {
                "name": nm, "dimids": dimids, "dims": [dims[d][0] for d in dimids],
                "shape": [dims[d][1] for d in dimids], "attrs": vatts, "type": t,
                "type_name": TYPE_NAMES[t], "vsize": vsize, "begin": begin, "is_record": is_rec,
            }
            order.append(nm)
    return {"version": version, "numrecs": numrecs, "dims": dims, "gatts": gatts,
            "vars": variables, "var_order": order, "header_len": r.p}


# ---------------------------------------------------------------- synthetic writer (self-test only)
def _wname(s):
    b = s.encode()
    return struct.pack(">I", len(b)) + b + b"\x00" * ((4 - len(b) % 4) % 4)


def _wattrs(attrs):
    if not attrs:
        return b"\x00" * 8
    out = struct.pack(">II", NC_ATTRIBUTE, len(attrs))
    for nm, (t, val) in attrs.items():
        code, sz = TYPES[t]
        if t == 2:
            raw = val.encode("latin-1")
            cnt = len(raw)
        else:
            cnt = len(val)
            raw = struct.pack(">%d%s" % (cnt, code), *val)
        out += _wname(nm) + struct.pack(">II", t, cnt) + raw + b"\x00" * ((4 - len(raw) % 4) % 4)
    return out


def write_synthetic(version, dims, gatts, variables, numrecs=0):
    """variables: list of (name, dimids, attrs, type, data_bytes); returns full file bytes.
    Non-record variables only; data laid out in order after the header."""
    def header(begins):
        h = b"CDF" + bytes([version]) + struct.pack(">I", numrecs)
        h += (struct.pack(">II", NC_DIMENSION, len(dims)) + b"".join(_wname(n) + struct.pack(">I", l) for n, l in dims)) if dims else b"\x00" * 8
        h += _wattrs(gatts)
        if variables:
            h += struct.pack(">II", NC_VARIABLE, len(variables))
            for (nm, dimids, attrs, t, data), bg in zip(variables, begins):
                vsize = len(data) + ((4 - len(data) % 4) % 4)
                h += _wname(nm) + struct.pack(">I", len(dimids)) + b"".join(struct.pack(">I", d) for d in dimids)
                h += _wattrs(attrs) + struct.pack(">II", t, vsize)
                h += struct.pack(">I", bg) if version == 1 else struct.pack(">Q", bg)
        else:
            h += b"\x00" * 8
        return h
    hl = len(header([0] * len(variables)))
    begins, pos = [], hl + 12  # a little gap, like real files may have
    for v in variables:
        begins.append(pos)
        pos += len(v[4]) + ((4 - len(v[4]) % 4) % 4)
    h = header(begins)
    assert len(h) == hl
    body = bytearray(h + b"\x00" * 12)
    for v in variables:
        body += v[4] + b"\x00" * ((4 - len(v[4]) % 4) % 4)
    return bytes(body), begins
