#!/usr/bin/env python3
"""Pure-stdlib helpers for reading single members out of the AURA daily
``*.pvol.zip`` archives through HTTP byte ranges.

- ``parse_central_directory(tail, zip_size)``: locate the end-of-central-
  directory record in the last bytes of a zip and return the central
  directory entries (name, method, flags, crc32, compressed size,
  uncompressed size, local-header offset). ZIP64 archives are rejected (the
  AURA archives are < 4 GiB and use classic records).
- ``parse_local_header(blob)``: decode the 30-byte local file header (plus
  name and extra field) at the start of a byte range.
- ``inflate_entry(blob, expect)``: given the bytes of one member starting at
  its local header, check the header against the pinned central-directory
  values, raw-inflate (zlib wbits -15) the deflate stream and verify the
  uncompressed size and CRC32.
"""
from __future__ import annotations

import struct
import zlib

EOCD_SIG = b"PK\x05\x06"
ZIP64_LOCATOR_SIG = b"PK\x06\x07"
CDIR_SIG = 0x02014B50
LOCAL_SIG = 0x04034B50


class ZipEntryError(ValueError):
    pass


def parse_central_directory(tail: bytes, zip_size: int) -> list[dict]:
    i = tail.rfind(EOCD_SIG)
    if i < 0 or len(tail) - i < 22:
        raise ZipEntryError("end-of-central-directory record not found in tail")
    (_sig, disk, cd_disk, n_disk, n_total, cd_size, cd_off, comment_len) = struct.unpack_from(
        "<IHHHHIIH", tail, i)
    if i + 22 + comment_len != len(tail):
        raise ZipEntryError("EOCD comment length does not reach the end of the archive")
    if 0xFFFFFFFF in (cd_size, cd_off) or 0xFFFF in (n_disk, n_total) or tail.rfind(ZIP64_LOCATOR_SIG, 0, i) >= 0:
        raise ZipEntryError("ZIP64 archive: not supported")
    if disk != 0 or cd_disk != 0 or n_disk != n_total:
        raise ZipEntryError("multi-disk archive: not supported")
    tail_start = zip_size - len(tail)
    if cd_off + cd_size != tail_start + i:
        raise ZipEntryError(f"central directory {cd_off}+{cd_size} does not end at EOCD {tail_start + i}")
    p = cd_off - tail_start
    if p < 0:
        raise ZipEntryError(f"central directory starts {-p} bytes before the fetched tail")
    out = []
    for _ in range(n_total):
        if p + 46 > len(tail):
            raise ZipEntryError("central directory truncated")
        f = struct.unpack_from("<IHHHHHHIIIHHHHHII", tail, p)
        if f[0] != CDIR_SIG:
            raise ZipEntryError(f"bad central directory signature at {tail_start + p}")
        flags, method, crc, csize, usize = f[3], f[4], f[7], f[8], f[9]
        nlen, elen, clen, lho = f[10], f[11], f[12], f[16]
        if 0xFFFFFFFF in (csize, usize, lho):
            raise ZipEntryError("ZIP64 entry: not supported")
        name = tail[p + 46:p + 46 + nlen].decode("utf-8")
        out.append({"name": name, "method": method, "flags": flags, "crc32": crc,
                    "compressed_size": csize, "uncompressed_size": usize, "header_offset": lho})
        p += 46 + nlen + elen + clen
    if p != i:
        raise ZipEntryError("central directory size does not match its entries")
    return out


def parse_local_header(blob: bytes) -> dict:
    if len(blob) < 30:
        raise ZipEntryError("local header truncated")
    sig, _ver, flags, method, _t, _d, crc, csize, usize, nlen, elen = struct.unpack_from(
        "<IHHHHHIIIHH", blob, 0)
    if sig != LOCAL_SIG:
        raise ZipEntryError("bad local file header signature")
    if len(blob) < 30 + nlen + elen:
        raise ZipEntryError("local header name/extra truncated")
    return {"name": blob[30:30 + nlen].decode("utf-8"), "flags": flags, "method": method,
            "crc32": crc, "compressed_size": csize, "uncompressed_size": usize,
            "data_offset": 30 + nlen + elen}


def inflate_entry(blob: bytes, name: str, data_rel: int, csize: int, usize: int, crc: int) -> bytes:
    """blob starts at the member's local header; data_rel is the pinned offset
    of the deflate stream relative to the local header."""
    h = parse_local_header(blob)
    if h["name"] != name:
        raise ZipEntryError(f"local header names {h['name']!r}, expected {name!r}")
    if h["method"] != 8:
        raise ZipEntryError(f"{name}: compression method {h['method']} is not deflate")
    if h["flags"] & 0x0009:
        raise ZipEntryError(f"{name}: encrypted or data-descriptor entry (flags {h['flags']:#x})")
    if (h["crc32"], h["compressed_size"], h["uncompressed_size"]) != (crc, csize, usize):
        raise ZipEntryError(f"{name}: local header crc/sizes differ from the pinned central directory")
    if h["data_offset"] != data_rel:
        raise ZipEntryError(f"{name}: data offset {h['data_offset']} != pinned {data_rel}")
    if len(blob) != data_rel + csize:
        raise ZipEntryError(f"{name}: entry blob is {len(blob)} bytes, expected {data_rel + csize}")
    dec = zlib.decompressobj(-15)
    raw = dec.decompress(blob[data_rel:data_rel + csize], usize + 1)
    if not dec.eof or dec.unconsumed_tail or dec.unused_data or len(raw) != usize:
        raise ZipEntryError(f"{name}: deflate stream does not inflate to exactly {usize} bytes")
    if zlib.crc32(raw) != crc:
        raise ZipEntryError(f"{name}: CRC32 mismatch")
    return raw
