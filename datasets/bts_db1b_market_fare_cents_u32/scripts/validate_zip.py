#!/usr/bin/env python3
"""Semantic validation of one DB1B Market Q1 PREZIP zip (used by download.sh).

usage: validate_zip.py <zip> <year> <content_length> <crc32_hex> <compressed> <uncompressed>

Checks, without writing anything to disk:
- file size equals the pinned Content-Length;
- the archive has exactly the members
  Origin_and_Destination_Survey_DB1BMarket_<year>_1.csv and readme.html;
- the CSV member is deflate, not ZIP64, and its CRC-32 / compressed /
  uncompressed sizes in the central directory AND the local header equal the
  pins in resources.tsv;
- the whole CSV member inflates with a matching CRC-32 (zipfile raises on a
  mismatch) and the inflated byte count equals the pin;
- the first line is the expected 42-column header with MktFare at index 34;
- the first 2,000 data rows have Year == <year>, Quarter == 1 and a MktFare
  that is a non-negative decimal with at most 2 fraction digits;
- at least 1,000,000 data lines.

Prints one tab-separated ledger line: year, data_rows, sha256(zip), zip_bytes.
"""
import csv
import hashlib
import os
import re
import struct
import sys
import zipfile

EXPECTED_HEADER = (
    '"ItinID","MktID","MktCoupons","Year","Quarter","OriginAirportID","OriginAirportSeqID",'
    '"OriginCityMarketID","Origin","OriginCountry","OriginStateFips","OriginState",'
    '"OriginStateName","OriginWac","DestAirportID","DestAirportSeqID","DestCityMarketID",'
    '"Dest","DestCountry","DestStateFips","DestState","DestStateName","DestWac",'
    '"AirportGroup","WacGroup","TkCarrierChange","TkCarrierGroup","OpCarrierChange",'
    '"OpCarrierGroup","RPCarrier","TkCarrier","OpCarrier","BulkFare","Passengers",'
    '"MktFare","MktDistance","MktDistanceGroup","MktMilesFlown","NonStopMiles",'
    '"ItinGeoType","MktGeoType",\n'
).encode("ascii")
FARE_RE = re.compile(r"\d+(?:\.\d{1,2})?")
CHUNK = 1 << 22


def fail(msg):
    print(f"validate_zip: FAIL {msg}", file=sys.stderr)
    sys.exit(1)


def main():
    if len(sys.argv) != 7:
        fail("usage: validate_zip.py <zip> <year> <content_length> <crc32_hex> <compressed> <uncompressed>")
    path, year = sys.argv[1], int(sys.argv[2])
    content_length, crc_pin = int(sys.argv[3]), int(sys.argv[4], 16)
    cs_pin, us_pin = int(sys.argv[5]), int(sys.argv[6])
    size = os.path.getsize(path)
    if size != content_length:
        fail(f"{path}: size {size} != pinned Content-Length {content_length}")
    member = f"Origin_and_Destination_Survey_DB1BMarket_{year}_1.csv"

    with open(path, "rb") as fh:
        head = fh.read(30)
        if len(head) < 30:
            fail("truncated local header")
        sig, _ver, flag, meth, _t, _d, crc, cs, us, nl, el = struct.unpack("<IHHHHHIIIHH", head)
        name = fh.read(nl).decode("ascii", "replace")
        if sig != 0x04034B50:
            fail(f"not a zip local header (signature {sig:#x}); HTML error page?")
        if name != member:
            fail(f"first member {name!r} != {member!r}")
        if meth != 8 or flag & 0x8 or flag & 0x1:
            fail(f"unexpected method {meth} / flags {flag:#x}")
        if (crc, cs, us) != (crc_pin, cs_pin, us_pin):
            fail(f"local header crc/sizes {crc:08x}/{cs}/{us} != pins {crc_pin:08x}/{cs_pin}/{us_pin}")

    zf = zipfile.ZipFile(path)
    names = sorted(zf.namelist())
    if names != sorted([member, "readme.html"]):
        fail(f"members {names}")
    info = zf.getinfo(member)
    if (info.CRC, info.compress_size, info.file_size, info.compress_type) != (crc_pin, cs_pin, us_pin, 8):
        fail(f"central directory mismatch {info.CRC:08x}/{info.compress_size}/{info.file_size}/{info.compress_type}")

    total = 0
    lines = 0
    first = b""
    with zf.open(member) as src:  # zipfile verifies CRC-32 at EOF
        while True:
            buf = src.read(CHUNK)
            if not buf:
                break
            if len(first) < (1 << 20):
                first += buf[: (1 << 20) - len(first)]
            total += len(buf)
            lines += buf.count(b"\n")
    if total != us_pin:
        fail(f"inflated {total} bytes != pinned {us_pin}")
    if not first.startswith(EXPECTED_HEADER):
        fail(f"unexpected header line {first[:200]!r}")
    # drop the last (possibly cut) line of the 1 MiB prefix, then keep 2,000
    text = first[len(EXPECTED_HEADER):].decode("latin-1").split("\n")[:-1][:2000]
    checked = 0
    for row in csv.reader(text):
        if not row:
            continue
        if len(row) != 42:
            fail(f"row with {len(row)} fields: {row[:6]}")
        if row[3] != str(year) or row[4] != "1":
            fail(f"row Year/Quarter {row[3]}/{row[4]} != {year}/1")
        if not FARE_RE.fullmatch(row[34]):
            fail(f"MktFare {row[34]!r} is not a non-negative <=2-decimal number")
        checked += 1
    if checked < 1000:
        fail(f"only {checked} prefix rows checked")
    data_rows = lines - 1
    if data_rows < 1_000_000:
        fail(f"only {data_rows} data lines")

    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for buf in iter(lambda: fh.read(CHUNK), b""):
            h.update(buf)
    print(f"{year}\t{data_rows}\t{h.hexdigest()}\t{size}")


if __name__ == "__main__":
    main()
