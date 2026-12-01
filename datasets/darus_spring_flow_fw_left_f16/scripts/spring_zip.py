#!/usr/bin/env python3
"""Byte-range helpers for the Spring ``train_flow_FW_left.zip`` archive.

Adapted from ``datasets/apple_hypersim_normal_cam_f16/scripts/hypersim_zip.py``.
The Spring archive (47.2 GB, zip64, 4963 members) stores its .flo5 members
with deflate (method 8) instead of stored, so ``extract`` raw-inflates the
member (wbits = -15) and checks both the uncompressed size and the CRC-32 of
the inflated bytes.  This module never touches the network; download.sh does
all I/O with curl and calls the subcommands below on the fetched pieces.

Subcommands
  eocd    <tail.bin> <tail_start> <zip_size>
          -> prints "<cd_offset> <cd_size> <entries>"
  slice   <in> <start> <count> <out>
          -> writes bytes [start, start+count) of <in>
  extract <slab.bin> <member_name> <compressed_size> <uncompressed_size> <crc32> <out>
          -> validates the local header (signature, its own name, method 8,
             no encryption, sizes/CRC when present), inflates exactly
             <compressed_size> bytes that follow the local header's own name
             and extra field, checks the size and CRC-32, writes the member
"""
from __future__ import annotations

import struct
import sys
import zlib

EOCD_SIG = b"PK\x05\x06"
Z64_LOC_SIG = b"PK\x06\x07"
Z64_EOCD_SIG = b"PK\x06\x06"
CD_SIG = 0x02014B50
LFH_SIG = 0x04034B50
M32 = 0xFFFFFFFF
M16 = 0xFFFF


class ZipError(ValueError):
    pass


def parse_eocd(tail: bytes, tail_start: int, zip_size: int) -> tuple[int, int, int]:
    if tail_start + len(tail) != zip_size:
        raise ZipError(f"tail [{tail_start}, {tail_start + len(tail)}) does not end at zip size {zip_size}")
    pos = tail.rfind(EOCD_SIG)
    while pos >= 0:
        comment_len = struct.unpack_from("<H", tail, pos + 20)[0] if pos + 22 <= len(tail) else -1
        if pos + 22 + comment_len == len(tail):
            break
        pos = tail.rfind(EOCD_SIG, 0, pos)
    if pos < 0:
        raise ZipError("end of central directory record not found at end of file")
    (_sig, disk, cd_disk, n_disk, n_total, cd_size, cd_off, _clen) = struct.unpack_from("<IHHHHIIH", tail, pos)
    if disk not in (0, M16) or cd_disk not in (0, M16):
        raise ZipError("multi-disk zip archives are not supported")
    if M32 in (cd_size, cd_off) or M16 in (n_disk, n_total):
        lpos = pos - 20
        if lpos < 0 or tail[lpos:lpos + 4] != Z64_LOC_SIG:
            raise ZipError("zip64 sentinel values without a zip64 EOCD locator")
        _s, z_disk, z_off, z_ndisks = struct.unpack_from("<IIQI", tail, lpos)
        if z_disk != 0 or z_ndisks != 1:
            raise ZipError("multi-disk zip64 archives are not supported")
        rpos = z_off - tail_start
        if rpos < 0 or rpos + 56 > len(tail) or tail[rpos:rpos + 4] != Z64_EOCD_SIG:
            raise ZipError(f"zip64 EOCD record not at offset {z_off} inside the fetched tail")
        (_s, _rsize, _vm, _vn, d1, d2, n_disk, n_total, cd_size, cd_off) = struct.unpack_from("<IQHHIIQQQQ", tail, rpos)
        if d1 or d2:
            raise ZipError("multi-disk zip64 archives are not supported")
        cd_end_limit = z_off
    else:
        cd_end_limit = tail_start + pos
    if n_disk != n_total:
        raise ZipError("entry counts disagree (multi-disk archive?)")
    if cd_off + cd_size != cd_end_limit:
        raise ZipError(f"central directory [{cd_off}, {cd_off + cd_size}) does not end at {cd_end_limit}")
    return cd_off, cd_size, n_total


def iter_cd(cd: bytes):
    """Yield (name, flags, method, crc, csize, usize, local_header_offset, name_len)."""
    pos = 0
    while pos < len(cd):
        if pos + 46 > len(cd):
            raise ZipError("truncated central directory entry")
        (sig, _vm, _vn, flags, method, _t, _d, crc, csize, usize, nlen, elen, clen,
         disk, _ia, _ea, off) = struct.unpack_from("<IHHHHHHIIIHHHHHII", cd, pos)
        if sig != CD_SIG:
            raise ZipError(f"bad central directory signature at {pos}")
        name = cd[pos + 46:pos + 46 + nlen].decode("utf-8")
        extra = cd[pos + 46 + nlen:pos + 46 + nlen + elen]
        if M32 in (csize, usize, off) or disk == M16:
            fields = {}
            epos = 0
            while epos + 4 <= len(extra):
                hid, hlen = struct.unpack_from("<HH", extra, epos)
                if hid == 0x0001:
                    zpos = epos + 4
                    for key, value in (("usize", usize), ("csize", csize), ("off", off)):
                        if value == M32:
                            if zpos + 8 > epos + 4 + hlen:
                                raise ZipError(f"zip64 extra field too short for {name}")
                            fields[key] = struct.unpack_from("<Q", extra, zpos)[0]
                            zpos += 8
                epos += 4 + hlen
            usize = fields.get("usize", usize)
            csize = fields.get("csize", csize)
            off = fields.get("off", off)
            if M32 in (usize, csize, off):
                raise ZipError(f"missing zip64 extra field for {name}")
        yield name, flags, method, crc, csize, usize, off, nlen
        pos += 46 + nlen + elen + clen


def local_zip64_sizes(extra: bytes, lusize: int, lcsize: int) -> tuple[int, int]:
    epos = 0
    while epos + 4 <= len(extra):
        hid, hlen = struct.unpack_from("<HH", extra, epos)
        if hid == 0x0001:
            zpos = epos + 4
            if lusize == M32 and zpos + 8 <= epos + 4 + hlen:
                lusize = struct.unpack_from("<Q", extra, zpos)[0]
                zpos += 8
            if lcsize == M32 and zpos + 8 <= epos + 4 + hlen:
                lcsize = struct.unpack_from("<Q", extra, zpos)[0]
        epos += 4 + hlen
    return lusize, lcsize


def extract(slab: bytes, member: str, csize: int, usize: int, crc: int) -> bytes:
    if len(slab) < 30:
        raise ZipError("slab shorter than a local file header")
    (sig, _vn, flags, method, _t, _d, lcrc, lcsize, lusize, nlen, elen) = struct.unpack_from("<IHHHHHIIIHH", slab, 0)
    if sig != LFH_SIG:
        raise ZipError("local file header signature mismatch")
    name = slab[30:30 + nlen].decode("utf-8", "replace")
    if name != member:
        raise ZipError(f"local header names {name!r}, expected {member!r}")
    if method != 8 or flags & 0x0001:
        raise ZipError(f"local header method {method} flags {flags:#x} (want deflate, unencrypted)")
    extra = slab[30 + nlen:30 + nlen + elen]
    if len(extra) != elen:
        raise ZipError(f"slab truncated inside the local extra field ({elen} bytes)")
    if not flags & 0x0008:  # sizes/CRC are in the local header unless a data descriptor is used
        lusize, lcsize = local_zip64_sizes(extra, lusize, lcsize)
        if lcrc != crc:
            raise ZipError(f"local header CRC {lcrc:08x} != central directory CRC {crc:08x}")
        if lcsize != csize or lusize != usize:
            raise ZipError(f"local header sizes {lcsize}/{lusize} != central directory {csize}/{usize}")
    start = 30 + nlen + elen
    comp = slab[start:start + csize]
    if len(comp) != csize:
        raise ZipError(f"slab holds {len(comp)} compressed bytes, need {csize} (local extra length {elen})")
    dec = zlib.decompressobj(-15)
    data = dec.decompress(comp, usize + 1)
    if dec.unconsumed_tail or not dec.eof or dec.unused_data:
        raise ZipError("deflate stream does not end exactly at the member's compressed size")
    if len(data) != usize:
        raise ZipError(f"inflated {len(data)} bytes, central directory says {usize}")
    actual = zlib.crc32(data) & M32
    if actual != crc:
        raise ZipError(f"member CRC-32 {actual:08x} != {crc:08x}")
    return data


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    cmd = argv[1]
    try:
        if cmd == "eocd" and len(argv) == 5:
            with open(argv[2], "rb") as handle:
                tail = handle.read()
            print(*parse_eocd(tail, int(argv[3]), int(argv[4])))
        elif cmd == "slice" and len(argv) == 6:
            with open(argv[2], "rb") as handle:
                blob = handle.read()
            start, count = int(argv[3]), int(argv[4])
            if start < 0 or start + count > len(blob):
                raise ZipError(f"slice [{start}, {start + count}) outside {len(blob)}-byte file")
            with open(argv[5], "wb") as handle:
                handle.write(blob[start:start + count])
        elif cmd == "extract" and len(argv) == 8:
            with open(argv[2], "rb") as handle:
                slab = handle.read()
            data = extract(slab, argv[3], int(argv[4]), int(argv[5]), int(argv[6], 16))
            with open(argv[7], "wb") as handle:
                handle.write(data)
        else:
            print(__doc__, file=sys.stderr)
            return 2
    except ZipError as exc:
        print(f"zip error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
