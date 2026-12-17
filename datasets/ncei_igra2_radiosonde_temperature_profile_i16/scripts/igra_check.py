#!/usr/bin/env python3
"""Semantic validation of one downloaded IGRA2 period-of-record station zip.

Usage: igra_check.py {quick|full} STATION_ID ZIP_PATH MIN_BYTES

quick: size, zip structure, member name, first header line.
full : quick + CRC check of the whole member (zipfile.testzip), which also
       catches a resumed .part that mixed two daily regenerations of the file.
Exit 0 when valid, 1 otherwise (reason on stderr).
"""
import os
import re
import sys
import zipfile


def fail(msg):
    print(f"igra_check: {msg}", file=sys.stderr)
    sys.exit(1)


def main():
    if len(sys.argv) != 5 or sys.argv[1] not in ("quick", "full"):
        fail("usage: igra_check.py {quick|full} STATION_ID ZIP_PATH MIN_BYTES")
    mode, sid, path, min_bytes = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
    if not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}", sid):
        fail(f"bad station id {sid!r}")
    if not os.path.isfile(path):
        fail(f"missing {path}")
    size = os.path.getsize(path)
    if size < min_bytes:
        fail(f"{sid}: size {size} < minimum {min_bytes}")
    with open(path, "rb") as fh:
        if fh.read(4) != b"PK\x03\x04":
            fail(f"{sid}: not a zip (bad local header magic)")
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        fail(f"{sid}: bad zip: {exc}")
    with zf:
        names = zf.namelist()
        want = f"{sid}-data.txt"
        if names != [want]:
            fail(f"{sid}: members {names!r} != [{want!r}]")
        info = zf.getinfo(want)
        if info.file_size < 4 * min_bytes // 2:
            fail(f"{sid}: implausible uncompressed size {info.file_size}")
        with zf.open(want) as member:
            head = member.read(4096).split(b"\n")
        first, second = head[0], head[1]
        hdr = re.compile(rb"^#" + sid.encode() + rb" (\d{4}) (\d\d) (\d\d) (\d\d) (\d{4}) ([ \d]{4}) ")
        m = hdr.match(first)
        if not m:
            fail(f"{sid}: first line is not an IGRA2 header: {first[:80]!r}")
        if not (1800 <= int(m.group(1)) <= 2026):
            fail(f"{sid}: implausible first sounding year {m.group(1)!r}")
        if len(second) < 51 or not re.match(rb"^[123][012] [ \-\d]{5} [ \-\d]{6}[ AB]", second):
            fail(f"{sid}: second line is not an IGRA2 level record: {second[:60]!r}")
        if mode == "full":
            bad = zf.testzip()
            if bad is not None:
                fail(f"{sid}: CRC failure in member {bad}")
    print(f"igra_check: ok {mode} {sid} size={size} first_year={m.group(1).decode()}")


if __name__ == "__main__":
    main()
