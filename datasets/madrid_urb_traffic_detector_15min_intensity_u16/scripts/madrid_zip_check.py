#!/usr/bin/env python3
"""Semantic validation of one downloaded Madrid traffic-history monthly ZIP.

Checks, against the pinned row of resources.tsv:
  * the file starts with the ZIP local-header magic (rejects HTML error pages)
  * the end-of-central-directory record exists and lists exactly one entry
  * the single member has the pinned name, CRC32, compressed and uncompressed size
  * the file MD5 equals the CKAN-published hash, and records the SHA-256
  * the member inflates completely (zipfile verifies CRC32 at EOF), its first
    line is the expected CSV header and the number of bytes read matches
Usage: madrid_zip_check.py --zip PATH --resources resources.tsv --month MM-YYYY --sha256-out PATH
"""
import argparse
import hashlib
import struct
import sys
import zipfile

EXPECTED_HEADER = b'id;"fecha";"tipo_elem";"intensidad";"ocupacion";"carga";"vmed";"error";periodo_integracion'


def load_row(path, month):
    with open(path, encoding="utf-8") as handle:
        header = handle.readline().rstrip("\n").split("\t")
        for line in handle:
            if not line.strip():
                continue
            row = dict(zip(header, line.rstrip("\n").split("\t")))
            if row["month"] == month:
                return row
    raise SystemExit(f"FATAL: month {month} not in {path}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--zip", required=True)
    parser.add_argument("--resources", required=True)
    parser.add_argument("--month", required=True)
    parser.add_argument("--sha256-out", required=True)
    parser.add_argument("--skip-inflate", action="store_true")
    args = parser.parse_args()
    row = load_row(args.resources, args.month)

    with open(args.zip, "rb") as handle:
        head = handle.read(4)
        if head != b"PK\x03\x04":
            raise SystemExit(f"FATAL: {args.zip} does not start with a ZIP local header (got {head!r}); HTML error page?")
        handle.seek(0, 2)
        size = handle.tell()
        handle.seek(max(0, size - 65558))
        tail = handle.read()
    if size != int(row["size_bytes"]):
        raise SystemExit(f"FATAL: size {size} != pinned {row['size_bytes']}")
    eocd = tail.rfind(b"PK\x05\x06")
    if eocd < 0:
        raise SystemExit("FATAL: no end-of-central-directory record")
    entries = struct.unpack("<H", tail[eocd + 10:eocd + 12])[0]
    if entries != 1:
        raise SystemExit(f"FATAL: expected 1 ZIP entry, found {entries}")

    md5 = hashlib.md5()
    sha = hashlib.sha256()
    with open(args.zip, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 22), b""):
            md5.update(chunk)
            sha.update(chunk)
    if md5.hexdigest() != row["md5"]:
        raise SystemExit(f"FATAL: md5 {md5.hexdigest()} != pinned CKAN hash {row['md5']}")

    with zipfile.ZipFile(args.zip) as archive:
        infos = archive.infolist()
        if len(infos) != 1:
            raise SystemExit(f"FATAL: zipfile sees {len(infos)} members")
        info = infos[0]
        observed = (info.filename, f"{info.CRC:08x}", info.compress_size, info.file_size)
        pinned = (row["member"], row["member_crc32"], int(row["member_compressed"]), int(row["member_uncompressed"]))
        if observed != pinned:
            raise SystemExit(f"FATAL: member {observed} != pinned {pinned}")
        if not args.skip_inflate:
            total = 0
            with archive.open(info) as member:
                first = member.readline()
                if first.rstrip(b"\r\n") != EXPECTED_HEADER:
                    raise SystemExit(f"FATAL: unexpected CSV header {first[:200]!r}")
                total += len(first)
                for chunk in iter(lambda: member.read(1 << 22), b""):
                    total += len(chunk)
            if total != info.file_size:
                raise SystemExit(f"FATAL: inflated {total} bytes != {info.file_size}")
    with open(args.sha256_out, "w", encoding="ascii") as out:
        out.write(sha.hexdigest() + "\n")
    print(f"zip=ok month={args.month} size={size} md5={md5.hexdigest()} sha256={sha.hexdigest()} member={info.filename} crc32={info.CRC:08x} uncompressed={info.file_size}")


if __name__ == "__main__":
    sys.exit(main())
