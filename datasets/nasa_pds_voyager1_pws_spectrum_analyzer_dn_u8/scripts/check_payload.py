#!/usr/bin/env python3
"""Semantic payload checks used by download.sh (pure stdlib).

usage:
  check_payload.py label <lbl> <product_id> <file_records> <start_time> <mission_phase>
  check_payload.py dat <dat> <product_id> <file_records>

label: the detached PDS3 label must name the pinned data set, spacecraft,
       product, start time, mission phase, 48-byte records and VGRPWSEL.FMT.
dat:   size must equal 48 * FILE_RECORDS; every record must carry SPACECRAFT 1,
       TELEMETRY_MODE 1..31 and CHANNEL values within the label range
       -1023..1023 (fatal). Time fields are never emitted, so they are only
       sanity checks: records whose HOUR (24..8808), SECOND (<= 3601) or
       MILLISEC (<= 999) fall outside the VGRPWSEL.FMT valid ranges are counted,
       not fatal (the upstream archive carries MILLISEC up to ~3400 in some CR-3
       records, e.g. T780630, MD5-verified), and at most half of the records may
       be time-tagged (YEAR, HOUR // 24) outside the product day (guards against
       a wrong file; identity is already pinned by MD5).
       Prints "<records> <records_in_4s_modes> <off_day_records> <time_anomaly_records>".
"""
import datetime
import re
import struct
import sys

REC = struct.Struct("<4H6xBB16h")  # YEAR HOUR SECOND MILLISEC, skip FDS fields, MODE, SC, CHANNEL[16]
FOUR_SECOND_MODES = {0x01, 0x07, 0x0A, 0x08, 0x0C, 0x0E, 0x16, 0x17, 0x19, 0x1A}


def fail(msg):
    print("FATAL " + msg, file=sys.stderr)
    sys.exit(1)


def label_field(text, name):
    m = re.search(r"^\s*" + re.escape(name) + r"\s*=\s*\"?([^\"\r\n]*?)\"?\s*$", text, re.M)
    if not m:
        fail(f"label has no {name}")
    return m.group(1).strip()


def check_label(path, product, nrec, start, phase):
    text = open(path, "rb").read().decode("ascii")
    expect = {
        "PDS_VERSION_ID": "PDS3",
        "RECORD_TYPE": "FIXED_LENGTH",
        "RECORD_BYTES": "48",
        "FILE_RECORDS": nrec,
        "ROWS": nrec,
        "ROW_BYTES": "48",
        "DATA_SET_ID": "VG1-J/S/SS-PWS-2-RDR-SAFULL-V1.0",
        "INSTRUMENT_HOST_ID": "VG1",
        "INSTRUMENT_ID": "PWS",
        "INTERCHANGE_FORMAT": "BINARY",
        "^STRUCTURE": "VGRPWSEL.FMT",
        "PRODUCT_ID": product,
        "START_TIME": start,
        "MISSION_PHASE_NAME": phase,
    }
    for k, v in expect.items():
        got = label_field(text, k)
        if got != v:
            fail(f"{path}: {k}={got!r}, expected {v!r}")


def product_day(product):
    m = re.fullmatch(r"VG1T(\d\d)(\d\d)(\d\d)", product)
    if not m:
        fail(f"bad product id {product}")
    return datetime.date(1900 + int(m.group(1)), int(m.group(2)), int(m.group(3)))


def check_dat(path, product, nrec):
    data = open(path, "rb").read()
    nrec = int(nrec)
    if len(data) != 48 * nrec:
        fail(f"{path}: size {len(data)} != 48*{nrec}")
    day = product_day(product)
    yy = day.year - 1900
    doy = day.timetuple().tm_yday
    four = 0
    off_day = 0
    time_anom = 0
    for i, r in enumerate(REC.iter_unpack(data)):
        year, hour, sec, ms, mode, sc = r[:6]
        if sc != 1:
            fail(f"{path}: record {i} SPACECRAFT={sc}")
        if not 1 <= mode <= 31:
            fail(f"{path}: record {i} TELEMETRY_MODE={mode}")
        if sec > 3601 or ms > 999 or not 24 <= hour <= 8808:
            time_anom += 1
        if year != yy or hour // 24 != doy:
            off_day += 1
        ch = r[6:]
        if min(ch) < -1023 or max(ch) > 1023:
            fail(f"{path}: record {i} CHANNEL outside -1023..1023")
        if mode in FOUR_SECOND_MODES:
            four += 1
    if 2 * off_day > nrec:
        fail(f"{path}: {off_day} of {nrec} records time-tagged outside the product day")
    print(nrec, four, off_day, time_anom)


def main():
    if len(sys.argv) >= 2 and sys.argv[1] == "label" and len(sys.argv) == 7:
        check_label(*sys.argv[2:])
    elif len(sys.argv) >= 2 and sys.argv[1] == "dat" and len(sys.argv) == 5:
        check_dat(*sys.argv[2:])
    else:
        fail(__doc__)


if __name__ == "__main__":
    main()
