"""Minimal pure-stdlib parser for classic netCDF-3 headers (CDF-1 and CDF-2).

Only the header is parsed: dimensions, global attributes and variable
descriptors (name, dimension ids, attributes, external type, vsize, begin).
Spec: https://docs.unidata.ucar.edu/netcdf-c/current/file_format_specifications.html
All header integers are big-endian.
"""

import struct

NC_DIMENSION = 0x0A
NC_VARIABLE = 0x0B
NC_ATTRIBUTE = 0x0C

# external type -> (struct code, size)
NC_TYPES = {
    1: ("b", 1),  # NC_BYTE
    2: ("c", 1),  # NC_CHAR
    3: ("h", 2),  # NC_SHORT
    4: ("i", 4),  # NC_INT
    5: ("f", 4),  # NC_FLOAT
    6: ("d", 8),  # NC_DOUBLE
}
TYPE_NAMES = {1: "byte", 2: "char", 3: "short", 4: "int", 5: "float", 6: "double"}


class NC3Error(ValueError):
    pass


class _Reader:
    def __init__(self, buf):
        self.buf = buf
        self.pos = 0

    def need(self, n):
        if self.pos + n > len(self.buf):
            raise NC3Error("header truncated at offset %d (need %d bytes)" % (self.pos, n))

    def u32(self):
        self.need(4)
        (v,) = struct.unpack_from(">I", self.buf, self.pos)
        self.pos += 4
        return v

    def u64(self):
        self.need(8)
        (v,) = struct.unpack_from(">Q", self.buf, self.pos)
        self.pos += 8
        return v

    def raw(self, n):
        self.need(n)
        b = bytes(self.buf[self.pos:self.pos + n])
        self.pos += n
        return b

    def pad4(self, n):
        rem = (-n) % 4
        if rem:
            pad = self.raw(rem)
            if pad != b"\x00" * rem:
                raise NC3Error("non-zero header padding at offset %d" % (self.pos - rem))

    def name(self):
        n = self.u32()
        if n == 0 or n > 4096:
            raise NC3Error("bad name length %d at offset %d" % (n, self.pos - 4))
        s = self.raw(n)
        self.pad4(n)
        return s.decode("utf-8")


def _read_atts(r):
    tag = r.u32()
    count = r.u32()
    if tag == 0:
        if count != 0:
            raise NC3Error("ABSENT attribute list with nonzero count")
        return {}
    if tag != NC_ATTRIBUTE:
        raise NC3Error("expected NC_ATTRIBUTE tag, got 0x%x" % tag)
    atts = {}
    for _ in range(count):
        name = r.name()
        nc_type = r.u32()
        nelems = r.u32()
        if nc_type not in NC_TYPES:
            raise NC3Error("unknown attribute type %d for %s" % (nc_type, name))
        code, size = NC_TYPES[nc_type]
        data = r.raw(nelems * size)
        r.pad4(nelems * size)
        if nc_type == 2:
            value = data.rstrip(b"\x00").decode("utf-8", "replace")
        else:
            value = list(struct.unpack(">%d%s" % (nelems, code), data))
        atts[name] = (TYPE_NAMES[nc_type], value)
    return atts


def parse_header(buf):
    """Parse a netCDF-3 header from the leading bytes of a file.

    Returns a dict with keys version, numrecs, dims (list of (name, length)),
    gatts, vars (list of dicts) and header_end (offset just past the header).
    Raises NC3Error if buf is not a complete classic netCDF header.
    """
    r = _Reader(buf)
    magic = r.raw(4)
    if magic[:3] != b"CDF" or magic[3] not in (1, 2):
        raise NC3Error("not a classic netCDF-3 file (magic %r)" % magic)
    version = magic[3]
    numrecs = r.u32()
    tag = r.u32()
    count = r.u32()
    dims = []
    if tag == NC_DIMENSION:
        for _ in range(count):
            dims.append((r.name(), r.u32()))
    elif not (tag == 0 and count == 0):
        raise NC3Error("bad dimension list tag 0x%x" % tag)
    gatts = _read_atts(r)
    tag = r.u32()
    count = r.u32()
    variables = []
    if tag == NC_VARIABLE:
        for _ in range(count):
            name = r.name()
            ndims = r.u32()
            dimids = [r.u32() for _ in range(ndims)]
            for d in dimids:
                if d >= len(dims):
                    raise NC3Error("variable %s references dimension %d" % (name, d))
            atts = _read_atts(r)
            nc_type = r.u32()
            if nc_type not in NC_TYPES:
                raise NC3Error("unknown variable type %d for %s" % (nc_type, name))
            vsize = r.u32()
            begin = r.u32() if version == 1 else r.u64()
            variables.append({
                "name": name,
                "dimids": dimids,
                "dims": [dims[d][0] for d in dimids],
                "shape": [dims[d][1] for d in dimids],
                "atts": atts,
                "type": TYPE_NAMES[nc_type],
                "vsize": vsize,
                "begin": begin,
            })
    elif not (tag == 0 and count == 0):
        raise NC3Error("bad variable list tag 0x%x" % tag)
    return {
        "version": version,
        "numrecs": numrecs,
        "dims": dims,
        "gatts": gatts,
        "vars": variables,
        "header_end": r.pos,
    }


def find_var(header, name):
    for v in header["vars"]:
        if v["name"] == name:
            return v
    raise NC3Error("variable %s not found" % name)
