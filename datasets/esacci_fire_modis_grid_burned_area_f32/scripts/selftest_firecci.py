#!/usr/bin/env python3
"""Self-test of the netCDF-3 header parser (nc3.py), the header checks and
the independent raw descriptor scan in firecci.py, plus the big-endian ->
little-endian float32 conversion, on synthetic inputs built here from the
netCDF classic format specification.  Runs before build and verify."""

import array
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import firecci  # noqa: E402
import nc3  # noqa: E402


def name(s):
    b = s.encode()
    return struct.pack(">I", len(b)) + b + b"\x00" * ((-len(b)) % 4)


def att_char(k, v):
    b = v.encode()
    return name(k) + struct.pack(">II", 2, len(b)) + b + b"\x00" * ((-len(b)) % 4)


def att_float(k, vals):
    return name(k) + struct.pack(">II", 5, len(vals)) + struct.pack(">%df" % len(vals), *vals)


def att_list(atts):
    if not atts:
        return struct.pack(">II", 0, 0)
    return struct.pack(">II", 0x0C, len(atts)) + b"".join(atts)


def make_file(yyyymm, ba_extra_atts=(), version=1):
    """Synthetic Fire_cci-like file layout: lat, lon (fixed); time, burned_area,
    burned_area_in_vegetation_class (record vars, numrecs=1)."""
    dims = [("vegetation_class", 18), ("lat", 720), ("lon", 1440), ("time", 0)]
    gatts = [att_char("title", "synthetic"), att_char("id", firecci.file_name(yyyymm)),
             att_char("product_version", "v5.1"), att_char("time_coverage_start", yyyymm + "01T000000Z"),
             att_char("spatial_resolution", "0.25 degrees"), att_char("sensor", "MODIS"),
             att_char("platform", "Terra"), att_char("license", "ESA CCI Data Policy: free and open access")]
    # (name, dimids, atts, type, vsize)
    variables = [
        ("lat", [1], [att_char("units", "degree_north")], 5, 720 * 4),
        ("lon", [2], [att_char("units", "degree_east")], 5, 1440 * 4),
        ("time", [3], [att_char("units", "days since 1970-01-01 00:00:00")], 6, 8),
        ("burned_area", [3, 1, 2], [att_char("units", "m2"), att_char("standard_name", "burned_area"),
                                     att_char("long_name", "total burned_area")] + list(ba_extra_atts), 5, firecci.VSIZE),
        ("burned_area_in_vegetation_class", [3, 0, 1, 2], [att_char("units", "m2")], 5, 18 * firecci.VSIZE),
    ]
    off_size = 4 if version == 1 else 8

    def header(begins):
        out = b"CDF" + bytes([version]) + struct.pack(">I", 1)
        out += struct.pack(">II", 0x0A, len(dims)) + b"".join(name(n) + struct.pack(">I", l) for n, l in dims)
        out += att_list(gatts)
        out += struct.pack(">II", 0x0B, len(variables))
        for (n, dimids, atts, t, vsize), b in zip(variables, begins):
            out += name(n) + struct.pack(">I", len(dimids)) + struct.pack(">%dI" % len(dimids), *dimids)
            out += att_list(atts) + struct.pack(">II", t, vsize)
            out += struct.pack(">I" if version == 1 else ">Q", b)
        return out

    hlen = len(header([0] * len(variables)))
    begins = []
    pos = hlen
    for v in variables:
        begins.append(pos)
        pos += v[4]
    head = bytearray(header(begins))
    assert len(head) == hlen and off_size
    lat = struct.pack(">720f", *[89.875 - 0.25 * i for i in range(720)])
    lon = struct.pack(">1440f", *[-179.875 + 0.25 * j for j in range(1440)])
    head += lat + lon
    return bytes(head), begins, pos


def expect_fail(fn, *args):
    try:
        fn(*args)
    except SystemExit:
        return
    raise AssertionError("expected failure from %s" % fn.__name__)


def main():
    firecci.QUIET = True
    ym = "201008"
    head, begins, total = make_file(ym)
    h = nc3.parse_header(head)
    assert h["version"] == 1 and h["numrecs"] == 1
    assert h["dims"][1] == ("lat", 720) and h["dims"][3] == ("time", 0)
    assert [v["name"] for v in h["vars"]] == ["lat", "lon", "time", "burned_area", "burned_area_in_vegetation_class"]
    ba = nc3.find_var(h, "burned_area")
    assert ba["begin"] == begins[3] and ba["vsize"] == firecci.VSIZE and ba["shape"] == [0, 720, 1440]
    assert h["gatts"]["id"] == ("char", firecci.file_name(ym))
    hh, v = firecci.check_header(head, ym, total)
    firecci.check_axes(head, hh, ym)
    assert v["begin"] == begins[3]
    # independent raw scan agrees with the parser
    names, t, vsize, b = firecci.raw_scan_burned_area(head, ym)
    assert names == ["units", "standard_name", "long_name"] and (t, vsize, b) == (5, firecci.VSIZE, begins[3])
    # CDF-2 (64-bit offsets) also parses
    h2 = nc3.parse_header(make_file(ym, version=2)[0])
    assert nc3.find_var(h2, "burned_area")["vsize"] == firecci.VSIZE
    # declared fill must be rejected by both paths
    head_fill, _, total_fill = make_file(ym, [att_float("_FillValue", [-1.0])])
    expect_fail(firecci.check_header, head_fill, ym, total_fill)
    assert "_FillValue" in firecci.raw_scan_burned_area(head_fill, ym)[0]
    # wrong month id, wrong size, truncated header, corrupted axis
    expect_fail(firecci.check_header, head, "201009", total)
    expect_fail(firecci.check_header, head, ym, total + 4)
    try:
        nc3.parse_header(head[:200])
        raise AssertionError("truncated header parsed")
    except nc3.NC3Error:
        pass
    bad_axis = bytearray(head)
    struct.pack_into(">f", bad_axis, begins[0] + 4 * 7, 1.0)
    expect_fail(firecci.check_axes, bytes(bad_axis), hh, ym)
    # big-endian -> little-endian conversion: two independent paths agree
    vals = [0.0, 53664.0, 107329.0, 6.87015104e8, 1e-40, 3.0e8] * 1000
    be = struct.pack(">%df" % len(vals), *vals)
    arr = firecci.decode_be(be)
    le1 = (arr if sys.byteorder == "little" else array.array("f", arr)).tobytes()
    le2 = struct.pack("<%df" % len(vals), *struct.unpack(">%df" % len(vals), be))
    assert le1 == le2 and le1 == struct.pack("<%df" % len(vals), *[struct.unpack("<f", struct.pack("<f", x))[0] for x in vals])
    # value policy
    good = array.array("f", [0.0] * 5000 + [53664.0 * (i + 1) for i in range(2000)])
    nz, vmin, vmax = firecci.value_stats(good, "synthetic")
    assert nz == 2000 and vmin == 53664.0
    for badv in (float("nan"), -1.0, float("inf"), 9e8):
        expect_fail(firecci.value_stats, array.array("f", list(good) + [badv]), "synthetic")
    expect_fail(firecci.value_stats, array.array("f", [0.0] * 5000 + [5.0] * 2000), "synthetic")
    print("selftest_firecci: ok")


if __name__ == "__main__":
    main()
