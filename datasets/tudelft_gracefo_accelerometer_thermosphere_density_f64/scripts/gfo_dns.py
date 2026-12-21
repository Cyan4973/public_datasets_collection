#!/usr/bin/env python3
"""Shared constants and the fixed-format parser for TU Delft GRACE-FO
(GRACE-C) accelerometer-derived thermosphere density files, version 02c.

Each GC_DNS_ACC_YYYY_MM_v02c.zip holds one deflated member
GC_DNS_ACC_YYYY_MM_v02c.txt: a '#' header (license, column definitions,
Fortran format string) followed by fixed-format rows written with

    (a27,1x,f10.3,1X,f8.3,1X,f7.3,1X,f6.3,1X,f7.3,1X,e15.8,1X,e15.8,1X,f4.1,1X,f4.1)

so every data row is exactly 112 characters. Column 9 (e15.8, 0-based slice
[71:86]) is the accelerometer-derived neutral mass density in kg/m3;
column 11 (f4.1, slice [103:107]) is its 0/1 anomaly flag.
"""
from __future__ import annotations

import re
import zipfile

DATASET_ID = "tudelft_gracefo_accelerometer_thermosphere_density_f64"
PRIMARY = "density_kg_m3_f64"
AUX_FLAG = "density_flag_u8"

FILE_RE = re.compile(r"^GC_DNS_ACC_(\d{4})_(\d{2})_v02c\.zip$")

# Header lines that must be present verbatim in every file.
REQUIRED_HEADER_LINES = (
    "# Thermosphere neutral density and crosswind data (c) by",
    "#   Delft University of Technology",
    "# Thermosphere neutral density and crosswind data are licensed under",
    "# the Creative Commons Attribution 4.0 International (CC BY 4.0) License.",
    "#   https://creativecommons.org/licenses/by/4.0/",
    "# Column  3:         Time system: UTC or GPS (differs per mission)",
    "# Column  9:  e15.8  Density derived from accelerometer measurements (kg/m3)",
    "# Column 10:  e15.8  Running orbit average of density (kg/m3)",
    "# Column 11:   f4.1  Flag for density: 0 = nominal data, 1 = anomalous data (-)",
    "# Fortran style format string: (a27,1x,f10.3,1X,f8.3,1X,f7.3,1X,f6.3,1X,f7.3,1X,e15.8,1X,e15.8,1X,f4.1,1X,f4.1)",
)

ROW_LEN = 112
DENS_SLICE = slice(71, 86)
FLAG_SLICE = slice(103, 107)
# a27 = 'YYYY-MM-DD hh:mm:ss.sss SYS'
TIME_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2}):(\d{2})\.(\d{3}) (GPS|UTC)$")
E15_8_RE = re.compile(r"^[ -]0\.\d{8}E[+-]\d{2}$")
FLAG_VALUES = {" 0.0": 0, " 1.0": 1}
# The only non-numeric density the product publishes: Fortran's rendering of
# -Inf in an e15.8 field (12 rows in 2022-10/2022-11, all flagged 1.0). Such
# rows carry no density and are dropped (counted); anything else is fatal.
NEG_INF_FIELD = "      -Infinity"
# Separator columns (1X) of the format string, 0-based.
SEP_COLS = (27, 38, 47, 55, 62, 70, 86, 102, 107)


def member_name(zip_name: str) -> str:
    return zip_name[:-4] + ".txt"


def read_member_text(zip_path, zip_name: str) -> str:
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        expected = member_name(zip_name)
        if names != [expected]:
            raise ValueError(f"{zip_name}: unexpected members {names}")
        raw = zf.read(expected)  # CRC-checked by zipfile
    return raw.decode("ascii")


def split_header(text: str, zip_name: str):
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    header = []
    i = 0
    while i < len(lines) and lines[i].startswith("#"):
        header.append(lines[i].rstrip("\r"))
        i += 1
    body = lines[i:]
    for ln in body:
        if ln.startswith("#"):
            raise ValueError(f"{zip_name}: '#' line after data start")
    missing = [h for h in REQUIRED_HEADER_LINES if h not in header]
    if missing:
        raise ValueError(f"{zip_name}: header lines missing: {missing}")
    return header, body


def fortran_e15_8(v: float) -> str:
    """Re-render a double as Fortran e15.8 (0.dddddddd E+xx with a sign slot)."""
    if v == 0.0:
        return " 0.00000000E+00"
    s = "%.7E" % abs(v)  # d.dddddddE+xx, correctly rounded to 8 significant digits
    mant, exp = s.split("E")
    digits = mant.replace(".", "")
    e = int(exp) + 1
    return ("-" if v < 0 else " ") + "0." + digits + "E" + ("-" if e < 0 else "+") + "%02d" % abs(e)


def parse_rows(body, zip_name: str, year: int, month: int):
    """Fixed-format parse. Returns (densities, flags, stats). Raises on any
    malformed row; there is no missing-value substitution. Rows whose density
    field is the published '-Infinity' sentinel (and flagged 1.0) are dropped
    from both series and counted in stats['dropped_neg_infinity_rows']."""
    n_neg_inf = 0
    dens = []
    flags = []
    systems = set()
    n_nonincreasing = 0
    prev_t = None
    first = last = None
    for lineno, ln in enumerate(body, 1):
        if len(ln) != ROW_LEN:
            raise ValueError(f"{zip_name}:{lineno}: row length {len(ln)} != {ROW_LEN}")
        for c in SEP_COLS:
            if ln[c] != " ":
                raise ValueError(f"{zip_name}:{lineno}: column {c} is not a 1X separator")
        m = TIME_RE.match(ln[0:27])
        if not m:
            raise ValueError(f"{zip_name}:{lineno}: bad a27 date/time field {ln[0:27]!r}")
        yy, mo = int(m.group(1)), int(m.group(2))
        if (yy, mo) != (year, month):
            raise ValueError(f"{zip_name}:{lineno}: row month {yy}-{mo:02d} outside file month")
        systems.add(m.group(8))
        t = (int(m.group(3)) * 86400 + int(m.group(4)) * 3600 + int(m.group(5)) * 60
             + int(m.group(6))) * 1000 + int(m.group(7))
        if prev_t is not None and t <= prev_t:
            n_nonincreasing += 1
        prev_t = t
        if first is None:
            first = ln[0:23]
        last = ln[0:23]
        s = ln[DENS_SLICE]
        if s == NEG_INF_FIELD:
            if ln[FLAG_SLICE] != " 1.0":
                raise ValueError(f"{zip_name}:{lineno}: -Infinity density without flag 1.0")
            n_neg_inf += 1
            continue
        if not E15_8_RE.match(s):
            raise ValueError(f"{zip_name}:{lineno}: density field {s!r} is not e15.8")
        v = float(s)
        if fortran_e15_8(v) != s:
            raise ValueError(f"{zip_name}:{lineno}: density {s!r} does not round-trip")
        f = ln[FLAG_SLICE]
        if f not in FLAG_VALUES:
            raise ValueError(f"{zip_name}:{lineno}: density flag {f!r} not 0.0/1.0")
        dens.append(v)
        flags.append(FLAG_VALUES[f])
    if len(systems) != 1:
        raise ValueError(f"{zip_name}: expected one time system, got {sorted(systems)}")
    stats = dict(time_system=systems.pop(), first_time=first, last_time=last,
                 nonincreasing_time_steps=n_nonincreasing,
                 dropped_neg_infinity_rows=n_neg_inf)
    return dens, flags, stats
