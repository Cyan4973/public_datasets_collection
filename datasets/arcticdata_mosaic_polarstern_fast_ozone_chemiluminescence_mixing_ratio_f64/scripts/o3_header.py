#!/usr/bin/env python3
"""Shared header checks for the MOSAiC Polarstern 10 Hz merged files (o3 variable).

check_o3_header(buf, file_name) parses the netCDF classic header in buf and
returns (header_info, o3_var) after enforcing the expected layout; raises
ValueError otherwise.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ncclassic  # noqa: E402

N_TIME = 36000
O3_BYTES = 8 * N_TIME
FILL = -99999.0
NAME_RE = re.compile(r"^(\d{4})_(\d{2})_(\d{2})_(\d{2})_MOSAiC_10Hz_winds_gases_ship\.nc$")
MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
MONTHS_TITLE = [m.title() for m in MONTHS]


def expected_coverage_starts(file_name):
    """Accepted time_coverage_start strings. Hour-00 files carry the
    publisher's datestr quirk 'DD-Mon-YYYY.0 UTC' (no time part), which makes
    their header 8 bytes shorter (o3 begin 3749392 instead of 3749400)."""
    m = NAME_RE.match(file_name)
    if not m:
        raise ValueError("unexpected file name %r" % file_name)
    y, mo, d, h = m.groups()
    out = ["%s-%s-%s %s:00:00.0 UTC" % (d, MONTHS_TITLE[int(mo) - 1], y, h)]
    if h == "00":
        out.append("%s-%s-%s.0 UTC" % (d, MONTHS_TITLE[int(mo) - 1], y))
    return out


def check_o3_header(buf, file_name):
    h = ncclassic.parse_header(buf)
    if h["version"] != 1:
        raise ValueError("%s: expected CDF-1, got version %d" % (file_name, h["version"]))
    if h["dims"] != [("time", N_TIME)]:
        raise ValueError("%s: unexpected dims %r" % (file_name, h["dims"]))
    g = h["gatts"]
    if g.get("product_version") != "2.0":
        raise ValueError("%s: product_version %r" % (file_name, g.get("product_version")))
    if "MOSAiC 10Hz wind velocities and trace gas concentrations" not in g.get("title", ""):
        raise ValueError("%s: unexpected title %r" % (file_name, g.get("title")))
    if g.get("time_coverage_start") not in expected_coverage_starts(file_name):
        raise ValueError("%s: time_coverage_start %r not in %r" % (
            file_name, g.get("time_coverage_start"), expected_coverage_starts(file_name)))
    v = h["vars"].get("o3")
    if v is None:
        raise ValueError("%s: no o3 variable" % file_name)
    if v["dims"] != ["time"] or v["nc_type"] != 6 or v["vsize"] != O3_BYTES:
        raise ValueError("%s: o3 layout %r/%r/%r" % (file_name, v["dims"], v["nc_type"], v["vsize"]))
    a = v["atts"]
    if a.get("units") != "ppb" or a.get("long_name") != "mole_fraction_of_ozone_in_dry_air":
        raise ValueError("%s: o3 units/long_name %r/%r" % (file_name, a.get("units"), a.get("long_name")))
    if "nitric oxide-ozone chemil" not in a.get("instrument", ""):
        raise ValueError("%s: o3 instrument %r" % (file_name, a.get("instrument")))
    if str(a.get("missing_value")).strip() != "-99999":
        raise ValueError("%s: o3 missing_value %r" % (file_name, a.get("missing_value")))
    # fixed-size (non-record) variable: begin must lie after the header
    if v["begin"] < h["header_len"]:
        raise ValueError("%s: o3 begin %d inside header" % (file_name, v["begin"]))
    return h, v
