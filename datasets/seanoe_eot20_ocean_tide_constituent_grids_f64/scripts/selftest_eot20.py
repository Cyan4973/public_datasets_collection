#!/usr/bin/env python3
"""Synthetic self-test for eot20_nc.py (and the h5lite paths it relies on).

Builds small NetCDF4-like HDF5 files from scratch that mirror the EOT20
structure (superblock v0, version-2 root object header with compact links and
compact global attributes, float64 variables lat/lon/amplitude/phase/imag/real
with units/_FillValue/long_name attributes, an OCHK continuation chunk on one
variable), in contiguous, chunked+deflate and chunked+shuffle+deflate layouts,
and checks that the decoder returns the exact arrays and rejects corrupted or
off-schema variants.
"""
from __future__ import annotations

import math
import struct
import sys
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import eot20_nc  # noqa: E402
import h5lite  # noqa: E402
from h5lite import UNDEF, lookup3  # noqa: E402

F64 = bytes.fromhex("11203f000800000000004000340b0034ff030000")
F64_BE = bytes.fromhex("11213f000800000000004000340b0034ff030000")
NLAT, NLON = 17, 23  # lat -90 .. -88, lon 0 .. 2.75


def checksummed(body: bytes) -> bytes:
    return body + struct.pack("<I", lookup3(body))


def dataspace(dims: tuple[int, ...]) -> bytes:
    if not dims:
        return bytes([2, 0, 0, 0])
    return bytes([2, len(dims), 0, 1]) + struct.pack(f"<{len(dims)}Q", *dims)


def message(mtype: int, payload: bytes, flags: int = 0) -> bytes:
    return struct.pack("<BHB", mtype, len(payload), flags) + b"\x00\x00" + payload


def ohdr(messages: list[tuple[int, bytes]]) -> bytes:
    body = b"".join(message(t, p) for t, p in messages)
    return checksummed(b"OHDR" + bytes([2, 0x06]) + struct.pack("<I", len(body)) + body)


def attribute(name: str, datatype: bytes, dims: tuple[int, ...], data: bytes) -> bytes:
    raw_name = name.encode() + b"\x00"
    space = dataspace(dims)
    return (bytes([3, 0]) + struct.pack("<HHH", len(raw_name), len(datatype), len(space)) + b"\x00"
            + raw_name + datatype + space + data)


def string_attr(name: str, value: str) -> bytes:
    raw = value.encode()
    return attribute(name, bytes([0x13, 0, 0, 0]) + struct.pack("<I", len(raw)), (), raw)


def f64_attr(name: str, value: float) -> bytes:
    return attribute(name, F64, (1,), struct.pack("<d", value))


def i32_attr(name: str, values: list[int]) -> bytes:
    i32 = bytes([0x10, 0x08, 0, 0]) + struct.pack("<I", 4) + struct.pack("<HH", 0, 32)
    return attribute(name, i32, (len(values),), struct.pack(f"<{len(values)}i", *values))


def link_message(name: str, order: int, target: int) -> bytes:
    raw = name.encode()
    return bytes([1, 0x04]) + struct.pack("<Q", order) + bytes([len(raw)]) + raw + struct.pack("<Q", target)


class Writer:
    def __init__(self) -> None:
        self.buf = bytearray()

    def alloc(self, size: int) -> int:
        while len(self.buf) % 8:
            self.buf.append(0)
        addr = len(self.buf)
        self.buf.extend(b"\x00" * size)
        return addr

    def add(self, data: bytes) -> int:
        addr = self.alloc(len(data))
        self.buf[addr:addr + len(data)] = data
        return addr


def grid(kind: str) -> list[float]:
    out = []
    for i in range(NLAT):
        for j in range(NLON):
            land = (i * 3 + j) % 11 == 0
            re = 0.0 if land else 10.0 * math.cos(0.3 * i + 0.17 * j) + 0.01 * j
            im = 0.0 if land else 7.0 * math.sin(0.11 * i - 0.21 * j) - 0.02 * i
            if kind == "real":
                out.append(re)
            elif kind == "imag":
                out.append(im)
            elif kind == "amplitude":
                out.append(math.hypot(re, im))
            else:
                out.append(0.0 if land else math.degrees(math.atan2(-im, re)) % 360.0)
    return out


def build(constituent: str = "M2", layout: str = "contiguous", units: str = "cm", fill: float = 0.0,
          long_constituent: str | None = None, datatype: bytes = F64, lat_step: float = 0.125,
          drop: str | None = None, title: str = "DGFI-TUM global empirical ocean tide model EOT20, ocean tide component",
          chunk: tuple[int, int] = (8, 10)) -> tuple[bytes, dict[str, bytes]]:
    w = Writer()
    sb = w.alloc(96)
    arrays: dict[str, bytes] = {}

    def contiguous(data: bytes) -> bytes:
        addr = w.add(data)
        return bytes([3, 1]) + struct.pack("<QQ", addr, len(data))

    def chunked(values: list[float], shuffle: bool) -> tuple[bytes, bytes]:
        cr, cc = chunk
        keys_children = []
        for r0 in range(0, NLAT, cr):
            for c0 in range(0, NLON, cc):
                block = []
                for r in range(cr):
                    for c in range(cc):
                        rr, ccc = r0 + r, c0 + c
                        block.append(values[rr * NLON + ccc] if rr < NLAT and ccc < NLON else 0.0)
                raw = struct.pack(f"<{len(block)}d", *block)
                if shuffle:
                    n = len(block)
                    raw = bytes(raw[i * 8 + lane] for lane in range(8) for i in range(n))
                stored = zlib.compress(raw, 6)
                addr = w.add(stored)
                keys_children.append((struct.pack("<II3Q", len(stored), 0, r0, c0, 0), addr))
        final_key = struct.pack("<II3Q", 0, 0, NLAT, NLON, 0)
        body = b"TREE" + bytes([1, 0]) + struct.pack("<HQQ", len(keys_children), UNDEF, UNDEF)
        for key, addr in keys_children:
            body += key + struct.pack("<Q", addr)
        body += final_key
        tree = w.add(body)
        layout_msg = bytes([3, 2, 3]) + struct.pack("<Q", tree) + struct.pack("<3I", cr, cc, 8)
        entries = ([(2, (8,))] if shuffle else []) + [(1, (6,))]
        pipe = bytes([2, len(entries)])
        for fid, vals in entries:
            pipe += struct.pack("<HHH", fid, 1, len(vals)) + struct.pack(f"<{len(vals)}I", *vals)
        return layout_msg, pipe

    targets: dict[str, int] = {}
    for axis, n, start, step in (("lat", NLAT, -90.0, lat_step), ("lon", NLON, 0.0, 0.125)):
        data = struct.pack(f"<{n}d", *[start + step * i for i in range(n)])
        arrays[axis] = data
        msgs = [(0x01, dataspace((n,))), (0x03, F64), (0x08, contiguous(data)),
                (0x0C, string_attr("CLASS", "DIMENSION_SCALE")), (0x0C, string_attr("NAME", axis))]
        if axis == "lat":
            extra = (b"OCHK" + message(0x0C, string_attr("units", "degrees_north"))
                     + message(0x0C, f64_attr("_FillValue", float("nan"))))
            ochk = w.add(checksummed(extra))
            msgs.append((0x10, struct.pack("<QQ", ochk, len(extra) + 4)))
        targets[axis] = w.add(ohdr(msgs))
    names = {"amplitude": "amplitude", "phase": "phase", "imag": "imaginary", "real": "real"}
    for var in ("amplitude", "phase", "imag", "real"):
        values = grid(var)
        data = struct.pack(f"<{len(values)}d", *values)
        arrays[var] = data
        if var == "amplitude" and layout != "contiguous":
            layout_msg, pipe = chunked(values, shuffle=(layout == "shuffle"))
            msgs = [(0x01, dataspace((NLAT, NLON))), (0x03, datatype), (0x0B, pipe), (0x08, layout_msg)]
        else:
            msgs = [(0x01, dataspace((NLAT, NLON))), (0x03, datatype if var == "amplitude" else F64),
                    (0x08, contiguous(data))]
        lc = long_constituent or constituent
        msgs += [
            (0x0C, i32_attr("_Netcdf4Coordinates", [0, 1])),
            (0x0C, f64_attr("_FillValue", fill if var == "amplitude" else 0.0)),
            (0x0C, string_attr("units", units if var == "amplitude" else ("degree" if var == "phase" else "cm"))),
            (0x0C, string_attr("long_name", f"Ocean tide {names[var]} component at {lc} frequency ")),
        ]
        targets[var] = w.add(ohdr(msgs))
    root_msgs = [(0x02, bytes([0, 0x00]) + struct.pack("<QQ", UNDEF, UNDEF))]
    for order, name in enumerate(eot20_nc.VARIABLES):
        if name != drop:
            root_msgs.append((0x06, link_message(name, order, targets[name])))
    root_msgs += [(0x0C, string_attr("title", title)), (0x0C, string_attr("product_version", "1.0.0"))]
    root = w.add(ohdr(root_msgs))
    eof = len(w.buf)
    w.buf[sb:sb + 96] = (b"\x89HDF\r\n\x1a\n" + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
                         + struct.pack("<4Q", 0, UNDEF, eof, UNDEF) + struct.pack("<QQII", 0, root, 0, 0) + b"\x00" * 16)
    return bytes(w.buf), arrays


def expect_failure(label: str, func) -> None:
    try:
        func()
    except (h5lite.H5Error, struct.error, KeyError, IndexError, ValueError, zlib.error):
        return
    raise SystemExit(f"selftest: {label} was not rejected")


def decode(raw: bytes, constituent: str = "M2", variables=("amplitude",)) -> dict:
    return eot20_nc.decode_file(raw, constituent, variables, nlat=NLAT, nlon=NLON)


def main() -> None:
    for layout in ("contiguous", "deflate", "shuffle"):
        raw, arrays = build(layout=layout)
        out = decode(raw, variables=("amplitude", "real", "imag"))
        for var in ("amplitude", "real", "imag"):
            if out[var] != arrays[var]:
                raise SystemExit(f"selftest: {var} differs ({layout})")
        if struct.pack(f"<{NLAT}d", *out["lat"]) != arrays["lat"] or struct.pack(f"<{NLON}d", *out["lon"]) != arrays["lon"]:
            raise SystemExit(f"selftest: axes differ ({layout})")
    lo, hi = eot20_nc.lat_window_rows(out["lat"], 89.0)
    if (lo, hi) != (8, 17):
        raise SystemExit(f"selftest: latitude window {lo},{hi} != 8,17")
    good, _ = build()
    expect_failure("wrong constituent", lambda: decode(good, "S2"))
    expect_failure("units m", lambda: decode(build(units="m")[0]))
    expect_failure("fill 1.0", lambda: decode(build(fill=1.0)[0]))
    expect_failure("long_name other constituent", lambda: decode(build(long_constituent="K1")[0]))
    expect_failure("big-endian amplitude", lambda: decode(build(datatype=F64_BE)[0]))
    expect_failure("lat step 0.25", lambda: decode(build(lat_step=0.25)[0]))
    expect_failure("missing imag", lambda: decode(build(drop="imag")[0]))
    expect_failure("load tide title", lambda: decode(build(title="DGFI-TUM EOT20, load tide component")[0]))
    expect_failure("wrong shape", lambda: eot20_nc.decode_file(good, "M2", ("amplitude",), nlat=NLAT, nlon=NLON + 1))
    for marker in (b"OHDR", b"OCHK"):
        corrupt = bytearray(good)
        corrupt[corrupt.find(marker) + 9] ^= 0x55
        expect_failure(f"corrupted {marker.decode()}", lambda c=bytes(corrupt): decode(c))
    corrupt = bytearray(good)
    corrupt.extend(b"\x00" * 8)
    expect_failure("eof mismatch", lambda: decode(bytes(corrupt)))
    chunked, _ = build(layout="deflate")
    corrupt = bytearray(chunked)
    pos = corrupt.find(b"TREE")
    corrupt[pos + 24 + 8] ^= 0x08  # first chunk's row offset
    expect_failure("corrupted chunk key", lambda: decode(bytes(corrupt)))
    print("selftest=ok synthetic EOT20 NetCDF4 decode and rejection checks passed")


if __name__ == "__main__":
    main()
