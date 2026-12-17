#!/usr/bin/env python3
"""Parse the ZIP central directory of the pinned 'Partitioned LCL Data.zip'.

Two modes:
  tail    --tail FILE --archive-bytes N --out members.tsv
          Parse a tail byte range (fetched by discover.sh) and write the pinned
          member table: member, member_index, crc32, compressed_size,
          uncompressed_size, local_header_offset.
  check   --zip FILE --pinned members.tsv [--sha256-out FILE]
          Full-archive validation used by download.sh: the central directory of
          the local archive must equal the pinned table, every member must be
          stored with DEFLATE, inflate cleanly with matching CRC32 and size, and
          start with the expected CSV header line. Also computes the archive
          SHA-256.

Pure standard library; no zipfile shortcuts for the central directory so the
check does not depend on zipfile's tolerance of odd archives.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import re
import struct
import sys
import zlib
from pathlib import Path

HEADER_LINE = b"LCLid,stdorToU,DateTime,KWH/hh (per half hour) \r\n"
NAME_RE = re.compile(r"Small LCL Data/LCL-June2015v2_(\d+)\.csv")
FIELDS = ["member", "member_index", "crc32", "compressed_size", "uncompressed_size", "local_header_offset"]


def parse_central_directory(blob: bytes, blob_offset: int, archive_bytes: int) -> list[dict]:
    eocd = blob.rfind(b"PK\x05\x06")
    if eocd < 0:
        raise SystemExit("FATAL: no end-of-central-directory record")
    if blob.rfind(b"PK\x06\x06") >= 0:
        raise SystemExit("FATAL: unexpected ZIP64 records")
    (_sig, _disk, _cd_disk, n_here, n_total, cd_size, cd_offset, comment_len) = struct.unpack_from("<IHHHHIIH", blob, eocd)
    if eocd + 22 + comment_len != len(blob) or blob_offset + eocd + 22 + comment_len != archive_bytes:
        raise SystemExit("FATAL: EOCD is not at the end of the archive")
    if n_here != n_total or cd_offset + cd_size != blob_offset + eocd:
        raise SystemExit("FATAL: inconsistent central directory extent")
    pos = cd_offset - blob_offset
    if pos < 0:
        raise SystemExit("FATAL: tail range does not cover the central directory")
    rows = []
    for _ in range(n_total):
        if blob[pos : pos + 4] != b"PK\x01\x02":
            raise SystemExit(f"FATAL: bad central directory signature at {blob_offset + pos}")
        (_v, _vn, flags, method, _t, _d, crc, csz, usz, nlen, elen, clen, _dsk, _ia, _ea, lho) = struct.unpack_from(
            "<HHHHHHIIIHHHHHII", blob, pos + 4
        )
        name = blob[pos + 46 : pos + 46 + nlen].decode("ascii")
        match = NAME_RE.fullmatch(name)
        if not match or method != 8 or flags & 0x1:
            raise SystemExit(f"FATAL: unexpected member {name!r} method={method} flags={flags}")
        rows.append(
            {
                "member": name,
                "member_index": int(match.group(1)),
                "crc32": f"{crc:08x}",
                "compressed_size": csz,
                "uncompressed_size": usz,
                "local_header_offset": lho,
            }
        )
        pos += 46 + nlen + elen + clen
    rows.sort(key=lambda r: r["member_index"])
    if [r["member_index"] for r in rows] != list(range(len(rows))):
        raise SystemExit("FATAL: member indices are not 0..N-1")
    return rows


def write_table(rows: list[dict], out: Path) -> None:
    with out.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def read_table(path: Path) -> list[dict]:
    rows = list(csv.DictReader(path.open(encoding="utf-8", newline=""), delimiter="\t"))
    for row in rows:
        for key in ("member_index", "compressed_size", "uncompressed_size", "local_header_offset"):
            row[key] = int(row[key])
    return rows


def cmd_tail(args: argparse.Namespace) -> int:
    blob = args.tail.read_bytes()
    rows = parse_central_directory(blob, args.archive_bytes - len(blob), args.archive_bytes)
    write_table(rows, args.out)
    print(f"members={len(rows)} compressed={sum(r['compressed_size'] for r in rows)} "
          f"uncompressed={sum(r['uncompressed_size'] for r in rows)}")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    pinned = read_table(args.pinned)
    size = args.zip.stat().st_size
    with args.zip.open("rb") as fh:
        fh.seek(max(0, size - 65536))
        tail_offset = fh.tell()
        tail = fh.read()
        rows = parse_central_directory(tail, tail_offset, size)
        if rows != pinned:
            raise SystemExit("FATAL: local central directory differs from the pinned members.tsv")
        total_text = 0
        for row in rows:
            fh.seek(row["local_header_offset"])
            head = fh.read(30)
            if head[:4] != b"PK\x03\x04":
                raise SystemExit(f"FATAL: {row['member']}: no local header")
            flags, method = struct.unpack_from("<HH", head, 6)
            nlen, elen = struct.unpack_from("<HH", head, 26)
            name = fh.read(nlen).decode("ascii")
            fh.read(elen)
            if name != row["member"] or method != 8 or flags & 0x1:
                raise SystemExit(f"FATAL: {row['member']}: local header mismatch")
            engine = zlib.decompressobj(-15)
            remaining = row["compressed_size"]
            crc = 0
            produced = 0
            first = b""
            while remaining:
                chunk = fh.read(min(remaining, 1 << 22))
                if not chunk:
                    raise SystemExit(f"FATAL: {row['member']}: truncated member data")
                remaining -= len(chunk)
                out = engine.decompress(chunk)
                if len(first) < len(HEADER_LINE):
                    first += out[: len(HEADER_LINE) - len(first)]
                crc = zlib.crc32(out, crc)
                produced += len(out)
            out = engine.flush()
            crc = zlib.crc32(out, crc)
            produced += len(out)
            if not engine.eof or engine.unused_data:
                raise SystemExit(f"FATAL: {row['member']}: DEFLATE stream does not end at the member boundary")
            if f"{crc:08x}" != row["crc32"] or produced != row["uncompressed_size"]:
                raise SystemExit(f"FATAL: {row['member']}: CRC32/size mismatch")
            if first != HEADER_LINE:
                raise SystemExit(f"FATAL: {row['member']}: unexpected CSV header {first!r}")
            total_text += produced
    digest = hashlib.sha256()
    with args.zip.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            digest.update(chunk)
    sha = digest.hexdigest()
    if args.sha256_out:
        args.sha256_out.write_text(sha + "\n", encoding="utf-8")
    print(f"zip=ok members={len(rows)} archive_bytes={size} text_bytes={total_text} sha256={sha}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    tail = sub.add_parser("tail")
    tail.add_argument("--tail", type=Path, required=True)
    tail.add_argument("--archive-bytes", type=int, required=True)
    tail.add_argument("--out", type=Path, required=True)
    check = sub.add_parser("check")
    check.add_argument("--zip", type=Path, required=True)
    check.add_argument("--pinned", type=Path, required=True)
    check.add_argument("--sha256-out", type=Path)
    args = parser.parse_args()
    return cmd_tail(args) if args.cmd == "tail" else cmd_check(args)


if __name__ == "__main__":
    sys.exit(main())
