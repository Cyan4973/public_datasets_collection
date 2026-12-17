#!/usr/bin/env python3
"""Semantic validation of one Voyager 2 PRA high-rate frame (label or DAT).

usage:
  check_payload.py label <file.LBL> <product_id> <start_time>
  check_payload.py dat   <file.DAT> <product_id> <start_time>

The dat mode prints "<zeros_f1> <zeros_f2> <zeros_f3> <zeros_f4> <out_of_range>"
on success (counts over 160,000 values per channel; out_of_range counts nonzero
values outside the label's VALID_MINIMUM..VALID_MAXIMUM = 1300..9000).
"""
import datetime
import re
import struct
import sys
from array import array

DAT_SIZE = 1280028
HEADER_BYTES = 28
HALF_OFFSET = 640028
FREQS = (921600, 614400, 614400, 307200)
VALID_MIN, VALID_MAX = 1300, 9000
MAX_OUT_OF_RANGE_FRACTION = 0.01


def fail(msg):
    print(f"FATAL {msg}", file=sys.stderr)
    sys.exit(1)


def check_label(path, product, start):
    text = open(path, "rb").read().decode("ascii")

    def need(pattern, what):
        if not re.search(pattern, text, re.M):
            fail(f"{path}: {what}")

    need(r'^DATA_SET_ID\s*=\s*"VG2-N-PRA-2-RDR-HIGHRATE-60MS-V1\.0"', "DATA_SET_ID")
    need(r'^PRODUCT_ID\s*=\s*"' + re.escape(product) + r'\.DAT"', "PRODUCT_ID")
    need(r'^START_TIME\s*=\s*' + re.escape(start) + r'\s*$', "START_TIME")
    need(r'^MISSION_PHASE_NAME\s*=\s*"NEPTUNE ENCOUNTER"', "MISSION_PHASE_NAME")
    need(r'^INSTRUMENT_ID\s*=\s*PRA\s*$', "INSTRUMENT_ID")
    need(r'^CENTER_FREQUENCY\s*=\s*\(921600\.0, 614400\.0, 614400\.0, 307200\.0\)', "CENTER_FREQUENCY")
    need(r'^BANDWIDTH\s*=\s*200\.0\s*$', "BANDWIDTH")
    need(r'^\^HEADER_TABLE\s*=\s*\("' + re.escape(product) + r'\.DAT", 1 <BYTES>\)', "HEADER_TABLE pointer")
    need(r'^\^F1_F2_TIME_SERIES\s*=\s*\("' + re.escape(product) + r'\.DAT", 29 <BYTES>\)', "F1_F2 pointer")
    need(r'^\^F3_F4_TIME_SERIES\s*=\s*\("' + re.escape(product) + r'\.DAT", 640029 <BYTES>\)', "F3_F4 pointer")
    for obj in ("F1_F2_TIME_SERIES", "F3_F4_TIME_SERIES"):
        m = re.search(r"^OBJECT\s*=\s*" + obj + r"\s*$(.*?)^END_OBJECT\s*=\s*" + obj, text, re.M | re.S)
        if not m:
            fail(f"{path}: object {obj} missing")
        body = m.group(1)
        for pat in (r"ROWS\s*=\s*400\b", r"ROW_BYTES\s*=\s*1600\b", r"ITEM_BITS\s*=\s*16\b",
                    r'UNIT\s*=\s*"MILLIBELL"', r"BIT_DATA_TYPE\s*=\s*UNSIGNED_INTEGER",
                    r"VALID_MINIMUM\s*=\s*1300\b", r"VALID_MAXIMUM\s*=\s*9000\b"):
            if not re.search(pat, body):
                fail(f"{path}: {obj} lacks {pat}")


def check_dat(path, product, start):
    data = open(path, "rb").read()
    if len(data) != DAT_SIZE:
        fail(f"{path}: size {len(data)} != {DAT_SIZE}")
    year, doy, hh, mm, ss, sc, _fi, _ff = struct.unpack(">HHBBBBHB", data[:11])
    freqs = struct.unpack(">IIII", data[11:27])
    if sc != 2 or freqs != FREQS or data[27] != 200:
        fail(f"{path}: header spacecraft={sc} freqs={freqs} bandwidth={data[27]}")
    t = datetime.datetime(year, 1, 1) + datetime.timedelta(days=doy - 1, hours=hh, minutes=mm, seconds=ss)
    if t.strftime("%Y-%m-%dT%H:%M:%S") != start[:19]:
        fail(f"{path}: header time {t} != label START_TIME {start}")
    zeros = []
    oor = 0
    for off in (HEADER_BYTES, HALF_OFFSET):
        vals = array("H", data[off:off + 640000])
        if sys.byteorder == "little":
            vals.byteswap()
        for ch in (vals[0::2], vals[1::2]):
            zeros.append(ch.count(0))
            oor += sum(1 for v in ch if v and (v < VALID_MIN or v > VALID_MAX))
    if oor > MAX_OUT_OF_RANGE_FRACTION * 640000:
        fail(f"{path}: {oor} nonzero values outside {VALID_MIN}..{VALID_MAX} (misparse?)")
    if min(zeros) == 160000:
        fail(f"{path}: every channel is all zero")
    print(" ".join(str(z) for z in zeros), oor)


def main():
    mode, path, product, start = sys.argv[1:5]
    if mode == "label":
        check_label(path, product, start)
    elif mode == "dat":
        check_dat(path, product, start)
    else:
        fail(f"unknown mode {mode}")


if __name__ == "__main__":
    main()
