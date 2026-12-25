#!/usr/bin/env python3
"""Minimal pure-stdlib netCDF classic (CDF-1 / CDF-2) header parser.

parse_header(buf) -> dict with keys: version, numrecs, dims [(name, len)],
gatts {name: value}, vars {name: {dims: [names], shape: [lens], atts: {...},
nc_type, vsize, begin}}, header_len.

Raises ValueError when the header does not fit in buf or is malformed.
Run as a script for a self-test on a synthetic CDF-1 file.
"""
import struct

NC_DIMENSION = 0x0A
NC_VARIABLE = 0x0B
NC_ATTRIBUTE = 0x0C
TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 4, 6: 8}
TYPE_FMT = {1: "b", 3: "h", 4: "i", 5: "f", 6: "d"}


class _Reader:
    def __init__(self, buf):
        self.buf = buf
        self.pos = 0

    def take(self, n):
        if n < 0 or self.pos + n > len(self.buf):
            raise ValueError("netCDF header truncated at %d (+%d) of %d" % (self.pos, n, len(self.buf)))
        out = self.buf[self.pos:self.pos + n]
        self.pos += n
        return out

    def u32(self):
        return struct.unpack(">I", self.take(4))[0]

    def u64(self):
        return struct.unpack(">Q", self.take(8))[0]

    def name(self):
        n = self.u32()
        if n > 4096:
            raise ValueError("implausible name length %d" % n)
        raw = self.take(n)
        self.take((4 - n % 4) % 4)
        return raw.decode("utf-8")

    def values(self, nc_type, n):
        if nc_type not in TYPE_SIZE:
            raise ValueError("bad nc_type %d" % nc_type)
        size = TYPE_SIZE[nc_type] * n
        if size > 1 << 24:
            raise ValueError("implausible attribute size %d" % size)
        raw = self.take(size)
        self.take((4 - size % 4) % 4)
        if nc_type == 2:
            return raw.rstrip(b"\x00").decode("utf-8", "replace")
        vals = list(struct.unpack(">%d%s" % (n, TYPE_FMT[nc_type]), raw))
        return vals[0] if n == 1 else vals

    def att_list(self):
        tag = self.u32()
        n = self.u32()
        if tag == 0 and n == 0:
            return {}
        if tag != NC_ATTRIBUTE:
            raise ValueError("expected NC_ATTRIBUTE tag, got %#x" % tag)
        atts = {}
        for _ in range(n):
            nm = self.name()
            t = self.u32()
            cnt = self.u32()
            atts[nm] = self.values(t, cnt)
        return atts


def parse_header(buf):
    r = _Reader(bytes(buf))
    magic = r.take(4)
    if magic[:3] != b"CDF" or magic[3] not in (1, 2):
        raise ValueError("not a netCDF classic file (magic %r)" % magic)
    version = magic[3]
    numrecs = r.u32()
    tag = r.u32()
    n = r.u32()
    dims = []
    if not (tag == 0 and n == 0):
        if tag != NC_DIMENSION:
            raise ValueError("expected NC_DIMENSION tag, got %#x" % tag)
        for _ in range(n):
            dims.append((r.name(), r.u32()))
    gatts = r.att_list()
    tag = r.u32()
    n = r.u32()
    variables = {}
    if not (tag == 0 and n == 0):
        if tag != NC_VARIABLE:
            raise ValueError("expected NC_VARIABLE tag, got %#x" % tag)
        for _ in range(n):
            nm = r.name()
            nd = r.u32()
            dimids = [r.u32() for _ in range(nd)]
            for d in dimids:
                if d >= len(dims):
                    raise ValueError("bad dimid %d" % d)
            atts = r.att_list()
            t = r.u32()
            vsize = r.u32()
            begin = r.u32() if version == 1 else r.u64()
            variables[nm] = {
                "dims": [dims[d][0] for d in dimids],
                "shape": [dims[d][1] for d in dimids],
                "atts": atts,
                "nc_type": t,
                "vsize": vsize,
                "begin": begin,
            }
    return {"version": version, "numrecs": numrecs, "dims": dims, "gatts": gatts,
            "vars": variables, "header_len": r.pos}


# ---------------------------------------------------------------- self-test
def _pad(b):
    return b + b"\x00" * ((4 - len(b) % 4) % 4)


def _name(s):
    raw = s.encode()
    return struct.pack(">I", len(raw)) + _pad(raw)


def _att(name, t, vals):
    if t == 2:
        raw = vals.encode()
        return _name(name) + struct.pack(">II", 2, len(raw)) + _pad(raw)
    vals = vals if isinstance(vals, list) else [vals]
    raw = struct.pack(">%d%s" % (len(vals), TYPE_FMT[t]), *vals)
    return _name(name) + struct.pack(">II", t, len(vals)) + _pad(raw)


def build_synthetic(n=7, values=None):
    """Synthetic CDF-1 file: dim time=n, vars 'time' (double) and 'o3' (double)."""
    values = values if values is not None else [1.5 * i for i in range(n)]
    dims = struct.pack(">II", NC_DIMENSION, 1) + _name("time") + struct.pack(">I", n)
    gatts = struct.pack(">II", NC_ATTRIBUTE, 1) + _att("title", 2, "synthetic test")

    def var(name, atts, begin):
        a = struct.pack(">II", NC_ATTRIBUTE, len(atts)) + b"".join(atts) if atts else struct.pack(">II", 0, 0)
        return _name(name) + struct.pack(">II", 1, 0) + a + struct.pack(">III", 6, 8 * n, begin)

    def assemble(b1, b2):
        vl = struct.pack(">II", NC_VARIABLE, 2) + var("time", [], b1) + var(
            "o3", [_att("units", 2, "ppb"), _att("_FillValue", 6, -99999.0),
                   _att("long_name", 2, "mole_fraction_of_ozone_in_dry_air")], b2)
        return b"CDF\x01" + struct.pack(">I", 0) + dims + gatts + vl

    hdr_len = len(assemble(0, 0))
    hdr = assemble(hdr_len, hdr_len + 8 * n)
    body = struct.pack(">%dd" % n, *[float(i) for i in range(n)]) + struct.pack(">%dd" % n, *values)
    return hdr + body


def self_test():
    vals = [3.25, -99999.0, 40.125, float("nan"), 0.0, 1e-3, 2.0]
    f = build_synthetic(7, vals)
    h = parse_header(f)
    assert h["version"] == 1 and h["dims"] == [("time", 7)], h
    o3 = h["vars"]["o3"]
    assert o3["nc_type"] == 6 and o3["vsize"] == 56 and o3["shape"] == [7]
    assert o3["atts"]["units"] == "ppb" and o3["atts"]["_FillValue"] == -99999.0
    assert o3["atts"]["long_name"] == "mole_fraction_of_ozone_in_dry_air"
    assert h["gatts"]["title"] == "synthetic test"
    got = struct.unpack(">7d", f[o3["begin"]:o3["begin"] + 56])
    for a, b in zip(got, vals):
        assert (a == b) or (a != a and b != b), (got, vals)
    try:
        parse_header(f[:h["header_len"] - 3])
    except ValueError:
        pass
    else:
        raise AssertionError("truncated header not detected")
    return True


if __name__ == "__main__":
    self_test()
    print("ncclassic self-test ok")
