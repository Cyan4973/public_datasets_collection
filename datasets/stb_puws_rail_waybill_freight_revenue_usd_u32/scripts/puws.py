#!/usr/bin/env python3
"""Shared helpers for stb_puws_rail_waybill_freight_revenue_usd_u32.

Line-iterating parser for the STB Public Use Waybill Sample (PUWS) 247-byte
fixed-width record file. Used by download-time validation and by build.
verify.py deliberately does NOT import this module (it re-derives with a
fixed-stride reader).

Layout facts (2023 Reference Guide, Table 4-6 "247-Byte STB Public Use Waybill
File Record Layout"): field 13 STCC cols 36-40, field 14 billed tons 41-47,
field 15 actual tons 48-54, field 16 Freight Revenue ($) 9 N cols 55-63,
field 17 Transit Charges ($) 9 N 64-72, field 18 Misc Charges ($) 9 N 73-81.
Zero-based slices: revenue [54:63], transit [63:72], misc [72:81].
1996-2001 and 2005-2024 zero-pad numeric fields; 2002-2004 space-pad them.
"""
import array
import os
import re
import sys
import zipfile

DATASET_ID = "stb_puws_rail_waybill_freight_revenue_usd_u32"
SERIES_ID = "freight_revenue_usd_u32"
RECORD_LEN = 247
REV = slice(54, 63)
GUARDS = (slice(63, 72), slice(72, 81))  # transit + misc charges: shift guard
NUM_RE = re.compile(rb"\A *[0-9]+\Z")  # left space-padded or zero-padded digits
BLANK = b" " * 9
# Tolerances: a "trace" of unusable revenue fields is dropped and counted;
# anything above this is fatal (layout drift / corrupt file).
MAX_BAD_ABS = 10
MAX_BAD_FRAC = 1e-4
MIN_GUARD_FRAC = 0.999
STCC = slice(35, 40)  # field 13, 5-digit STCC; major group 01-49 => first digit 0-4
MIN_STCC_FRAC = 0.99


def read_resources(recipe_dir):
    rows = []
    with open(os.path.join(recipe_dir, "resources.tsv"), encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for ln in fh:
            if not ln.strip():
                continue
            rec = dict(zip(header, ln.rstrip("\n").split("\t")))
            for k in ("year", "zip_bytes", "member_bytes", "expected_records"):
                rec[k] = int(rec[k])
            rows.append(rec)
    return rows


def open_member(zip_path, res):
    """Open the pinned record member after checking name, size and CRC pins."""
    zf = zipfile.ZipFile(zip_path)
    try:
        info = zf.getinfo(res["member"])
    except KeyError:
        zf.close()
        raise ValueError("%s: pinned member %r missing (members: %r)"
                         % (zip_path, res["member"], zf.namelist()))
    if info.file_size != res["member_bytes"]:
        raise ValueError("%s: member size %d != pin %d" % (zip_path, info.file_size, res["member_bytes"]))
    if "%08x" % info.CRC != res["member_crc32"]:
        raise ValueError("%s: member crc %08x != pin %s" % (zip_path, info.CRC, res["member_crc32"]))
    # The pinned member must be the largest fixed-width text member (sanity
    # against a re-packed archive). 2000 ships Public_a/_b halves that
    # partition Public_u; they are smaller and never selected.
    for other in zf.infolist():
        low = other.filename.lower()
        if other.filename != info.filename and low.endswith((".asc", ".txt", ".dat")) \
                and "excluded" not in low and other.file_size > info.file_size:
            raise ValueError("%s: member %r larger than pinned %r" % (zip_path, other.filename, info.filename))
    return zf, zf.open(info)


def parse_stream(fh):
    """Parse a PUWS record stream. Returns (values array('I'), stats dict).

    Every non-trailer line must be exactly 247 bytes after removing CR/LF.
    Trailer lines (empty or only 0x1A EOF bytes) are allowed only after the
    last record. Revenue must match space/zero-padded digits; blank or
    malformed revenue fields are dropped and counted (bounded trace only).
    """
    vals = array.array("I")
    n_lines = 0
    trailer = 0
    blank = 0
    malformed = 0
    guard_ok = [0, 0]
    zero = 0
    crlf = 0
    stcc_ok = 0
    for raw in fh:
        line = raw
        if line.endswith(b"\n"):
            line = line[:-1]
            if line.endswith(b"\r"):
                line = line[:-1]
                crlf += 1
        if not line.strip(b"\x1a"):
            trailer += 1
            continue
        if trailer:
            raise ValueError("record after trailer/blank line at line %d" % (n_lines + trailer + 1))
        n_lines += 1
        if len(line) != RECORD_LEN:
            raise ValueError("line %d has length %d (expected %d)" % (n_lines, len(line), RECORD_LEN))
        st5 = line[STCC]
        if st5.isdigit() and st5[0] in b"01234":
            stcc_ok += 1
        for gi, g in enumerate(GUARDS):
            f = line[g]
            if f == BLANK or NUM_RE.match(f):
                guard_ok[gi] += 1
        f = line[REV]
        if f == BLANK:
            blank += 1
            continue
        if not NUM_RE.match(f):
            malformed += 1
            continue
        v = int(f)
        if v == 0:
            zero += 1
        vals.append(v)
    if n_lines == 0:
        raise ValueError("no records")
    dropped = blank + malformed
    if dropped > max(MAX_BAD_ABS, MAX_BAD_FRAC * n_lines):
        raise ValueError("%d of %d revenue fields blank/malformed (blank=%d malformed=%d): layout drift?"
                         % (dropped, n_lines, blank, malformed, ))
    for gi in range(2):
        if guard_ok[gi] < MIN_GUARD_FRAC * n_lines:
            raise ValueError("shift guard %d failed: only %d of %d records numeric at cols %s"
                             % (gi, guard_ok[gi], n_lines, GUARDS[gi]))
    if stcc_ok < MIN_STCC_FRAC * n_lines:
        raise ValueError("STCC guard failed: only %d of %d records have a 5-digit STCC at cols 36-40"
                         % (stcc_ok, n_lines))
    stats = {"stcc_guard_ok": stcc_ok, "records": n_lines, "values": len(vals), "blank_revenue_dropped": blank,
             "malformed_revenue_dropped": malformed, "zero_revenue_kept": zero,
             "trailer_lines": trailer, "crlf_lines": crlf}
    return vals, stats


def to_le_bytes(vals):
    a = array.array("I", vals)
    if a.itemsize != 4:
        raise RuntimeError("array('I') itemsize %d" % a.itemsize)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()
