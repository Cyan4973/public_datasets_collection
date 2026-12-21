"""Reader A: central-directory-driven access to the imagesTr prefix of the
pwh8tph424 v3 zip (pure stdlib).

The download keeps two byte ranges of the upstream zip:
  * prefix.bin = bytes [0, prefix_len)   (all imagesTr local entries)
  * cd_tail.bin = bytes [cd_offset, zip_size)  (central directory + EOCD)
The zip writer used general-purpose flag bit 3 (data descriptors), so local
headers carry zero sizes; sizes and CRC32 come from the central directory.
"""
from __future__ import annotations

import struct
import zlib

CDH = struct.Struct("<IHHHHHHIIIHHHHHII")   # central directory file header (46 B)
LFH = struct.Struct("<IHHHHHIIIHH")         # local file header (30 B)
EOCD = struct.Struct("<IHHHHIIH")           # end of central directory (22 B)


class ZipFormatError(ValueError):
    pass


def parse_cd_tail(tail: bytes, zip_size: int, cd_offset: int, cd_size: int, entries: int) -> list[dict]:
    """Parse the CD+EOCD tail; check it against the pinned geometry."""
    if len(tail) != zip_size - cd_offset:
        raise ZipFormatError(f"tail length {len(tail)} != {zip_size - cd_offset}")
    if len(tail) < EOCD.size:
        raise ZipFormatError("tail too short")
    e = tail[-EOCD.size:]
    sig, disk, cd_disk, n_disk, n_total, size, off, comment_len = EOCD.unpack(e)
    if sig != 0x06054B50 or comment_len != 0:
        raise ZipFormatError("EOCD not at end of tail (or zip comment present)")
    if (disk, cd_disk, n_disk, n_total, size, off) != (0, 0, entries, entries, cd_size, cd_offset):
        raise ZipFormatError(f"EOCD geometry {(disk, cd_disk, n_disk, n_total, size, off)} differs from pins")
    if cd_size + EOCD.size != len(tail):
        raise ZipFormatError("CD size does not fill the tail")
    out = []
    p = 0
    for _ in range(entries):
        if p + CDH.size > cd_size:
            raise ZipFormatError("central directory truncated")
        (sig, _vmade, _vneed, flags, method, _mt, _md, crc, csize, usize,
         fnl, exl, cml, disk_start, _ia, _ea, lho) = CDH.unpack_from(tail, p)
        if sig != 0x02014B50:
            raise ZipFormatError(f"bad CD signature at {p}")
        if disk_start != 0 or 0xFFFFFFFF in (csize, usize, lho):
            raise ZipFormatError("zip64 / multi-disk entries are not expected")
        name = tail[p + CDH.size:p + CDH.size + fnl].decode("utf-8")
        out.append({"name": name, "flags": flags, "method": method, "crc32": crc,
                    "csize": csize, "usize": usize, "offset": lho})
        p += CDH.size + fnl + exl + cml
    if p != cd_size:
        raise ZipFormatError(f"central directory length {p} != {cd_size}")
    return out


def read_member(prefix: bytes | memoryview, entry: dict) -> bytes:
    """Inflate one member from the prefix using CD sizes; verify local header,
    data descriptor, length and CRC32."""
    off = entry["offset"]
    if off + LFH.size > len(prefix):
        raise ZipFormatError(f"{entry['name']}: local header beyond prefix")
    (sig, _ver, flags, method, _mt, _md, crc0, cs0, us0, fnl, exl) = LFH.unpack_from(prefix, off)
    if sig != 0x04034B50:
        raise ZipFormatError(f"{entry['name']}: bad local header signature")
    name = bytes(prefix[off + LFH.size:off + LFH.size + fnl]).decode("utf-8")
    if name != entry["name"] or method != entry["method"] or flags != entry["flags"]:
        raise ZipFormatError(f"{entry['name']}: local header disagrees with CD")
    if method != 8:
        raise ZipFormatError(f"{entry['name']}: method {method} is not deflate")
    start = off + LFH.size + fnl + exl
    end = start + entry["csize"]
    if end > len(prefix):
        raise ZipFormatError(f"{entry['name']}: data beyond prefix")
    d = zlib.decompressobj(-15)
    data = d.decompress(bytes(prefix[start:end])) + d.flush()
    if not d.eof or d.unused_data:
        raise ZipFormatError(f"{entry['name']}: deflate stream does not end exactly at csize")
    if len(data) != entry["usize"] or zlib.crc32(data) != entry["crc32"]:
        raise ZipFormatError(f"{entry['name']}: size/CRC32 mismatch")
    if flags & 0x08:
        dd = bytes(prefix[end:end + 16])
        if len(dd) != 16 or struct.unpack("<IIII", dd) != (0x08074B50, entry["crc32"], entry["csize"], entry["usize"]):
            raise ZipFormatError(f"{entry['name']}: data descriptor mismatch")
    elif (crc0, cs0, us0) != (entry["crc32"], entry["csize"], entry["usize"]):
        raise ZipFormatError(f"{entry['name']}: local sizes disagree with CD")
    return data


def member_end(entry: dict, prefix: bytes | memoryview) -> int:
    """Offset just past the member (including its data descriptor)."""
    off = entry["offset"]
    fnl, exl = struct.unpack_from("<HH", prefix, off + 26)
    end = off + LFH.size + fnl + exl + entry["csize"]
    return end + (16 if entry["flags"] & 0x08 else 0)
