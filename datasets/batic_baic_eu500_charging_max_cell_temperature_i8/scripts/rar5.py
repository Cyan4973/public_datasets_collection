#!/usr/bin/env python3
"""Pure-stdlib RAR5 block-header reader (no decompression).

Walks the RAR 5.0 block chain (signature, main header, file headers, end of
archive), checks every header CRC32, and returns the file entries with their
name, unpacked size, data CRC32, compression info and packed data size. Used
by download.sh to reject anything that is not the expected single-member
archive, and by build/verify to check the CRC32 and size of the CSV that
bsdtar extracted.

Usage as a script:
    rar5.py <archive.rar>                    # print entries as TSV
    rar5.py <archive.rar> <name> <size> <crc32hex>   # assert exactly this one entry
"""
from __future__ import annotations

import sys
import zlib

SIGNATURE = b"Rar!\x1a\x07\x01\x00"


class Rar5Error(ValueError):
    pass


def _vint(buf: bytes, pos: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while True:
        if pos >= len(buf):
            raise Rar5Error("truncated vint")
        byte = buf[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7
        if shift > 63:
            raise Rar5Error("vint too long")


def read_entries(path: str) -> list[dict]:
    entries: list[dict] = []
    with open(path, "rb") as f:
        if f.read(8) != SIGNATURE:
            raise Rar5Error("not a RAR5 archive (signature mismatch)")
        saw_main = saw_end = False
        while True:
            head = f.read(4)
            if not head:
                break
            if len(head) < 4:
                raise Rar5Error("truncated header CRC")
            crc = int.from_bytes(head, "little")
            # header size vint: at most 3 bytes per the spec, read 3 and rewind
            start = f.tell()
            probe = f.read(3)
            size, used = _vint(probe, 0)
            if size <= 0 or size > 2 * 1024 * 1024:
                raise Rar5Error(f"implausible header size {size}")
            f.seek(start + used)
            body = f.read(size)
            if len(body) != size:
                raise Rar5Error("truncated header body")
            if zlib.crc32(probe[:used] + body) != crc:
                raise Rar5Error("header CRC32 mismatch")
            htype, p = _vint(body, 0)
            hflags, p = _vint(body, p)
            extra_size = data_size = 0
            if hflags & 0x01:
                extra_size, p = _vint(body, p)
            if hflags & 0x02:
                data_size, p = _vint(body, p)
            if htype == 1:
                if saw_main:
                    raise Rar5Error("duplicate main header")
                saw_main = True
                aflags, p = _vint(body, p)
                if aflags & 0x01:
                    raise Rar5Error("multi-volume archive")
                if aflags & 0x04:
                    raise Rar5Error("solid archive")
            elif htype == 4:
                raise Rar5Error("encrypted archive header")
            elif htype in (2, 3):
                fflags, p = _vint(body, p)
                unpacked, p = _vint(body, p)
                _attrs, p = _vint(body, p)
                if fflags & 0x02:
                    p += 4
                data_crc = None
                if fflags & 0x04:
                    data_crc = int.from_bytes(body[p:p + 4], "little")
                    p += 4
                comp_info, p = _vint(body, p)
                _host, p = _vint(body, p)
                name_len, p = _vint(body, p)
                name = body[p:p + name_len].decode("utf-8")
                p += name_len
                if htype == 2:
                    if extra_size:
                        extra = body[size - extra_size:]  # the extra area ends the header
                        # Record type 1 = file encryption; reject.
                        q = 0
                        while q < len(extra):
                            rsize, q2 = _vint(extra, q)
                            rtype, _ = _vint(extra, q2)
                            if rtype == 1:
                                raise Rar5Error(f"encrypted file entry {name}")
                            q = q2 + rsize
                    entries.append({
                        "name": name,
                        "unpacked_size": unpacked,
                        "crc32": data_crc,
                        "comp_info": comp_info,
                        "method": (comp_info >> 7) & 0x07,
                        "solid_flag": bool(comp_info & 0x40),
                        "is_dir": bool(fflags & 0x01),
                        "data_size": data_size,
                        "split": bool(hflags & 0x18),
                    })
            elif htype == 5:
                saw_end = True
            f.seek(data_size, 1)
            if saw_end:
                break
        if not saw_main:
            raise Rar5Error("no main archive header")
        if not saw_end:
            raise Rar5Error("no end-of-archive header (truncated archive)")
        here = f.tell()
        f.seek(0, 2)
        if f.tell() < here:
            raise Rar5Error("data area runs past end of file")
    return entries


def file_crc32(path: str) -> tuple[int, int]:
    crc = 0
    n = 0
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            crc = zlib.crc32(block, crc)
            n += len(block)
    return crc, n


def expect_single(path: str, name: str, size: int, crc: int) -> dict:
    entries = read_entries(path)
    if len(entries) != 1:
        raise Rar5Error(f"{path}: {len(entries)} file entries, want 1")
    e = entries[0]
    if e["name"] != name or e["unpacked_size"] != size or e["crc32"] != crc:
        raise Rar5Error(f"{path}: entry {e['name']!r} size={e['unpacked_size']} crc={e['crc32']} want {name!r} {size} {crc:08x}")
    if e["is_dir"] or e["split"] or e["solid_flag"]:
        raise Rar5Error(f"{path}: unexpected entry flags {e}")
    return e


def main(argv: list[str]) -> int:
    if len(argv) == 2:
        for e in read_entries(argv[1]):
            print(f"{e['name']}\t{e['unpacked_size']}\t{e['crc32']:08x}\t{e['method']}\t{e['data_size']}")
        return 0
    if len(argv) == 5:
        expect_single(argv[1], argv[2], int(argv[3]), int(argv[4], 16))
        print(f"rar5 ok {argv[1]} {argv[2]} {argv[3]} {argv[4]}")
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except (Rar5Error, OSError, UnicodeDecodeError) as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        sys.exit(1)
