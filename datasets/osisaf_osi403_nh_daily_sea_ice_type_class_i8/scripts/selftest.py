#!/usr/bin/env python3
"""Synthetic self-test of the OSI-403 DAS / DAP2 parsers and the grid policy.

Builds DAS texts modelled on real v3.1 and v5.0 responses and DAP2 binary
responses (DDS + 'Data:' + XDR counts + Byte array), checks that both the build
and the verify parse paths recover the exact payload, and that malformed or
degenerate inputs are rejected.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import osi403 as m  # noqa: E402

REL = "2012/03/ice_type_nh_polstere-100_multi_201203011200.nc"
DATE = "20120301"

DAS_TEMPLATE = '''Attributes {
    Polar_Stereographic_Grid {
        String grid_mapping_name "polar_stereographic";
        Float32 straight_vertical_longitude_from_pole %(lon0)s;
        Float32 latitude_of_projection_origin 90.0;
        Float32 standard_parallel 70.0;
        Float64 false_easting 0.0;
        Float32 semi_major_axis 6378273.0;
        String proj4_string "+proj=stere +a=6378273.0 +lat_0=90.0";
    }
    ice_type {
        String _Unsigned "false";
        Int16 _FillValue %(fill)s;
        String long_name "sea ice type";
        String standard_name "sea_ice_classification";
        Byte flag_values %(flags)s;
        String flag_meanings "%(meanings)s";
        String flag_descriptions "
  1 -> no ice or very open ice
  2 -> \\"young\\" ice";
    }
    status_flag {
        Int16 _FillValue -1;
        Byte flag_values 0, 2, 10, 14, 100, 101, 102;
    }
    NC_GLOBAL {
        String title "Daily Sea Ice Type Analysis from OSI SAF EUMETSAT";
        String product_id "%(pid)s";
        String area "Northern Hemisphere";
        String start_date "%(start)s";
        String product_version "%(version)s";
        %(license)s
        Float32 northernmost_latitude 90.0;
    }
}
'''
LICENSE_ATTR = 'String license "' + m.LICENSE_PREFIX + ' The use of these products is granted to every user, free of charge.";'


def das(**over) -> str:
    params = {"lon0": "-45.0", "fill": "-1", "flags": "1, 2, 3, 4", "meanings": m.FLAG_MEANINGS,
              "pid": "OSI-403", "start": "2012-03-01 00:00:00", "version": "3.1", "license": ""}
    params.update(over)
    return DAS_TEMPLATE % params


def grid(counts: dict) -> bytes:
    out = bytearray()
    for value, n in counts.items():
        out += bytes([value]) * n
    assert len(out) == m.VALUE_COUNT, len(out)
    # interleave deterministically so runs are not trivially sorted
    return bytes(out[::2] + out[1::2])


GOOD = {0xFF: 460_000, 1: 280_000, 2: 80_000, 3: 25_000, 4: 6_200}


def dods(payload: bytes, rel: str = REL, count: int | None = None, dds: str | None = None) -> bytes:
    n = m.VALUE_COUNT if count is None else count
    head = (dds if dds is not None else m.expected_dds(rel)).encode()
    return head + struct.pack(">II", n, n) + payload


def expect_fail(label: str, fn, *args) -> None:
    try:
        fn(*args)
    except m.SourceError:
        return
    raise AssertionError(f"selftest: {label} was not rejected")


def main(quiet: bool = False) -> None:
    # --- DAS
    assert m.check_das(das(), DATE) == ("OSI-403", "3.1")
    assert m.check_das(das(pid="OSI-403-d", version="5.0", license=LICENSE_ATTR), DATE) == ("OSI-403-d", "5.0")
    assert m.check_das(das(version="5.1"), DATE) == ("OSI-403", "5.1")
    parsed = m.parse_das(das())
    assert parsed["ice_type"]["flag_descriptions"][1][0].endswith('2 -> "young" ice')
    assert parsed["status_flag"]["flag_values"] == ("Byte", ["0", "2", "10", "14", "100", "101", "102"])
    for label, text in [
        ("wrong flag_values", das(flags="0, 1, 2, 3, 4")),
        ("wrong fill", das(fill="255")),
        ("wrong meanings", das(meanings="open_water first_year_ice multi_year_ice")),
        ("wrong version", das(version="2.0")),
        ("version/id mismatch", das(pid="OSI-403-d", version="3.1")),
        ("OSI-403-d without license", das(pid="OSI-403-d", version="5.0")),
        ("unknown pair", das(pid="OSI-403-d", version="4.0")),
        ("wrong date", das(start="2012-03-02 00:00:00")),
        ("wrong projection", das(lon0="0.0")),
        ("truncated DAS", das()[:-40]),
    ]:
        expect_fail(label, m.check_das, text, DATE)

    # --- DAP2 both parse paths
    payload = grid(GOOD)
    raw = dods(payload)
    assert len(raw) == m.DODS_SIZE, len(raw)
    assert m.parse_dods_build(raw, REL) == payload
    assert m.parse_dods_verify(raw, REL) == payload
    loose = m.expected_dds(REL).replace("    ", "  ")
    assert m.parse_dods_build(dods(payload, dds=loose), REL) == payload
    assert m.parse_dods_verify(dods(payload, dds=loose), REL) == payload
    other = "2012/03/ice_type_nh_polstere-100_multi_201203021200.nc"
    for parser in (m.parse_dods_build, m.parse_dods_verify):
        expect_fail("wrong dataset name", parser, raw, other)
        expect_fail("count mismatch", parser, dods(payload, count=851_000), REL)
        expect_fail("truncated body", parser, raw[:-5], REL)
        expect_fail("extra body", parser, raw + b"\0\0\0\0", REL)
        expect_fail("wrong dims", parser, dods(payload, dds=m.expected_dds(REL).replace("xc = 760", "xc = 761")), REL)
        expect_fail("wrong type", parser, dods(payload, dds=m.expected_dds(REL).replace("Byte ice_type", "Int16 ice_type")), REL)
        expect_fail("wrong variable", parser, dods(payload, dds=m.expected_dds(REL).replace("Byte ice_type", "Byte status_flag")), REL)
        expect_fail("no data marker", parser, raw.replace(b"Data:\n", b"Dat_:\n"), REL)
    # count field only mismatching in the second copy
    bad_second = raw.replace(struct.pack(">II", m.VALUE_COUNT, m.VALUE_COUNT), struct.pack(">II", m.VALUE_COUNT, 1), 1)
    expect_fail("second count", m.parse_dods_build, bad_second, REL)
    expect_fail("second count", m.parse_dods_verify, bad_second, REL)

    # --- grid policy, both profile implementations agree
    good_b = m.grid_profile_build(payload)
    good_v = m.grid_profile_verify(payload)
    assert good_b == good_v, (good_b, good_v)
    assert good_b["min"] == -1 and good_b["max"] == 4 and good_b["fill_count"] == 460_000
    assert good_b["class_counts"] == {"1": 280_000, "2": 80_000, "3": 25_000, "4": 6_200}
    summer = grid({0xFF: 450_000, 1: 340_000, 4: 61_200})  # v4+ summer: only open water + ambiguous
    assert m.grid_profile_build(summer) == m.grid_profile_verify(summer)
    for label, counts in [
        ("value 5", {0xFF: 460_000, 1: 280_000, 2: 80_000, 3: 25_000, 5: 6_200}),
        ("value 0", {0xFF: 460_000, 0: 280_000, 2: 80_000, 3: 25_000, 4: 6_200}),
        ("value -2", {0xFE: 460_000, 1: 280_000, 2: 80_000, 3: 25_000, 4: 6_200}),
        ("no fill", {1: 500_000, 2: 300_000, 3: 51_200}),
        ("fill >= 80%", {0xFF: 700_000, 1: 100_000, 2: 51_200}),
        ("water >= 80%", {0xFF: 100_000, 1: 700_000, 2: 51_200}),
        ("no ice", {0xFF: 460_000, 1: 390_500, 2: 700}),
        ("no water", {0xFF: 460_000, 1: 500, 2: 390_700}),
    ]:
        bad = grid(counts)
        expect_fail(label, m.grid_profile_build, bad)
        expect_fail(label, m.grid_profile_verify, bad)
    expect_fail("short grid", m.grid_profile_build, payload[:-1])
    expect_fail("short grid", m.grid_profile_verify, payload[:-1])
    if not quiet:
        print("selftest ok")


if __name__ == "__main__":
    main()
