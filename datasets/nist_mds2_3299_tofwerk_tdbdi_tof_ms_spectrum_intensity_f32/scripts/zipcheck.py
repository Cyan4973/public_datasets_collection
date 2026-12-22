#!/usr/bin/env python3
"""Zip-level helpers for the mds2-3299 explosives zip (no zip64, 126 entries).

  list   <tail.bin> <tail_start>          print the pinned-member TSV for every
                                          raw '.h5' member (used by discover.sh)
  cd     <tail.bin> <tail_start> <pins>   check the live central directory
                                          against scripts/members.tsv
  lfh    <lfh.bin> <stem> <pins>          check one fetched local file header
  member <payload.deflate> <stem> <pins>  inflate one member, check size,
                                          CRC-32, Tofwerk userblock and HDF5
                                          superblock, without writing it out
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tofh5 import USERBLOCK, inflate_member, read_pins  # noqa: E402

ZIP_SIZE = 3165366716
CD_OFFSET = 3165348929
CD_SIZE = 17765
CD_ENTRIES = 126
H5_DIR = "TD-DBDI-MS Explosives NIST Data Publication/Raw MS Data Files (.h5 and .mzML)/"
FIELDS = ["stem", "local_header_offset", "data_offset", "compressed_size",
          "uncompressed_size", "crc32", "zip_name"]


def parse_cd(tail: bytes, tail_start: int) -> list[dict]:
    if tail_start + len(tail) != ZIP_SIZE:
        raise SystemExit(f"tail does not end at the zip size {ZIP_SIZE}")
    e = len(tail) - 22
    if tail[e:e + 4] != b"PK\x05\x06":
        raise SystemExit("EOCD record not at the end of the zip (comment present?)")
    _sig, disk, cd_disk, n_here, n, cd_size, cd_off, clen = struct.unpack_from("<IHHHHIIH", tail, e)
    if (disk, cd_disk, n_here, n, cd_size, cd_off, clen) != (0, 0, CD_ENTRIES, CD_ENTRIES, CD_SIZE, CD_OFFSET, 0):
        raise SystemExit(f"EOCD mismatch: entries={n} cd_size={cd_size} cd_offset={cd_off}")
    p = cd_off - tail_start
    out = []
    for _ in range(n):
        (sig, _vm, _vn, flags, method, _t, _d, crc, csz, usz, nl, xl, cl, _ds, _ia, _ea,
         lho) = struct.unpack_from("<IHHHHHHIIIHHHHHII", tail, p)
        if sig != 0x02014B50:
            raise SystemExit("bad central directory signature")
        name = tail[p + 46:p + 46 + nl].decode("cp437")
        out.append({"zip_name": name, "flags": flags, "method": method, "crc32": crc,
                    "compressed_size": csz, "uncompressed_size": usz, "local_header_offset": lho,
                    "name_len": nl, "cd_extra_len": xl})
        p += 46 + nl + xl + cl
    if p != cd_off - tail_start + cd_size:
        raise SystemExit("central directory size mismatch")
    return out


def h5_members(entries: list[dict]) -> list[dict]:
    rows = [e for e in entries if e["zip_name"].startswith(H5_DIR) and e["zip_name"].endswith(".h5")]
    for e in rows:
        if e["method"] != 8 or e["flags"] & 0x09:
            raise SystemExit(f"{e['zip_name']}: method {e['method']} flags {e['flags']} unsupported")
    return rows


def cmd_list(tail_path: str, tail_start: str) -> None:
    rows = h5_members(parse_cd(Path(tail_path).read_bytes(), int(tail_start)))
    print("\t".join(FIELDS))
    for e in rows:
        stem = e["zip_name"][len(H5_DIR):-3]
        # local header has no extra field in this zip (checked by 'lfh' at download time)
        data_off = e["local_header_offset"] + 30 + e["name_len"]
        print("\t".join([stem, str(e["local_header_offset"]), str(data_off), str(e["compressed_size"]),
                         str(e["uncompressed_size"]), f"{e['crc32']:08x}", e["zip_name"]]))


def cmd_cd(tail_path: str, tail_start: str, pins_path: str) -> None:
    rows = {e["zip_name"]: e for e in h5_members(parse_cd(Path(tail_path).read_bytes(), int(tail_start)))}
    pins = read_pins(Path(pins_path))
    if len(rows) != len(pins):
        raise SystemExit(f"zip lists {len(rows)} raw .h5 members, pins list {len(pins)}")
    for pin in pins:
        e = rows.get(pin["zip_name"])
        if e is None:
            raise SystemExit(f"pinned member missing from the zip: {pin['zip_name']}")
        for k in ("local_header_offset", "compressed_size", "uncompressed_size", "crc32"):
            if e[k] != pin[k]:
                raise SystemExit(f"{pin['stem']}: central directory {k}={e[k]} != pinned {pin[k]}")
    print(f"central directory ok: {len(pins)} pinned .h5 members match")


def _pin(pins_path: str, stem: str) -> dict:
    for pin in read_pins(Path(pins_path)):
        if pin["stem"] == stem:
            return pin
    raise SystemExit(f"unknown stem {stem}")


def cmd_lfh(lfh_path: str, stem: str, pins_path: str) -> None:
    pin = _pin(pins_path, stem)
    b = Path(lfh_path).read_bytes()
    sig, _ver, flags, method, _t, _d, crc, csz, usz, nl, xl = struct.unpack_from("<IHHHHHIIIHH", b, 0)
    name = b[30:30 + nl].decode("cp437")
    if sig != 0x04034B50 or method != 8 or flags & 0x09:
        raise SystemExit(f"{stem}: bad local header sig={sig:#x} method={method} flags={flags}")
    if (name, crc, csz, usz) != (pin["zip_name"], pin["crc32"], pin["compressed_size"], pin["uncompressed_size"]):
        raise SystemExit(f"{stem}: local header fields differ from pins")
    if pin["local_header_offset"] + 30 + nl + xl != pin["data_offset"]:
        raise SystemExit(f"{stem}: data offset {pin['local_header_offset'] + 30 + nl + xl} != pinned {pin['data_offset']}")
    print(f"local header ok: {stem}")


def cmd_member(payload: str, stem: str, pins_path: str) -> None:
    pin = _pin(pins_path, stem)
    path = Path(payload)
    if path.stat().st_size != pin["compressed_size"]:
        raise SystemExit(f"{stem}: payload {path.stat().st_size} bytes != {pin['compressed_size']}")
    buf = inflate_member(path, pin["uncompressed_size"], pin["crc32"])
    if b"Tofwerk AG" not in buf[:USERBLOCK] or buf[USERBLOCK:USERBLOCK + 8] != b"\x89HDF\r\n\x1a\n":
        raise SystemExit(f"{stem}: not a Tofwerk TofDaq HDF5 file")
    print(f"member ok: {stem} inflated={len(buf)} crc32={pin['crc32']:08x}")


if __name__ == "__main__":
    cmds = {"list": cmd_list, "cd": cmd_cd, "lfh": cmd_lfh, "member": cmd_member}
    if len(sys.argv) < 2 or sys.argv[1] not in cmds:
        raise SystemExit(__doc__)
    cmds[sys.argv[1]](*sys.argv[2:])
