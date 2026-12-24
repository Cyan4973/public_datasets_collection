#!/usr/bin/env python3
"""Zip-member span handling for the FCC ULS weekly l_LMpriv.zip and l_micro.zip (pure stdlib).

download.sh fetches only the tail of the zip (EOCD + central directory) and
the byte spans of the members it needs. This module:

  plan      parse the tail, write a JSON plan with every member's local-header
            offset, span end (next local header or the central directory),
            sizes, CRC32, method and flags. zip64 records and extra fields are
            honoured, never assumed absent.
  validate  check a fetched member span: PK\\x03\\x04 signature, member name,
            method 8 (deflate) or 0, no encryption, data offset computed from
            the LOCAL header's own name and extra lengths, stream-inflate,
            CRC32 and uncompressed size against the central directory, line
            count against the archive's own 'counts' member, and the
            pipe-delimited field count of every line.

The build imports iter_member_lines() from here; verify.sh uses its own
independent inflater.
"""
from __future__ import annotations

import json
import struct
import sys
import zlib
from pathlib import Path

EOCD_SIG = b"PK\x05\x06"
Z64_LOC_SIG = b"PK\x06\x07"
Z64_EOCD_SIG = b"PK\x06\x06"
CDH_SIG = b"PK\x01\x02"
LFH_SIG = b"PK\x03\x04"
U32_FFFF = 0xFFFFFFFF


def parse_tail(tail: bytes, total_size: int) -> dict:
    base = total_size - len(tail)
    if base < 0:
        raise SystemExit(f"tail ({len(tail)} B) larger than the archive ({total_size} B)")
    i = tail.rfind(EOCD_SIG)
    if i < 0 or len(tail) - i < 22:
        raise SystemExit("no end-of-central-directory record in the fetched tail")
    _, disk, cd_disk, n_disk, n_total, cd_size, cd_off, comment_len = struct.unpack("<IHHHHIIH", tail[i:i + 22])
    if i + 22 + comment_len != len(tail):
        raise SystemExit(f"EOCD comment length {comment_len} does not reach the end of the file")
    if disk != 0 or cd_disk != 0 or n_disk != n_total:
        raise SystemExit("multi-disk zip archives are not supported")
    zip64 = False
    if n_total == 0xFFFF or cd_size == U32_FFFF or cd_off == U32_FFFF:
        j = tail.rfind(Z64_LOC_SIG, 0, i)
        if j < 0:
            raise SystemExit("EOCD has zip64 markers but no zip64 locator")
        _, _, z64_eocd_off, _ = struct.unpack("<IIQI", tail[j:j + 20])
        k = z64_eocd_off - base
        if k < 0 or tail[k:k + 4] != Z64_EOCD_SIG:
            raise SystemExit("zip64 EOCD record is outside the fetched tail")
        (_, _, _, _, _, _, _, n_total, cd_size, cd_off) = struct.unpack("<IQHHIIQQQQ", tail[k:k + 56])
        zip64 = True
    p = cd_off - base
    if p < 0:
        raise SystemExit(f"central directory at {cd_off} starts before the fetched tail (base {base}); fetch a larger tail")
    if cd_off + cd_size > total_size:
        raise SystemExit("central directory runs past the end of the archive")
    members = {}
    for _ in range(n_total):
        if tail[p:p + 4] != CDH_SIG:
            raise SystemExit(f"bad central directory header signature at tail offset {p}")
        (_, _, _, flags, method, _, _, crc, csize, usize, n, m, c, _, _, _, lho) = struct.unpack(
            "<IHHHHHHIIIHHHHHII", tail[p:p + 46])
        name = tail[p + 46:p + 46 + n].decode("cp437")
        extra = tail[p + 46 + n:p + 46 + n + m]
        has_z64_extra = False
        q = 0
        while q + 4 <= len(extra):
            hid, hlen = struct.unpack("<HH", extra[q:q + 4])
            body = extra[q + 4:q + 4 + hlen]
            if hid == 0x0001:
                has_z64_extra = True
                r = 0
                if usize == U32_FFFF:
                    usize = struct.unpack("<Q", body[r:r + 8])[0]; r += 8
                if csize == U32_FFFF:
                    csize = struct.unpack("<Q", body[r:r + 8])[0]; r += 8
                if lho == U32_FFFF:
                    lho = struct.unpack("<Q", body[r:r + 8])[0]; r += 8
            q += 4 + hlen
        if U32_FFFF in (usize, csize, lho):
            raise SystemExit(f"{name}: zip64 marker without a zip64 extra field")
        if name in members:
            raise SystemExit(f"duplicate member name {name}")
        members[name] = {"name": name, "flags": flags, "method": method, "crc32": crc,
                         "compressed_size": csize, "uncompressed_size": usize,
                         "local_header_offset": lho, "zip64_extra": has_z64_extra}
        p += 46 + n + m + c
    # Each member's span ends where the next local header (or the central
    # directory) begins; this covers the local header, the data and any data
    # descriptor whatever the local extra-field length is.
    starts = sorted(v["local_header_offset"] for v in members.values()) + [cd_off]
    for v in members.values():
        lho = v["local_header_offset"]
        nxt = min(s for s in starts if s > lho)
        v["span_start"] = lho
        v["span_end_exclusive"] = nxt
        if nxt - lho < 30 + v["compressed_size"]:
            raise SystemExit(f"{v['name']}: span {nxt - lho} B smaller than header + compressed data")
    return {"archive_size": total_size, "entries": n_total, "central_directory_offset": cd_off,
            "central_directory_size": cd_size, "zip64": zip64, "members": members}


def member_data_offset(span: bytes, member: dict) -> int:
    if span[:4] != LFH_SIG:
        raise SystemExit(f"{member['name']}: span does not start with a PK\\x03\\x04 local header")
    (_, _, flags, method, _, _, _, _, _, n, m) = struct.unpack("<IHHHHHIIIHH", span[:30])
    name = span[30:30 + n].decode("cp437")
    if name != member["name"]:
        raise SystemExit(f"local header names {name!r}, expected {member['name']!r}")
    if flags & 0x1:
        raise SystemExit(f"{name}: encrypted member")
    if method != member["method"] or method not in (0, 8):
        raise SystemExit(f"{name}: method {method} (central directory {member['method']}); only stored/deflate supported")
    return 30 + n + m


def iter_member_chunks(span_path: Path, member: dict, chunk: int = 1 << 20):
    """Yield the inflated bytes of a member span, then check CRC32 and size."""
    with span_path.open("rb") as fh:
        head = fh.read(30 + 65535 + 65535)
        off = member_data_offset(head, member)
        fh.seek(off)
        remaining = member["compressed_size"]
        d = zlib.decompressobj(-15) if member["method"] == 8 else None
        crc = 0
        total = 0
        while remaining:
            raw = fh.read(min(chunk, remaining))
            if not raw:
                raise SystemExit(f"{member['name']}: span truncated ({remaining} compressed bytes missing)")
            remaining -= len(raw)
            out = d.decompress(raw) if d else raw
            if out:
                crc = zlib.crc32(out, crc)
                total += len(out)
                yield out
        if d:
            out = d.flush()
            if out:
                crc = zlib.crc32(out, crc)
                total += len(out)
                yield out
            if not d.eof:
                raise SystemExit(f"{member['name']}: deflate stream did not terminate")
    if crc != member["crc32"]:
        raise SystemExit(f"{member['name']}: CRC32 {crc:08x} != central directory {member['crc32']:08x}")
    if total != member["uncompressed_size"]:
        raise SystemExit(f"{member['name']}: inflated {total} B != central directory {member['uncompressed_size']} B")


def iter_member_lines(span_path: Path, member: dict):
    """Yield each line (bytes, without the trailing LF/CRLF). A final line without LF is yielded too."""
    rest = b""
    for out in iter_member_chunks(span_path, member):
        buf = rest + out
        lines = buf.split(b"\n")
        rest = lines.pop()
        for line in lines:
            yield line[:-1] if line.endswith(b"\r") else line
    if rest:
        yield rest[:-1] if rest.endswith(b"\r") else rest


def parse_counts(text: str) -> dict[str, int]:
    """The archive's 'counts' member: 'File Creation Date: ...' then 'wc -l' lines '<n> <path>'."""
    counts = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0].isdigit():
            counts[parts[1].rsplit("/", 1)[-1]] = int(parts[0])
    return counts


def cmd_plan(argv: list[str]) -> None:
    tail_path, total_size, out_path = argv
    plan = parse_tail(Path(tail_path).read_bytes(), int(total_size))
    Path(out_path).write_text(json.dumps(plan, indent=1, sort_keys=True) + "\n")
    for name in ("counts", "FR.dat", "HD.dat"):
        if name not in plan["members"]:
            raise SystemExit(f"archive has no {name} member")
        v = plan["members"][name]
        print(f"plan member={name} span={v['span_start']}-{v['span_end_exclusive'] - 1} "
              f"compressed={v['compressed_size']} uncompressed={v['uncompressed_size']} crc32={v['crc32']:08x} "
              f"zip64_extra={v['zip64_extra']}")
    print(f"plan entries={plan['entries']} cd_offset={plan['central_directory_offset']} zip64={plan['zip64']}")


def cmd_validate(argv: list[str]) -> None:
    """validate PLAN SPAN NAME [FIELDS COUNTS_SPAN]"""
    plan = json.loads(Path(argv[0]).read_text())
    span = Path(argv[1])
    name = argv[2]
    member = plan["members"][name]
    want = member["span_end_exclusive"] - member["span_start"]
    if span.stat().st_size != want:
        raise SystemExit(f"{span}: {span.stat().st_size} B, expected span of {want} B")
    if len(argv) == 3:
        text = b"".join(iter_member_chunks(span, member)).decode("ascii")
        print(f"valid member={name} crc32={member['crc32']:08x} bytes={member['uncompressed_size']}")
        return
    fields = int(argv[3])
    cplan = plan["members"]["counts"]
    counts = parse_counts(b"".join(iter_member_chunks(Path(argv[4]), cplan)).decode("ascii"))
    if name not in counts:
        raise SystemExit(f"counts member has no line count for {name}")
    n = 0
    bad = 0
    first_bad = None
    rtype = name.split(".")[0].encode()
    for line in iter_member_lines(span, member):
        n += 1
        f = line.split(b"|")
        if len(f) != fields or f[0] != rtype:
            bad += 1
            if first_bad is None:
                first_bad = (n, len(f), line[:120])
    if n != counts[name]:
        raise SystemExit(f"{name}: {n} lines, the archive's counts member says {counts[name]}")
    if n == 0:
        raise SystemExit(f"{name}: empty")
    # A handful of ragged lines would be dropped and counted by the build; a
    # large number means the schema changed.
    if bad > max(100, n // 10000):
        raise SystemExit(f"{name}: {bad} of {n} lines do not have {fields} fields / record type {rtype!r}; first {first_bad}")
    print(f"valid member={name} lines={n} counts_member={counts[name]} fields={fields} ragged_lines={bad} "
          f"crc32={member['crc32']:08x} bytes={member['uncompressed_size']}")


if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in ("plan", "validate"):
        raise SystemExit("usage: ulszip.py plan TAIL SIZE OUT | validate PLAN SPAN NAME [FIELDS COUNTS_SPAN]")
    {"plan": cmd_plan, "validate": cmd_validate}[sys.argv[1]](sys.argv[2:])
