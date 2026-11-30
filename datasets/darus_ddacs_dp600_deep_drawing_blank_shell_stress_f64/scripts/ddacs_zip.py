#!/usr/bin/env python3
"""ZIP64 tail / central-directory / local-header helpers for the DDACS corner zips.

The DDACS corner packages (``<first>_<last>.zip`` on DaRUS doi:10.18419/DARUS-4801)
are 18-44 GB ZIP64 archives of STORED (method 0) ``<index>.h5`` members.  The
recipe never downloads a whole archive: it reads the archive tail (EOCD, ZIP64
EOCD locator, ZIP64 EOCD record and the central directory) with one HTTP range
request, then fetches each selected member's local header plus data with
another range request.  Pure standard library; network I/O stays in curl.

Subcommands
-----------
``tail-entries TAIL_FILE TAIL_START ARCHIVE_SIZE OUT_TSV``
    Parse a tail range and write one TSV row per central-directory entry:
    name, method, crc32 (hex), compressed, uncompressed, local_header_offset.
``member-range CD_TSV NAME ARCHIVE_SIZE``
    Print ``start end`` (inclusive) of the range that covers the member's local
    header (with up to ``LOCAL_SLACK`` bytes of local extra field) plus data.
``extract RANGE_FILE RANGE_START CD_TSV NAME OUT``
    Validate the local header (signature, name, method 0, its own name/extra
    lengths), slice out the member data, check its size and CRC32 against the
    central directory, and write it to OUT.
"""
from __future__ import annotations

import struct
import sys
import zlib
from pathlib import Path

LOCAL_SLACK = 1024
EOCD_SIG = b"PK\x05\x06"
Z64_LOC_SIG = b"PK\x06\x07"
Z64_EOCD_SIG = b"PK\x06\x06"
CD_SIG = b"PK\x01\x02"
LOCAL_SIG = b"PK\x03\x04"


class ZipError(ValueError):
    pass


def parse_tail(tail: bytes, tail_start: int, archive_size: int) -> list[tuple]:
    if tail_start + len(tail) != archive_size:
        raise ZipError(f"tail range [{tail_start}, {tail_start + len(tail)}) does not end at {archive_size}")
    pos = tail.rfind(EOCD_SIG, max(0, len(tail) - 65557))
    if pos < 0:
        raise ZipError("no end-of-central-directory record in tail")
    (_sig, disk, cd_disk, n_here, n_total, cd_size, cd_off, comment_len) = struct.unpack_from(
        "<4s4H2IH", tail, pos)
    if pos + 22 + comment_len != len(tail):
        raise ZipError("EOCD comment does not end at archive end")
    if disk not in (0, 0xFFFF) or cd_disk not in (0, 0xFFFF):
        raise ZipError("multi-disk archive")
    if n_total == 0xFFFF or cd_size == 0xFFFFFFFF or cd_off == 0xFFFFFFFF:
        loc = pos - 20
        if loc < 0 or tail[loc : loc + 4] != Z64_LOC_SIG:
            raise ZipError("ZIP64 EOCD locator missing")
        _s, _d, z64_off, _ndisks = struct.unpack_from("<4sIQI", tail, loc)
        rel = z64_off - tail_start
        if rel < 0 or tail[rel : rel + 4] != Z64_EOCD_SIG:
            raise ZipError("ZIP64 EOCD record outside tail or bad signature")
        (_s, _rsize, _vm, _vn, _dn, _dcd, n_here, n_total, cd_size, cd_off) = struct.unpack_from(
            "<4sQ2H2I4Q", tail, rel)
        cd_end_expected = z64_off
    else:
        cd_end_expected = tail_start + pos
    if n_here != n_total:
        raise ZipError("entry counts disagree")
    if cd_off + cd_size != cd_end_expected:
        raise ZipError(f"central directory [{cd_off}, +{cd_size}) does not abut the EOCD records")
    rel = cd_off - tail_start
    if rel < 0:
        raise ZipError(f"central directory starts {-rel} bytes before the fetched tail; fetch more")
    entries = []
    p = rel
    for _ in range(n_total):
        if tail[p : p + 4] != CD_SIG:
            raise ZipError(f"bad central-directory signature at archive offset {tail_start + p}")
        (_s, _vm, _vn, flags, method, _t, _d, crc, csize, usize, nlen, xlen, clen, _dn, _ia, _ea,
         lho) = struct.unpack_from("<4s6H3I5HIi", tail, p)
        lho &= 0xFFFFFFFF
        name = tail[p + 46 : p + 46 + nlen].decode("utf-8" if flags & 0x800 else "cp437")
        extra = tail[p + 46 + nlen : p + 46 + nlen + xlen]
        need = [usize == 0xFFFFFFFF, csize == 0xFFFFFFFF, lho == 0xFFFFFFFF]
        q = 0
        while q + 4 <= len(extra):
            hid, hlen = struct.unpack_from("<HH", extra, q)
            if hid == 0x0001:
                f = q + 4
                if need[0]:
                    (usize,) = struct.unpack_from("<Q", extra, f); f += 8
                if need[1]:
                    (csize,) = struct.unpack_from("<Q", extra, f); f += 8
                if need[2]:
                    (lho,) = struct.unpack_from("<Q", extra, f); f += 8
                need = [False, False, False]
            q += 4 + hlen
        if any(need):
            raise ZipError(f"{name}: ZIP64 sizes/offset required but no ZIP64 extra field")
        if flags & 0x1:
            raise ZipError(f"{name}: encrypted member")
        entries.append((name, method, crc, csize, usize, lho))
        p += 46 + nlen + xlen + clen
    if p != rel + cd_size:
        raise ZipError("central directory length mismatch after parsing all entries")
    return entries


def read_cd_tsv(path: Path) -> dict[str, tuple]:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines()[1:]:
        name, method, crc, csize, usize, lho = line.split("\t")
        out[name] = (int(method), int(crc, 16), int(csize), int(usize), int(lho))
    return out


def member_range(cd: dict, name: str, archive_size: int) -> tuple[int, int]:
    method, _crc, csize, _usize, lho = cd[name]
    end = min(archive_size - 1, lho + 30 + len(name.encode()) + LOCAL_SLACK + csize - 1)
    return lho, end


def extract(range_bytes, range_start: int, cd: dict, name: str, out: Path) -> None:
    method, crc, csize, usize, lho = cd[name]
    if method != 0 or csize != usize:
        raise ZipError(f"{name}: member is not STORED (method {method})")
    p = lho - range_start
    if p != 0:
        raise ZipError(f"{name}: range does not start at the local header")
    if bytes(range_bytes[0:4]) != LOCAL_SIG:
        raise ZipError(f"{name}: bad local header signature")
    (_s, _v, flags, lmethod, _t, _d, _crc, _cs, _us, nlen, xlen) = struct.unpack_from(
        "<4s5H3I2H", range_bytes, 0)
    lname = bytes(range_bytes[30 : 30 + nlen]).decode("utf-8" if flags & 0x800 else "cp437")
    if lname != name or lmethod != 0:
        raise ZipError(f"{name}: local header name/method mismatch ({lname!r}, {lmethod})")
    if flags & 0x8:
        raise ZipError(f"{name}: data descriptor flag set on a STORED member")
    start = 30 + nlen + xlen
    if start + csize > len(range_bytes):
        raise ZipError(f"{name}: range too short for data (local extra {xlen} bytes)")
    data = memoryview(range_bytes)[start : start + csize]
    actual = zlib.crc32(data) & 0xFFFFFFFF
    if actual != crc:
        raise ZipError(f"{name}: CRC32 {actual:08x} != central directory {crc:08x}")
    tmp = out.with_name(out.name + ".part")
    tmp.write_bytes(data)
    tmp.replace(out)


def main(argv: list[str]) -> int:
    cmd = argv[1]
    if cmd == "tail-entries":
        tail = Path(argv[2]).read_bytes()
        entries = parse_tail(tail, int(argv[3]), int(argv[4]))
        lines = ["name\tmethod\tcrc32\tcompressed\tuncompressed\tlocal_header_offset"]
        lines += [f"{n}\t{m}\t{c:08x}\t{cs}\t{us}\t{o}" for n, m, c, cs, us, o in entries]
        Path(argv[5]).write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"central_directory entries={len(entries)}")
    elif cmd == "member-range":
        s, e = member_range(read_cd_tsv(Path(argv[2])), argv[3], int(argv[4]))
        print(s, e)
    elif cmd == "extract":
        extract(Path(argv[2]).read_bytes(), int(argv[3]), read_cd_tsv(Path(argv[4])), argv[5], Path(argv[6]))
        print(f"member_ok name={argv[5]}")
    else:
        raise SystemExit(f"unknown subcommand {cmd}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except ZipError as exc:
        raise SystemExit(f"FATAL: {exc}")
