"""Pure-stdlib parser for the header of a netCDF classic file (CDF-1 'CDF\\x01'
or CDF-2 'CDF\\x02'), as written by the EEC EDGE CfRadial exporter.

Only the header is parsed: dimensions, global attributes and the variable
list (name, dimension ids, attributes, nc_type, vsize, begin offset). Values of
non-record variables are then read from (big-endian) byte ranges at `begin`.

Format reference: NetCDF Classic Format Specification (Unidata).
  header := magic numrecs dim_list gatt_list var_list
  dim_list := ABSENT | NC_DIMENSION nelems [dim ...]       (NC_DIMENSION = 10)
  att_list := ABSENT | NC_ATTRIBUTE nelems [attr ...]      (NC_ATTRIBUTE = 12)
  var_list := ABSENT | NC_VARIABLE nelems [var ...]        (NC_VARIABLE = 11)
  ABSENT := ZERO ZERO
  name := nelems namestring(padded to 4)
  var := name nelems [dimid ...] vatt_list nc_type vsize begin
  begin is 32-bit for CDF-1 and 64-bit for CDF-2.
"""
import struct

NC_TYPES = {1: ("byte", 1, "b"), 2: ("char", 1, None), 3: ("short", 2, "h"),
            4: ("int", 4, "i"), 5: ("float", 4, "f"), 6: ("double", 8, "d")}


class HeaderError(ValueError):
    pass


class _Reader:
    def __init__(self, buf):
        self.b = buf
        self.p = 0

    def need(self, n):
        if self.p + n > len(self.b):
            raise HeaderError(f"header truncated at offset {self.p} (need {n} bytes, buffer {len(self.b)})")

    def u32(self):
        self.need(4)
        v = struct.unpack_from(">I", self.b, self.p)[0]
        self.p += 4
        return v

    def u64(self):
        self.need(8)
        v = struct.unpack_from(">Q", self.b, self.p)[0]
        self.p += 8
        return v

    def raw(self, n):
        pad = (n + 3) // 4 * 4
        self.need(pad)
        v = self.b[self.p:self.p + n]
        self.p += pad
        return v

    def name(self):
        n = self.u32()
        if n > 4096:
            raise HeaderError(f"implausible name length {n}")
        return self.raw(n).decode("utf-8")


def _list_tag(r, tag, what):
    t = r.u32()
    n = r.u32()
    if t == 0 and n == 0:
        return 0
    if t != tag:
        raise HeaderError(f"bad {what} tag {t}")
    return n


def _attrs(r):
    out = {}
    for _ in range(_list_tag(r, 12, "attribute list")):
        nm = r.name()
        ty = r.u32()
        cnt = r.u32()
        if ty not in NC_TYPES:
            raise HeaderError(f"bad attribute type {ty} for {nm}")
        _, size, code = NC_TYPES[ty]
        data = r.raw(size * cnt)
        if ty == 2:
            out[nm] = data.decode("utf-8", "replace").rstrip("\x00")
        else:
            out[nm] = struct.unpack(">" + code * cnt, data)
    return out


def parse_header(buf):
    """Return dict(version, numrecs, dims=[(name, len)], gatts, vars={name: {...}},
    header_size). Raises HeaderError on any structural problem."""
    if len(buf) < 8:
        raise HeaderError("buffer too small")
    if buf[:3] != b"CDF" or buf[3] not in (1, 2):
        raise HeaderError(f"bad magic {buf[:4]!r}")
    version = buf[3]
    r = _Reader(buf)
    r.p = 4
    numrecs = r.u32()
    dims = []
    for _ in range(_list_tag(r, 10, "dimension list")):
        dims.append((r.name(), r.u32()))
    gatts = _attrs(r)
    variables = {}
    order = []
    for _ in range(_list_tag(r, 11, "variable list")):
        nm = r.name()
        nd = r.u32()
        ids = [r.u32() for _ in range(nd)]
        for i in ids:
            if i >= len(dims):
                raise HeaderError(f"bad dim id {i} in {nm}")
        atts = _attrs(r)
        ty = r.u32()
        if ty not in NC_TYPES:
            raise HeaderError(f"bad type {ty} for variable {nm}")
        vsize = r.u32()
        begin = r.u64() if version == 2 else r.u32()
        if nm in variables:
            raise HeaderError(f"duplicate variable {nm}")
        variables[nm] = {"dims": [dims[i][0] for i in ids], "shape": [dims[i][1] for i in ids],
                         "attrs": atts, "type": NC_TYPES[ty][0], "vsize": vsize, "begin": begin}
        order.append(nm)
    return {"version": version, "numrecs": numrecs, "dims": dims, "gatts": gatts,
            "vars": variables, "order": order, "header_size": r.p}


def decode_values(var, data):
    """Decode the big-endian bytes of a non-record variable."""
    ty = var["type"]
    if ty == "char":
        return data
    code = {"byte": "b", "short": "h", "int": "i", "float": "f", "double": "d"}[ty]
    size = struct.calcsize(code)
    n = 1
    for s in var["shape"]:
        n *= s
    if len(data) < n * size:
        raise HeaderError("short variable data")
    return struct.unpack(">%d%s" % (n, code), data[:n * size])
