"""Minimal pure-stdlib parser for netCDF classic headers (CDF-1 and CDF-2).

Only the header is parsed: dimensions, global attributes and the variable
list with name, dimension ids, attributes, nc_type, vsize and begin offset.
Reference: https://docs.unidata.ucar.edu/netcdf-c/current/file_format_specifications.html
"""

from __future__ import annotations

import struct

NC_DIMENSION = 0x0A
NC_VARIABLE = 0x0B
NC_ATTRIBUTE = 0x0C
NC_TYPES = {
    1: ("NC_BYTE", 1, "b"),
    2: ("NC_CHAR", 1, "c"),
    3: ("NC_SHORT", 2, "h"),
    4: ("NC_INT", 4, "i"),
    5: ("NC_FLOAT", 4, "f"),
    6: ("NC_DOUBLE", 8, "d"),
}


class HeaderError(ValueError):
    pass


class _Reader:
    def __init__(self, buf: bytes, offset_size: int):
        self.buf = buf
        self.pos = 0
        self.offset_size = offset_size

    def take(self, n: int) -> bytes:
        if n < 0 or self.pos + n > len(self.buf):
            raise HeaderError(f"header truncated: need {n} bytes at {self.pos}, have {len(self.buf)}")
        out = self.buf[self.pos:self.pos + n]
        self.pos += n
        return out

    def u32(self) -> int:
        return struct.unpack(">I", self.take(4))[0]

    def offset(self) -> int:
        if self.offset_size == 8:
            return struct.unpack(">Q", self.take(8))[0]
        return struct.unpack(">I", self.take(4))[0]

    def name(self) -> str:
        n = self.u32()
        raw = self.take(n)
        self.take((-n) % 4)
        return raw.decode("utf-8")

    def values(self, nc_type: int, nelems: int):
        if nc_type not in NC_TYPES:
            raise HeaderError(f"bad nc_type {nc_type}")
        _, size, code = NC_TYPES[nc_type]
        nbytes = size * nelems
        raw = self.take(nbytes)
        self.take((-nbytes) % 4)
        if nc_type == 2:
            return raw.decode("utf-8", errors="replace")
        return list(struct.unpack(f">{nelems}{code}", raw))


def _atts(r: _Reader) -> dict:
    tag = r.u32()
    n = r.u32()
    if tag == 0 and n == 0:
        return {}
    if tag != NC_ATTRIBUTE:
        raise HeaderError(f"expected NC_ATTRIBUTE tag, got {tag:#x}")
    out = {}
    for _ in range(n):
        name = r.name()
        nc_type = r.u32()
        nelems = r.u32()
        out[name] = r.values(nc_type, nelems)
    return out


def parse_header(buf: bytes) -> dict:
    """Parse a classic netCDF header. Raises HeaderError if buf is too short."""
    if len(buf) < 4 or buf[:3] != b"CDF":
        raise HeaderError("bad magic: not a netCDF classic file")
    version = buf[3]
    if version == 1:
        offset_size = 4
    elif version == 2:
        offset_size = 8
    else:
        raise HeaderError(f"unsupported classic version byte {version}")
    r = _Reader(buf, offset_size)
    r.take(4)
    numrecs = r.u32()
    tag = r.u32()
    n = r.u32()
    dims = []
    if not (tag == 0 and n == 0):
        if tag != NC_DIMENSION:
            raise HeaderError(f"expected NC_DIMENSION tag, got {tag:#x}")
        for _ in range(n):
            dims.append((r.name(), r.u32()))
    gatts = _atts(r)
    tag = r.u32()
    n = r.u32()
    variables = []
    if not (tag == 0 and n == 0):
        if tag != NC_VARIABLE:
            raise HeaderError(f"expected NC_VARIABLE tag, got {tag:#x}")
        for _ in range(n):
            name = r.name()
            ndims = r.u32()
            dimids = [r.u32() for _ in range(ndims)]
            atts = _atts(r)
            nc_type = r.u32()
            vsize = r.u32()
            begin = r.offset()
            if nc_type not in NC_TYPES:
                raise HeaderError(f"variable {name}: bad nc_type {nc_type}")
            for d in dimids:
                if d >= len(dims):
                    raise HeaderError(f"variable {name}: bad dimid {d}")
            variables.append({
                "name": name,
                "dimids": dimids,
                "dims": [dims[d][0] for d in dimids],
                "shape": [dims[d][1] for d in dimids],
                "atts": atts,
                "nc_type": nc_type,
                "vsize": vsize,
                "begin": begin,
            })
    return {
        "version": version,
        "numrecs": numrecs,
        "dims": dims,
        "gatts": gatts,
        "vars": variables,
        "header_end": r.pos,
    }


# ---------------------------------------------------------------- self-test
def _pad(b: bytes) -> bytes:
    return b + b"\0" * ((-len(b)) % 4)


def _name(s: str) -> bytes:
    raw = s.encode()
    return struct.pack(">I", len(raw)) + _pad(raw)


def build_synthetic(version: int, n_s: int, data: list[float]) -> bytes:
    """Build a small classic file with dims n_s, n_a and vars col(int), S(double)."""
    osz = 4 if version == 1 else 8
    ofmt = ">I" if version == 1 else ">Q"

    def att_text(name, text):
        return _name(name) + struct.pack(">II", 2, len(text)) + _pad(text.encode())

    head = b"CDF" + bytes([version]) + struct.pack(">I", 0)
    head += struct.pack(">II", NC_DIMENSION, 2) + _name("n_a") + struct.pack(">I", 7)
    head += _name("n_s") + struct.pack(">I", n_s)
    head += struct.pack(">II", NC_ATTRIBUTE, 2) + att_text("title", "ESMF Offline Regridding Weight Generator")
    head += att_text("normalization", "destarea")
    var_col = _name("col") + struct.pack(">II", 1, 1) + struct.pack(">II", 0, 0) + struct.pack(">II", 4, _pad(b"\0" * 4 * n_s).__len__())
    var_s = _name("S") + struct.pack(">II", 1, 1) + struct.pack(">II", NC_ATTRIBUTE, 1)
    var_s += _name("missing") + struct.pack(">II", 6, 1) + struct.pack(">d", -1.0)
    var_s += struct.pack(">II", 6, 8 * n_s)
    # compute header length: header + var tags + offsets
    var_list_len = 8 + len(var_col) + osz + len(var_s) + osz
    hdr_len = len(head) + var_list_len
    col_begin = hdr_len
    col_size = len(_pad(b"\0" * 4 * n_s))
    s_begin = col_begin + col_size
    out = head + struct.pack(">II", NC_VARIABLE, 2)
    out += var_col + struct.pack(ofmt, col_begin) + var_s + struct.pack(ofmt, s_begin)
    assert len(out) == hdr_len
    out += _pad(struct.pack(f">{n_s}i", *range(1, n_s + 1)))
    out += struct.pack(f">{n_s}d", *data)
    return out


def self_test() -> None:
    import array

    data = [0.1083071922113710, 0.25, 1.0, 3.0e-5, 0.5]
    for version in (1, 2):
        blob = build_synthetic(version, len(data), data)
        h = parse_header(blob)
        assert h["version"] == version
        assert h["dims"] == [("n_a", 7), ("n_s", 5)], h["dims"]
        assert h["gatts"]["normalization"] == "destarea"
        names = [v["name"] for v in h["vars"]]
        assert names == ["col", "S"], names
        s = h["vars"][1]
        assert s["nc_type"] == 6 and s["dims"] == ["n_s"] and s["vsize"] == 40
        assert s["atts"]["missing"] == [-1.0]
        raw = blob[s["begin"]:s["begin"] + s["vsize"]]
        a = array.array("d", raw)
        a.byteswap()
        assert list(a) == data, list(a)
        col = h["vars"][0]
        assert list(struct.unpack(">5i", blob[col["begin"]:col["begin"] + 20])) == [1, 2, 3, 4, 5]
        try:
            parse_header(blob[:h["header_end"] - 3])
        except HeaderError:
            pass
        else:
            raise AssertionError("truncation not detected")
    try:
        parse_header(b"HDF\x89....")
    except HeaderError:
        pass
    else:
        raise AssertionError("bad magic not detected")
    print("ncclassic self-test ok")


if __name__ == "__main__":
    self_test()
