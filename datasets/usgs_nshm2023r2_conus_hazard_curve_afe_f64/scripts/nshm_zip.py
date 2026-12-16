#!/usr/bin/env python3
"""ZIP helpers for the USGS NSHM CONUS 2023.R2 curves.csv members (pure stdlib).

Commands (used by download.sh):
  check-cd     --members TSV --zip NAME --tail FILE --headers FILE
      Parse the central directory found in the fetched archive tail (EOCD, and
      the ZIP64 EOCD record / extra field 0x0001 when present) and require every
      pinned curves.csv member of that archive to match its pinned CRC32,
      compressed size, uncompressed size and local-header offset.  Also checks
      the HTTP Content-Range total and ETag of the tail response.
  check-member --members TSV --key KEY --file FILE
      Validate one downloaded member byte range (local header + raw DEFLATE
      data): signature, name, method, flags, sizes, CRC32, exact stream end,
      and first CSV line.  Prints a JSON record with the range SHA-256.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import struct
import sys
import zlib
from pathlib import Path

CHUNK = 1 << 20


def load_members(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    for row in rows:
        for key in ("zip_bytes", "local_header_offset", "name_len", "local_extra_len",
                    "compressed_size", "uncompressed_size", "vs30_m_s"):
            row[key] = int(row[key])
        row["crc32"] = int(row["crc32"], 16)
        row["range_start"] = row["local_header_offset"]
        row["range_bytes"] = 30 + row["name_len"] + row["local_extra_len"] + row["compressed_size"]
        row["range_end"] = row["range_start"] + row["range_bytes"] - 1
    return rows


def final_http_block(headers_text: str) -> str:
    parts = re.split(r"(?=^HTTP/)", headers_text, flags=re.MULTILINE)
    return next((p for p in reversed(parts) if p.strip()), "")


def parse_central_directory(tail: bytes, archive_bytes: int) -> dict[str, dict]:
    base = archive_bytes - len(tail)
    eocd = tail.rfind(b"PK\x05\x06")
    if eocd < 0 or len(tail) - eocd < 22:
        raise SystemExit("end-of-central-directory record not found in tail")
    (_sig, disk, cd_disk, n_disk, n_total, cd_size, cd_offset, comment_len) = struct.unpack_from(
        "<IHHHHIIH", tail, eocd)
    if eocd + 22 + comment_len != len(tail):
        raise SystemExit("EOCD comment length does not end at archive end")
    if disk != 0 or cd_disk != 0 or n_disk != n_total:
        raise SystemExit("multi-disk archives are not supported")
    if n_total == 0xFFFF or cd_size == 0xFFFFFFFF or cd_offset == 0xFFFFFFFF:
        loc = eocd - 20
        if loc < 0 or tail[loc:loc + 4] != b"PK\x06\x07":
            raise SystemExit("ZIP64 EOCD locator expected but not found")
        z64_offset = struct.unpack_from("<Q", tail, loc + 8)[0]
        rel = z64_offset - base
        if rel < 0 or tail[rel:rel + 4] != b"PK\x06\x06":
            raise SystemExit("ZIP64 EOCD record not inside tail")
        n_total, cd_size, cd_offset = struct.unpack_from("<QQQ", tail, rel + 32)
    pos = cd_offset - base
    if pos < 0:
        raise SystemExit("central directory starts before the fetched tail; fetch more")
    end = pos + cd_size
    entries: dict[str, dict] = {}
    for _ in range(n_total):
        if tail[pos:pos + 4] != b"PK\x01\x02":
            raise SystemExit(f"bad central directory signature at tail offset {pos}")
        (flags, method, crc, csize, usize, name_len, extra_len, comment_len,
         disk_start, _ia, _ea, lho) = struct.unpack_from("<4xHH4xIIIHHHHHII", tail, pos + 4)
        name_raw = tail[pos + 46:pos + 46 + name_len]
        name = name_raw.decode("utf-8" if flags & 0x800 else "cp437")
        extra = tail[pos + 46 + name_len:pos + 46 + name_len + extra_len]
        q = 0
        while q + 4 <= len(extra):
            hid, hlen = struct.unpack_from("<HH", extra, q)
            data = extra[q + 4:q + 4 + hlen]
            if hid == 0x0001:
                k = 0
                if usize == 0xFFFFFFFF:
                    usize = struct.unpack_from("<Q", data, k)[0]
                    k += 8
                if csize == 0xFFFFFFFF:
                    csize = struct.unpack_from("<Q", data, k)[0]
                    k += 8
                if lho == 0xFFFFFFFF:
                    lho = struct.unpack_from("<Q", data, k)[0]
                    k += 8
            q += 4 + hlen
        entries[name] = {"flags": flags, "method": method, "crc32": crc, "compressed_size": csize,
                         "uncompressed_size": usize, "local_header_offset": lho}
        pos += 46 + name_len + extra_len + comment_len
    if pos != end:
        raise SystemExit(f"central directory size mismatch: parsed to {pos}, expected {end}")
    return entries


def cmd_check_cd(args) -> int:
    members = [m for m in load_members(Path(args.members)) if m["zip_name"] == args.zip]
    if not members:
        raise SystemExit(f"no pinned members for {args.zip}")
    archive_bytes = members[0]["zip_bytes"]
    etag = members[0]["zip_etag"]
    block = final_http_block(Path(args.headers).read_text(encoding="iso-8859-1"))
    status = re.search(r"^HTTP/\S+\s+(\d+)", block, flags=re.MULTILINE)
    if not status or status.group(1) != "206":
        raise SystemExit(f"tail request not answered with 206: {status.group(1) if status else None}")
    crange = re.search(r"^Content-Range:\s*bytes\s+(\d+)-(\d+)/(\d+)", block, flags=re.I | re.M)
    if not crange or int(crange.group(3)) != archive_bytes or int(crange.group(2)) != archive_bytes - 1:
        raise SystemExit(f"archive size changed or bad Content-Range: {crange.groups() if crange else None}")
    got_etag = re.search(r'^ETag:\s*"?([^"\r\n]+)"?', block, flags=re.I | re.M)
    if not got_etag or got_etag.group(1) != etag:
        raise SystemExit(f"archive ETag changed: {got_etag.group(1) if got_etag else None} != {etag}")
    tail = Path(args.tail).read_bytes()
    if len(tail) != archive_bytes - int(crange.group(1)):
        raise SystemExit("tail length does not match Content-Range")
    entries = parse_central_directory(tail, archive_bytes)
    curves = sorted(n for n in entries if n.endswith("/curves.csv"))
    for m in members:
        e = entries.get(m["member_name"])
        if e is None:
            raise SystemExit(f"pinned member missing from central directory: {m['member_name']}")
        for field in ("crc32", "compressed_size", "uncompressed_size", "local_header_offset"):
            if e[field] != m[field]:
                raise SystemExit(f"{m['key']}: central directory {field}={e[field]} != pinned {m[field]}")
        if e["method"] != 8 or e["flags"] & 0x1:
            raise SystemExit(f"{m['key']}: unexpected method/flags {e['method']}/{e['flags']}")
    print(f"central_directory=ok zip={args.zip} entries={len(entries)} curves_members={len(curves)} "
          f"pinned_checked={len(members)} etag={etag}")
    return 0


def iter_member_text(path: Path, member: dict):
    """Yield inflated chunks of a member range file after header checks; verify CRC/size at end."""
    with path.open("rb") as handle:
        header = handle.read(30)
        if len(header) != 30 or header[:4] != b"PK\x03\x04":
            raise SystemExit(f"{path}: missing local file header signature")
        (_sig, _ver, flags, method, _t, _d, crc, csize, usize, name_len, extra_len) = struct.unpack(
            "<IHHHHHIIIHH", header)
        name = handle.read(name_len).decode("utf-8" if flags & 0x800 else "cp437")
        handle.read(extra_len)
        if name != member["member_name"]:
            raise SystemExit(f"{path}: local header name {name!r} != {member['member_name']!r}")
        if method != 8 or flags & 0x9:
            raise SystemExit(f"{path}: unexpected method/flags {method}/{flags}")
        if name_len != member["name_len"] or extra_len != member["local_extra_len"]:
            raise SystemExit(f"{path}: local header lengths changed")
        if crc != member["crc32"]:
            raise SystemExit(f"{path}: local header CRC32 {crc:08x} != pinned")
        if csize not in (member["compressed_size"], 0xFFFFFFFF) or usize not in (member["uncompressed_size"], 0xFFFFFFFF):
            raise SystemExit(f"{path}: local header sizes differ from pinned")
        remaining = member["compressed_size"]
        inflater = zlib.decompressobj(-zlib.MAX_WBITS)
        crc_acc = 0
        total = 0
        while remaining > 0:
            block = handle.read(min(CHUNK, remaining))
            if not block:
                raise SystemExit(f"{path}: truncated DEFLATE data")
            remaining -= len(block)
            out = inflater.decompress(block)
            if out:
                crc_acc = zlib.crc32(out, crc_acc)
                total += len(out)
                yield out
        out = inflater.flush()
        if out:
            crc_acc = zlib.crc32(out, crc_acc)
            total += len(out)
            yield out
        if handle.read(1):
            raise SystemExit(f"{path}: trailing bytes after member data")
        if not inflater.eof or inflater.unused_data:
            raise SystemExit(f"{path}: DEFLATE stream does not end exactly at the member boundary")
        if total != member["uncompressed_size"] or (crc_acc & 0xFFFFFFFF) != member["crc32"]:
            raise SystemExit(f"{path}: inflated size/CRC mismatch: {total} {crc_acc & 0xFFFFFFFF:08x}")


def cmd_check_member(args) -> int:
    members = {m["key"]: m for m in load_members(Path(args.members))}
    member = members[args.key]
    path = Path(args.file)
    size = path.stat().st_size
    if size != member["range_bytes"]:
        raise SystemExit(f"{path}: size {size} != expected range bytes {member['range_bytes']}")
    first = b""
    for chunk in iter_member_text(path, member):
        if len(first) < 4096:
            first += chunk[:4096]
    head = first.split(b"\n", 1)[0].decode("ascii")
    fields = head.split(",")
    if fields[:2] != ["lon", "lat"] or len(fields) != 22:
        raise SystemExit(f"{path}: unexpected curves.csv header {head!r}")
    levels = [float(x) for x in fields[2:]]
    if any(b <= a for a, b in zip(levels, levels[1:])) or levels[0] <= 0:
        raise SystemExit(f"{path}: intensity levels are not strictly increasing positive")
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(CHUNK):
            digest.update(block)
    print(json.dumps({"key": member["key"], "range_bytes": size, "range_sha256": digest.hexdigest(),
                      "crc32": f"{member['crc32']:08x}", "uncompressed_size": member["uncompressed_size"],
                      "iml_header": fields[2:]}))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-cd")
    p.add_argument("--members", required=True)
    p.add_argument("--zip", required=True)
    p.add_argument("--tail", required=True)
    p.add_argument("--headers", required=True)
    p.set_defaults(func=cmd_check_cd)
    p = sub.add_parser("check-member")
    p.add_argument("--members", required=True)
    p.add_argument("--key", required=True)
    p.add_argument("--file", required=True)
    p.set_defaults(func=cmd_check_member)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
