#!/usr/bin/env python3
"""Validate the locally fetched pieces of the pinned MaStR Gesamtdatenexport zip.

Modes:
  cd     <cd_tail.bin>                      parse EOCD + central directory, check pins,
                                            print the EinheitenSolar byte range
  range  <cd_tail.bin> <solar_range.bin>    walk every local header in the range file and
                                            check name, method, flags and sizes against the
                                            central directory (CRC32 is checked at build time,
                                            where every member is fully inflated anyway)

Pure standard library; reads only local files.
"""
from __future__ import annotations

import re
import struct
import sys

ZIP_TOTAL = 3_218_297_640
CD_OFFSET = 3_218_251_631
CD_SIZE = 45_987
ENTRIES = 440
SOLAR_MEMBERS = 66
SOLAR_START = 673_446_492
SOLAR_END = 1_772_179_753  # exclusive: local header offset of the next member
SOLAR_COMPRESSED = 1_098_729_904
SOLAR_UNCOMPRESSED = 22_358_148_758
NAME_RE = re.compile(r"EinheitenSolar_(\d+)\.xml")


def parse_cd(path: str) -> list[dict]:
    b = open(path, "rb").read()
    if len(b) != ZIP_TOTAL - CD_OFFSET:
        raise SystemExit(f"cd tail size {len(b)} != {ZIP_TOTAL - CD_OFFSET}")
    e = len(b) - 22
    sig, dn, dcd, ne, nt, cdsz, cdoff, cl = struct.unpack("<IHHHHIIH", b[e:e + 22])
    if sig != 0x06054B50 or cl != 0:
        raise SystemExit("EOCD signature/comment mismatch")
    if (nt, ne, cdsz, cdoff) != (ENTRIES, ENTRIES, CD_SIZE, CD_OFFSET):
        raise SystemExit(f"EOCD mismatch entries={nt} cdsize={cdsz} cdoff={cdoff}")
    p = 0
    entries = []
    for _ in range(nt):
        (sig, _vm, _vn, flags, method, _mt, _md, crc, csize, usize, fnl, exl, cml,
         _dsk, _ia, _ea, lho) = struct.unpack("<IHHHHHHIIIHHHHHII", b[p:p + 46])
        if sig != 0x02014B50:
            raise SystemExit(f"central directory entry signature mismatch at {p}")
        name = b[p + 46:p + 46 + fnl].decode("cp437")
        entries.append(dict(name=name, flags=flags, method=method, crc=crc, csize=csize,
                            usize=usize, lho=lho))
        p += 46 + fnl + exl + cml
    if p != CD_SIZE:
        raise SystemExit(f"central directory walk ended at {p} != {CD_SIZE}")
    entries.sort(key=lambda x: x["lho"])
    for i, ent in enumerate(entries):
        ent["next"] = entries[i + 1]["lho"] if i + 1 < len(entries) else CD_OFFSET
    return entries


def solar_members(entries: list[dict]) -> list[dict]:
    solar = [e for e in entries if NAME_RE.fullmatch(e["name"])]
    if len(solar) != SOLAR_MEMBERS:
        raise SystemExit(f"EinheitenSolar member count {len(solar)} != {SOLAR_MEMBERS}")
    if solar[0]["lho"] != SOLAR_START or solar[-1]["next"] != SOLAR_END:
        raise SystemExit("EinheitenSolar byte range moved")
    # contiguity: no foreign member inside the range
    inside = [e for e in entries if SOLAR_START <= e["lho"] < SOLAR_END]
    if len(inside) != SOLAR_MEMBERS:
        raise SystemExit("foreign member inside EinheitenSolar range")
    if sum(e["csize"] for e in solar) != SOLAR_COMPRESSED:
        raise SystemExit("EinheitenSolar compressed total mismatch")
    if sum(e["usize"] for e in solar) != SOLAR_UNCOMPRESSED:
        raise SystemExit("EinheitenSolar uncompressed total mismatch")
    nums = sorted(int(NAME_RE.fullmatch(e["name"]).group(1)) for e in solar)
    if nums != list(range(1, SOLAR_MEMBERS + 1)):
        raise SystemExit("EinheitenSolar member numbering is not 1..66")
    for e in solar:
        if e["method"] != 8 or e["flags"] != 0:
            raise SystemExit(f"{e['name']}: unexpected method/flags {e['method']}/{e['flags']}")
    return solar


def check_range(cd_path: str, range_path: str) -> None:
    solar = solar_members(parse_cd(cd_path))
    with open(range_path, "rb") as fh:
        fh.seek(0, 2)
        size = fh.tell()
        if size != SOLAR_END - SOLAR_START:
            raise SystemExit(f"range file size {size} != {SOLAR_END - SOLAR_START}")
        for e in solar:
            rel = e["lho"] - SOLAR_START
            fh.seek(rel)
            h = fh.read(30)
            (sig, _ver, flags, method, _mt, _md, crc, csize, usize, fnl, exl) = struct.unpack(
                "<IHHHHHIIIHH", h)
            name = fh.read(fnl).decode("cp437")
            if sig != 0x04034B50 or name != e["name"]:
                raise SystemExit(f"local header mismatch at rel offset {rel}")
            if (flags, method, crc, csize, usize) != (e["flags"], e["method"], e["crc"], e["csize"], e["usize"]):
                raise SystemExit(f"{name}: local header fields disagree with central directory")
            if e["lho"] + 30 + fnl + exl + csize != e["next"]:
                raise SystemExit(f"{name}: member does not end at next local header")
            fh.seek(rel + 30 + fnl + exl)
            head = fh.read(4)
            if len(head) != 4:
                raise SystemExit(f"{name}: truncated payload")
    print(f"range ok members={len(solar)} bytes={size}")


def main() -> None:
    if len(sys.argv) >= 3 and sys.argv[1] == "cd":
        solar = solar_members(parse_cd(sys.argv[2]))
        print(f"cd ok entries={ENTRIES} solar_members={len(solar)} range={SOLAR_START}-{SOLAR_END - 1}")
    elif len(sys.argv) >= 4 and sys.argv[1] == "range":
        check_range(sys.argv[2], sys.argv[3])
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
