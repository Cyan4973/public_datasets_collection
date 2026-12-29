#!/usr/bin/env python3
"""Minimal pure-stdlib NetCDF-3 (classic CDF-1 / 64-bit-offset CDF-2) header parser.

Only the header is parsed: dimensions, global attributes, and per-variable
dimension ids, attributes, nc_type, vsize and begin offset. That is enough to
locate one fixed-size (non-record) variable's contiguous big-endian payload.
CDF-2 ('CDF\\x02') uses 64-bit begin offsets, which the CAPABL files need.

Spec: https://docs.unidata.ucar.edu/netcdf-c/current/file_format_specifications.html
(Adapted from the parser used by the accepted DataHawk2 recipe.)
"""
from __future__ import annotations

import struct

NC_DIMENSION = 0x0A
NC_VARIABLE = 0x0B
NC_ATTRIBUTE = 0x0C
ABSENT = 0x00

# nc_type -> (name, element size, struct code)
NC_TYPES = {
    1: ("byte", 1, "b"),
    2: ("char", 1, "c"),
    3: ("short", 2, "h"),
    4: ("int", 4, "i"),
    5: ("float", 4, "f"),
    6: ("double", 8, "d"),
}


class HeaderTruncated(ValueError):
    """The supplied prefix ends before the header does."""


class _Reader:
    def __init__(self, buf: bytes, offset_size: int = 4) -> None:
        self.buf = buf
        self.pos = 0
        self.offset_size = offset_size

    def take(self, n: int) -> bytes:
        if self.pos + n > len(self.buf):
            raise HeaderTruncated(f"need {n} bytes at {self.pos}, have {len(self.buf)}")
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
            raise ValueError(f"bad nc_type {nc_type}")
        _, size, code = NC_TYPES[nc_type]
        nbytes = size * nelems
        raw = self.take(nbytes)
        self.take((-nbytes) % 4)
        if nc_type == 2:
            return raw.rstrip(b"\x00").decode("latin-1")
        return list(struct.unpack(f">{nelems}{code}", raw))


def _att_list(r: _Reader) -> dict:
    tag = r.u32()
    n = r.u32()
    if tag == ABSENT:
        if n != 0:
            raise ValueError("ABSENT attribute list with nonzero count")
        return {}
    if tag != NC_ATTRIBUTE:
        raise ValueError(f"expected NC_ATTRIBUTE tag, got {tag:#x}")
    out = {}
    for _ in range(n):
        name = r.name()
        nc_type = r.u32()
        nelems = r.u32()
        out[name] = r.values(nc_type, nelems)
    return out


def parse_header(buf: bytes) -> dict:
    magic = buf[:4]
    if magic == b"CDF\x01":
        offset_size = 4
    elif magic == b"CDF\x02":
        offset_size = 8
    else:
        raise ValueError(f"not a NetCDF-3 classic/64-bit-offset file: magic={magic!r}")
    r = _Reader(buf, offset_size)
    r.take(4)
    numrecs = r.u32()
    tag = r.u32()
    ndims = r.u32()
    dims = []
    if tag == NC_DIMENSION:
        for _ in range(ndims):
            name = r.name()
            length = r.u32()
            dims.append({"name": name, "length": length, "unlimited": length == 0})
    elif not (tag == ABSENT and ndims == 0):
        raise ValueError(f"bad dim_list tag {tag:#x}")
    gatts = _att_list(r)
    tag = r.u32()
    nvars = r.u32()
    variables = {}
    order = []
    if tag == NC_VARIABLE:
        for _ in range(nvars):
            name = r.name()
            nd = r.u32()
            dimids = [r.u32() for _ in range(nd)]
            atts = _att_list(r)
            nc_type = r.u32()
            vsize = r.u32()
            begin = r.offset()
            for d in dimids:
                if d >= len(dims):
                    raise ValueError(f"variable {name} references dimid {d}")
            is_record = bool(dimids) and dims[dimids[0]]["unlimited"]
            variables[name] = {
                "name": name,
                "dimids": dimids,
                "dim_names": [dims[d]["name"] for d in dimids],
                "shape": [dims[d]["length"] for d in dimids],
                "attributes": atts,
                "nc_type": nc_type,
                "type_name": NC_TYPES.get(nc_type, ("?",))[0],
                "vsize": vsize,
                "begin": begin,
                "is_record": is_record,
            }
            order.append(name)
    elif not (tag == ABSENT and nvars == 0):
        raise ValueError(f"bad var_list tag {tag:#x}")
    return {
        "format": "CDF-1" if offset_size == 4 else "CDF-2",
        "numrecs": numrecs,
        "dims": dims,
        "global_attributes": gatts,
        "variables": variables,
        "variable_order": order,
        "header_size": r.pos,
    }


def fixed_variable_span(header: dict, var_name: str) -> tuple[int, int, int]:
    """Return (begin, nbytes, value_count) for a non-record variable."""
    v = header["variables"].get(var_name)
    if v is None:
        raise KeyError(f"variable {var_name} not in header")
    if v["is_record"]:
        raise ValueError(f"variable {var_name} is a record variable (interleaved)")
    count = 1
    for n in v["shape"]:
        count *= n
    nbytes = count * NC_TYPES[v["nc_type"]][1]
    return v["begin"], nbytes, count


# ---------------------------------------------------------------------------
# Synthetic writer used only by the self-test.

def _w_name(s: str) -> bytes:
    raw = s.encode()
    return struct.pack(">I", len(raw)) + raw + b"\x00" * ((-len(raw)) % 4)


def _w_vals(nc_type: int, vals) -> bytes:
    if nc_type == 2:
        raw = vals.encode("latin-1")
        n = len(raw)
    else:
        code = NC_TYPES[nc_type][2]
        n = len(vals)
        raw = struct.pack(f">{n}{code}", *vals)
    return struct.pack(">II", nc_type, n) + raw + b"\x00" * ((-len(raw)) % 4)


def _w_atts(atts: list) -> bytes:
    if not atts:
        return struct.pack(">II", 0, 0)
    out = struct.pack(">II", NC_ATTRIBUTE, len(atts))
    for name, nc_type, vals in atts:
        out += _w_name(name) + _w_vals(nc_type, vals)
    return out


def write_synthetic(dims: list, gatts: list, variables: list, offset_size: int = 4,
                    base_offset: int = 0) -> bytes:
    """variables: list of (name, dimids, atts, nc_type, values_list).

    base_offset is added to every recorded begin (to exercise >4 GiB 64-bit
    offsets in the header without materializing them); payload placement is
    only physically correct when base_offset == 0.
    """
    def build(begins):
        h = (b"CDF\x01" if offset_size == 4 else b"CDF\x02") + struct.pack(">I", 0)
        h += struct.pack(">II", NC_DIMENSION, len(dims)) if dims else struct.pack(">II", 0, 0)
        for name, length in dims:
            h += _w_name(name) + struct.pack(">I", length)
        h += _w_atts(gatts)
        h += struct.pack(">II", NC_VARIABLE, len(variables))
        for (name, dimids, atts, nc_type, vals), begin in zip(variables, begins):
            vsize = len(vals) * NC_TYPES[nc_type][1]
            vsize += (-vsize) % 4
            h += _w_name(name) + struct.pack(">I", len(dimids))
            h += b"".join(struct.pack(">I", d) for d in dimids)
            h += _w_atts(atts) + struct.pack(">II", nc_type, vsize)
            h += struct.pack(">Q" if offset_size == 8 else ">I", begin + base_offset)
        return h

    header = build([0] * len(variables))
    pos = len(header)
    begins = []
    payloads = []
    for name, dimids, atts, nc_type, vals in variables:
        code = NC_TYPES[nc_type][2]
        raw = struct.pack(f">{len(vals)}{code}", *vals)
        raw += b"\x00" * ((-len(raw)) % 4)
        begins.append(pos)
        payloads.append(raw)
        pos += len(raw)
    header = build(begins)
    return header + b"".join(payloads)


def self_test() -> None:
    import random

    rng = random.Random(11)
    for offset_size in (4, 8):
        nt, na = 7, 13
        bg = [rng.randint(0, 74) / 75.0 for _ in range(nt)]
        hbsr = [rng.randint(-5, 900) - bg[t] for t in range(nt) for _ in range(na)]
        hbsr[3] = -2147483647.0 - bg[0]
        dims = [("Time", nt), ("Alt", na)]
        gatts = [("title", 2, "synthetic CAPABL"), ("version", 4, [1])]
        variables = [
            ("base_time", [], [("units", 2, "seconds since 1970-1-1")], 4, [1401753600]),
            ("time_offset", [0], [], 5, [float(i) for i in range(nt)]),
            ("Range", [1], [("units", 2, "m")], 5, [15.0 * i for i in range(na)]),
            ("BS", [0, 1], [], 6, [1.0] * (nt * na)),
            ("HBSR", [0, 1], [("units", 2, "Counts"), ("long_name", 2, "High Relative Backscatter")], 6, hbsr),
            ("x_short", [0], [], 3, list(range(nt))),
            ("HD", [0, 1], [], 6, [0.5] * (nt * na)),
        ]
        blob = write_synthetic(dims, gatts, variables, offset_size)
        h = parse_header(blob)
        assert h["format"] == ("CDF-1" if offset_size == 4 else "CDF-2")
        assert [d["name"] for d in h["dims"]] == ["Time", "Alt"]
        v = h["variables"]["HBSR"]
        assert v["nc_type"] == 6 and v["dim_names"] == ["Time", "Alt"] and v["shape"] == [nt, na]
        assert v["attributes"]["units"] == "Counts"
        begin, nbytes, count = fixed_variable_span(h, "HBSR")
        assert count == nt * na and nbytes == 8 * nt * na == v["vsize"]
        got = list(struct.unpack(f">{count}d", blob[begin:begin + nbytes]))
        assert got == hbsr
        b2, n2, _ = fixed_variable_span(h, "HD")
        assert list(struct.unpack(f">{nt * na}d", blob[b2:b2 + n2])) == [0.5] * (nt * na)
        try:
            parse_header(blob[: h["header_size"] - 3])
        except HeaderTruncated:
            pass
        else:
            raise AssertionError("truncation not detected")
    # 64-bit begin offsets beyond 4 GiB survive in CDF-2 headers
    blob = write_synthetic([("Time", 2)], [], [("v", [0], [], 6, [1.0, 2.0])], 8, base_offset=5 << 32)
    h = parse_header(blob)
    assert h["variables"]["v"]["begin"] > (1 << 32)
    # record variable detection
    blob = write_synthetic([("time", 0)], [], [("v", [0], [], 6, [])])
    h = parse_header(blob)
    try:
        fixed_variable_span(h, "v")
    except ValueError:
        pass
    else:
        raise AssertionError("record variable not detected")
    print("cdf3 self-test ok")


if __name__ == "__main__":
    self_test()
