#!/usr/bin/env python3
"""Dependency-free ZIP helpers for the TDHA mains-current recipe.

The ScienceDB deposit ships each appliance setting as one large ZIP archive
(31 MB - 4.65 GB) of session CSVs.  The recipe never downloads a whole
archive.  It fetches the archive tail and parses the end-of-central-directory
record (classic or ZIP64) and the central directory, including the ZIP64
extended-information extra field (header id 0x0001).  Then it range-GETs
each session CSV's local header plus a fixed-length leading slice of its
DEFLATE stream.

Network I/O is done by curl in the shell scripts; Python only parses files.
"""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass

EOCD_SIG = b"PK\x05\x06"
ZIP64_LOCATOR_SIG = b"PK\x06\x07"
ZIP64_EOCD_SIG = b"PK\x06\x06"
CD_SIG = b"PK\x01\x02"
LOCAL_SIG = b"PK\x03\x04"


class ZipFormatError(ValueError):
    pass


@dataclass(frozen=True)
class CentralDirectoryLocation:
    cd_offset: int
    cd_size: int
    entries: int
    zip64: bool


@dataclass(frozen=True)
class Member:
    name: str
    flags: int
    method: int
    crc32: int
    compressed_size: int
    uncompressed_size: int
    local_header_offset: int


def parse_final_http_status(headers_text: str) -> tuple[int, tuple[int, int, int] | None]:
    """Return (status, (start, end, total)) of the last response in a curl -D dump."""
    responses = re.split(r"(?=^HTTP/)", headers_text, flags=re.MULTILINE)
    final = ""
    for part in reversed(responses):
        if part.strip() and not re.match(r"HTTP/\S+\s+200 Connection established", part):
            final = part
            break
    status_match = re.search(r"^HTTP/\S+\s+(\d+)", final, flags=re.MULTILINE)
    status = int(status_match.group(1)) if status_match else 0
    range_match = re.search(
        r"^Content-Range:\s*bytes\s+(\d+)-(\d+)/(\d+)\s*$",
        final,
        flags=re.IGNORECASE | re.MULTILINE,
    )
    content_range = tuple(int(x) for x in range_match.groups()) if range_match else None
    return status, content_range  # type: ignore[return-value]


def locate_central_directory(tail: bytes, tail_start: int, archive_size: int) -> CentralDirectoryLocation:
    """Find the central directory from an archive tail (classic or ZIP64)."""
    if tail_start + len(tail) != archive_size:
        raise ZipFormatError("tail does not end at the archive boundary")
    eocd_rel = tail.rfind(EOCD_SIG)
    while eocd_rel >= 0:
        if eocd_rel + 22 <= len(tail):
            comment_len = struct.unpack_from("<H", tail, eocd_rel + 20)[0]
            if eocd_rel + 22 + comment_len == len(tail):
                break
        eocd_rel = tail.rfind(EOCD_SIG, 0, eocd_rel)
    if eocd_rel < 0:
        raise ZipFormatError("classic EOCD record not found in tail")
    (_, disk, cd_disk, disk_entries, total_entries, cd_size, cd_offset, _c) = struct.unpack_from(
        "<4s4H2IH", tail, eocd_rel
    )
    eocd_abs = tail_start + eocd_rel
    needs_zip64 = 0xFFFF in (disk, cd_disk, disk_entries, total_entries) or 0xFFFFFFFF in (cd_size, cd_offset)
    locator_rel = eocd_rel - 20
    has_locator = locator_rel >= 0 and tail[locator_rel : locator_rel + 4] == ZIP64_LOCATOR_SIG
    if has_locator:
        _, loc_disk, z64_eocd_abs, total_disks = struct.unpack_from("<4sIQI", tail, locator_rel)
        if loc_disk != 0 or total_disks != 1:
            raise ZipFormatError("multi-disk ZIP64 archive is unsupported")
        z64_rel = z64_eocd_abs - tail_start
        if z64_rel < 0 or z64_rel + 56 > locator_rel:
            raise ZipFormatError("ZIP64 EOCD record lies outside the fetched tail")
        if tail[z64_rel : z64_rel + 4] != ZIP64_EOCD_SIG:
            raise ZipFormatError("bad ZIP64 EOCD record signature")
        (_, record_size, _m, _n, z_disk, z_cd_disk, z_disk_entries, z_total, z_cd_size, z_cd_offset) = (
            struct.unpack_from("<4sQ2H2I4Q", tail, z64_rel)
        )
        if z_disk != 0 or z_cd_disk != 0 or z_disk_entries != z_total:
            raise ZipFormatError("multi-disk ZIP64 archive is unsupported")
        if z64_rel + 12 + record_size != locator_rel:
            raise ZipFormatError("ZIP64 EOCD record is not contiguous with its locator")
        if total_entries != 0xFFFF and total_entries != z_total:
            raise ZipFormatError("classic and ZIP64 entry counts disagree")
        if cd_size != 0xFFFFFFFF and cd_size != z_cd_size:
            raise ZipFormatError("classic and ZIP64 central-directory sizes disagree")
        if cd_offset != 0xFFFFFFFF and cd_offset != z_cd_offset:
            raise ZipFormatError("classic and ZIP64 central-directory offsets disagree")
        if z_cd_offset + z_cd_size != z64_eocd_abs:
            raise ZipFormatError("ZIP64 central directory is not contiguous with the ZIP64 EOCD record")
        return CentralDirectoryLocation(z_cd_offset, z_cd_size, z_total, True)
    if needs_zip64:
        raise ZipFormatError("EOCD is saturated but no ZIP64 locator is present")
    if disk != 0 or cd_disk != 0 or disk_entries != total_entries:
        raise ZipFormatError("multi-disk ZIP archive is unsupported")
    if cd_offset + cd_size != eocd_abs:
        raise ZipFormatError("central directory is not contiguous with the EOCD")
    return CentralDirectoryLocation(cd_offset, cd_size, total_entries, False)


def _zip64_extra(extra: bytes, usize: int, csize: int, lho: int, disk: int) -> tuple[int, int, int, int]:
    pos = 0
    while pos + 4 <= len(extra):
        header_id, data_len = struct.unpack_from("<HH", extra, pos)
        body = extra[pos + 4 : pos + 4 + data_len]
        if len(body) != data_len:
            raise ZipFormatError("truncated extra field")
        if header_id == 0x0001:
            cursor = 0
            values = []
            for value, width, saturated in (
                (usize, 8, 0xFFFFFFFF),
                (csize, 8, 0xFFFFFFFF),
                (lho, 8, 0xFFFFFFFF),
                (disk, 4, 0xFFFF),
            ):
                if value == saturated:
                    if cursor + width > len(body):
                        raise ZipFormatError("ZIP64 extra field is too short")
                    value = int.from_bytes(body[cursor : cursor + width], "little")
                    cursor += width
                values.append(value)
            return values[0], values[1], values[2], values[3]
        pos += 4 + data_len
    if 0xFFFFFFFF in (usize, csize, lho) or disk == 0xFFFF:
        raise ZipFormatError("saturated central-directory field without ZIP64 extra field")
    return usize, csize, lho, disk


def parse_central_directory(cd: bytes, expected_entries: int) -> list[Member]:
    members: list[Member] = []
    pos = 0
    while pos < len(cd):
        if cd[pos : pos + 4] != CD_SIG or pos + 46 > len(cd):
            raise ZipFormatError(f"bad central-directory header at relative offset {pos}")
        fields = struct.unpack_from("<4s6H3I5H2I", cd, pos)
        flags, method = fields[3], fields[4]
        crc, csize, usize = fields[7], fields[8], fields[9]
        name_len, extra_len, comment_len, disk = fields[10], fields[11], fields[12], fields[13]
        lho = fields[16]
        var_start = pos + 46
        var_end = var_start + name_len + extra_len + comment_len
        if var_end > len(cd):
            raise ZipFormatError("central-directory variable fields overrun the directory")
        name_bytes = cd[var_start : var_start + name_len]
        name = name_bytes.decode("utf-8" if flags & 0x800 else "cp437")
        extra = cd[var_start + name_len : var_start + name_len + extra_len]
        usize, csize, lho, disk = _zip64_extra(extra, usize, csize, lho, disk)
        if disk != 0:
            raise ZipFormatError(f"member {name!r} starts on another disk")
        members.append(Member(name, flags, method, crc, csize, usize, lho))
        pos = var_end
    if len(members) != expected_entries:
        raise ZipFormatError(f"central directory holds {len(members)} entries, EOCD declares {expected_entries}")
    return members


def local_data_offset(payload: bytes, member_name: str, member_method: int) -> int:
    """Validate a local file header at payload[0] and return the data offset.

    The local header's own name and extra lengths are used: they can differ
    from the central directory's (ZIP64 local extras, for instance).
    """
    if len(payload) < 30 or payload[:4] != LOCAL_SIG:
        raise ZipFormatError(f"{member_name}: missing local file header signature")
    (_, _version, flags, method, _t, _d, _crc, _cs, _us, name_len, extra_len) = struct.unpack_from(
        "<4s5H3I2H", payload, 0
    )
    if 30 + name_len + extra_len > len(payload):
        raise ZipFormatError(f"{member_name}: local header overruns the fetched range")
    name = payload[30 : 30 + name_len].decode("utf-8" if flags & 0x800 else "cp437")
    if name != member_name:
        raise ZipFormatError(f"local header name {name!r} != central directory name {member_name!r}")
    if flags & 0x1:
        raise ZipFormatError(f"{member_name}: encrypted member")
    if method != member_method or method != 8:
        raise ZipFormatError(f"{member_name}: compression method {method} (central {member_method}); need 8 (deflate)")
    return 30 + name_len + extra_len
