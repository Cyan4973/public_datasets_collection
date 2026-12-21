#!/usr/bin/env python3
"""Synthetic self-test for the OSI SAF ice_conc decode path.

Builds small NetCDF4-like HDF5 files from scratch (superblock v0, version-2
object headers, compact links and attributes, a signed int32 (1,432,432)
dataset stored as one chunk through shuffle(4)+deflate with a version-1 chunk
B-tree, plus a decoy int32 dataset), then checks that both inverse-shuffle
implementations return the exact grid and that out-of-scope or invalid
variants are rejected.  The HDF5 shuffle filter is re-implemented here
independently (forward direction) so the test does not reuse decoder code.
"""
from __future__ import annotations

import struct
import sys
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5lite  # noqa: E402
from h5lite import UNDEF, lookup3  # noqa: E402

I32 = bytes.fromhex("100800000400000000002000")
I16 = bytes.fromhex("100800000200000000001000")
F32 = bytes.fromhex("11201f000400000000002000170800177f000000")


def fixed_string_type(size: int) -> bytes:
    return bytes([0x13, 0, 0, 0]) + struct.pack("<I", size)


def dataspace(dims: tuple[int, ...]) -> bytes:
    if not dims:
        return bytes([2, 0, 0, 0])
    return bytes([2, len(dims), 0, 1]) + struct.pack(f"<{len(dims)}Q", *dims)


class Writer:
    def __init__(self) -> None:
        self.buf = bytearray()

    def alloc(self, size: int) -> int:
        while len(self.buf) % 8:
            self.buf.append(0)
        addr = len(self.buf)
        self.buf.extend(b"\x00" * size)
        return addr

    def put(self, addr: int, data: bytes) -> None:
        self.buf[addr:addr + len(data)] = data

    def add(self, data: bytes) -> int:
        addr = self.alloc(len(data))
        self.put(addr, data)
        return addr


def ohdr(messages: list[tuple[int, bytes]]) -> bytes:
    body = b"".join(struct.pack("<BHB", t, len(p), 0) + p for t, p in messages)
    raw = b"OHDR" + bytes([2, 0x02]) + struct.pack("<I", len(body)) + body
    return raw + struct.pack("<I", lookup3(raw))


def attribute(name: str, datatype: bytes, dims: tuple[int, ...], data: bytes) -> bytes:
    raw_name = name.encode() + b"\x00"
    space = dataspace(dims)
    return (bytes([3, 0]) + struct.pack("<HHH", len(raw_name), len(datatype), len(space)) + b"\x00"
            + raw_name + datatype + space + data)


def s_attr(name: str, value: str) -> bytes:
    raw = value.encode()
    return attribute(name, fixed_string_type(len(raw)), (), raw)


def i32_attr(name: str, value: int) -> bytes:
    return attribute(name, I32, (1,), struct.pack("<i", value))


def link(name: str, target: int) -> bytes:
    raw = name.encode()
    return bytes([1, 0]) + bytes([len(raw)]) + raw + struct.pack("<Q", target)


def shuffle(data: bytes, element_size: int) -> bytes:
    """Forward HDF5 shuffle, written element by element."""
    n = len(data) // element_size
    out = bytearray(len(data))
    for i in range(n):
        for k in range(element_size):
            out[k * n + i] = data[i * element_size + k]
    return bytes(out)


def synthetic_values(seed: int = 0) -> list[int]:
    out = []
    for y in range(432):
        for x in range(432):
            r2 = (x - 216) ** 2 + (y - 216) ** 2
            if x < 60 or y > 400 or (x + 2 * y) % 101 == 0:
                out.append(-32767)
            elif r2 < 80 ** 2:
                out.append(10000)
            elif r2 < 150 ** 2:
                out.append(max(0, min(10000, 10000 - (r2 - 6400) // 2 + (x * 37 + y * 11 + seed) % 97)))
            else:
                out.append(0)
    return out


def build(values: list[int], *, date: str = "2005-03-01", datatype: bytes = I32, shuffle_size: int = 4,
          filters: list | None = None, stored_cut: int = 0, license_text: str = "http://creativecommons.org/licenses/by/4.0/",
          target: str = "ice_conc", fill_attr: int = -32767) -> bytes:
    elem = 4 if datatype == I32 else 2
    code = "i" if elem == 4 else "h"
    plain = struct.pack(f"<{len(values)}{code}", *values)
    if filters is None:
        filters = [(2, (shuffle_size,)), (1, (4,))]
    w = Writer()
    sb = w.alloc(96)

    def dataset(payload: bytes, attrs: list[bytes]) -> int:
        stored = payload
        for fid, params in filters:
            if fid == 2:
                stored = shuffle(stored, params[0])
            elif fid == 1:
                stored = zlib.compress(stored, params[0])
        if stored_cut:
            stored = stored[:-stored_cut]
        chunk = w.add(stored)
        key0 = struct.pack("<II4Q", len(stored), 0, 0, 0, 0, 0)
        key1 = struct.pack("<II4Q", 0, 0, 1, 432, 432, elem)
        tree = w.add(b"TREE" + bytes([1, 0]) + struct.pack("<HQQ", 1, UNDEF, UNDEF) + key0 + struct.pack("<Q", chunk) + key1)
        layout = bytes([3, 2, 4]) + struct.pack("<Q", tree) + struct.pack("<4I", 1, 432, 432, elem)
        pipeline = bytes([2, len(filters)]) + b"".join(
            struct.pack("<HHH", fid, 1, len(p)) + struct.pack(f"<{len(p)}I", *p) for fid, p in filters)
        msgs = [(0x01, dataspace((1, 432, 432))), (0x03, datatype), (0x0B, pipeline), (0x08, layout)]
        msgs += [(0x0C, a) for a in attrs]
        return w.add(ohdr(msgs))

    var_attrs = [
        s_attr("units", "%"),
        s_attr("standard_name", "sea_ice_area_fraction"),
        i32_attr("_FillValue", fill_attr),
        i32_attr("valid_min", 0),
        i32_attr("valid_max", 10000),
        attribute("scale_factor", F32, (1,), struct.pack("<f", 0.01)),
    ]
    decoy_values = [v if v == -32767 else 10000 - v for v in values]
    decoy = dataset(struct.pack(f"<{len(values)}{code}", *decoy_values), var_attrs)
    main_ds = dataset(plain, var_attrs)
    globals_ = [
        s_attr("product_id", "osi-450-a1"),
        s_attr("product_version", "3.1"),
        s_attr("license", license_text),
        s_attr("doi", "10.15770/EUM_SAF_OSI_0023"),
        s_attr("time_coverage_duration", "P1D"),
        s_attr("spatial_resolution", "25.0 km grid spacing"),
        s_attr("geospatial_bounds_crs", "EPSG:6931"),
        s_attr("time_coverage_start", f"{date}T00:00:00Z"),
    ]
    root_msgs = [(0x06, link("raw_ice_conc_values", decoy)), (0x06, link(target, main_ds))]
    root_msgs += [(0x0C, g) for g in globals_]
    root = w.add(ohdr(root_msgs))
    eof = len(w.buf)
    w.put(sb, b"\x89HDF\r\n\x1a\n" + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
          + struct.pack("<4Q", 0, UNDEF, eof, UNDEF) + struct.pack("<QQII", 0, root, 0, 0) + b"\x00" * 16)
    return bytes(w.buf)


def expect_failure(label: str, func) -> None:
    try:
        func()
    except (h5lite.H5Error, struct.error, KeyError, IndexError, ValueError, zlib.error):
        return
    raise SystemExit(f"selftest: {label} was not rejected")


def main(quiet: bool = False) -> None:
    import osisaf_sic as sic

    assert lookup3(b"") == 0xDEADBEEF
    assert lookup3(b"Four score and seven years ago") == 0x17770551
    # Inverse shuffle round-trip on a tiny buffer with sign bits set.
    small = struct.pack("<5i", -32767, 0, 10000, -1, 2 ** 31 - 1)
    sh = shuffle(small, 4)
    assert sic.unshuffle_slices(sh, 4) == small
    assert sic.values_from_lanes(sh) == [-32767, 0, 10000, -1, 2 ** 31 - 1]
    assert sic.values_from_slices(sh) == [-32767, 0, 10000, -1, 2 ** 31 - 1]

    values = synthetic_values()
    raw = build(values)
    for index in ("name", "creation_order"):
        for lanes in ("slices", "arith"):
            got, _meta = sic.decode_grid(raw, "20050301", index, lanes)
            if got != values:
                raise SystemExit(f"selftest: decoded grid differs ({index}, {lanes})")
    profile = sic.grid_profile(values)
    payload = sic.pack_i16(values)
    if list(struct.unpack(f"<{len(values)}h", payload)) != values or sic.stored_profile(payload) != profile:
        raise SystemExit("selftest: int16 narrowing is not lossless")
    if profile["min"] != -32767 or profile["valid_max"] != 10000:
        raise SystemExit("selftest: profile extremes wrong")
    # Deflate levels other than 4 are accepted.
    if sic.decode_grid(build(values, filters=[(2, (4,)), (1, (6,))]), "20050301")[0] != values:
        raise SystemExit("selftest: deflate level 6 decode differs")

    expect_failure("wrong date", lambda: sic.decode_grid(raw, "20050302"))
    expect_failure("wrong license", lambda: sic.decode_grid(build(values, license_text="proprietary"), "20050301"))
    expect_failure("wrong fill attr", lambda: sic.decode_grid(build(values, fill_attr=-1), "20050301"))
    expect_failure("shuffle element size 2", lambda: sic.decode_grid(build(values, shuffle_size=2), "20050301"))
    expect_failure("deflate only", lambda: sic.decode_grid(build(values, filters=[(1, (4,))]), "20050301"))
    expect_failure("int16 datatype", lambda: sic.decode_grid(build(values, datatype=I16, shuffle_size=2), "20050301"))
    expect_failure("truncated chunk", lambda: sic.decode_grid(build(values, stored_cut=9), "20050301"))
    expect_failure("missing ice_conc link", lambda: sic.decode_grid(build(values, target="ice_conc_x"), "20050301"))
    corrupt = bytearray(raw)
    corrupt[corrupt.rfind(b"TREE") + 5] ^= 0x55
    expect_failure("corrupted chunk B-tree", lambda: sic.decode_grid(bytes(corrupt), "20050301"))
    corrupt = bytearray(raw)
    corrupt[corrupt.rfind(b"OHDR") + 20] ^= 0x01
    expect_failure("corrupted root object header", lambda: sic.decode_grid(bytes(corrupt), "20050301"))

    for label, bad in (
        ("value 10001", [10001 if i == 5000 else v for i, v in enumerate(values)]),
        ("value -1", [-1 if i == 5000 else v for i, v in enumerate(values)]),
        ("value -32768", [-32768 if i == 5000 else v for i, v in enumerate(values)]),
        ("all fill", [-32767] * len(values)),
        ("constant zero", [0] * len(values)),
        ("fill >= 80%", [-32767 if i < 0.8 * len(values) else v for i, v in enumerate(values)]),
        ("no intermediate values", [v if v in (-32767, 0) else 10000 for v in values]),
    ):
        expect_failure(label, lambda b=bad: sic.grid_profile(b))
    # A rejected out-of-range value must also be caught after a full file decode.
    bad_file = build([10001 if i == 7 else v for i, v in enumerate(values)])
    expect_failure("decoded value 10001", lambda: sic.grid_profile(sic.decode_grid(bad_file, "20050301")[0]))
    if not quiet:
        print("selftest=ok synthetic HDF5 int32 shuffle+deflate decode and rejection checks passed")


if __name__ == "__main__":
    main()
