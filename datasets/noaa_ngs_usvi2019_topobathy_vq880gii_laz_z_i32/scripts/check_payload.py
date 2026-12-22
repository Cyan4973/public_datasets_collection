#!/usr/bin/env python3
"""Validate one downloaded COPC tile against its pinned sources.tsv facts.

Checks: exact byte size; the S3 ETag (multipart: MD5 of the concatenated
8 MiB part MD5s with '-N' part count; single part: plain MD5; both schemes
confirmed on probe tiles); LAS 1.4 signature; compressed point data record
format 6 with 30-byte records; scale factor 0.01 on X, Y and Z; the pinned
64-bit point count; the pinned header Z offset. Prints the SHA-256 on
success, exits non-zero otherwise.
Usage: check_payload.py FILE SIZE ETAG POINT_COUNT Z_OFFSET
"""
import hashlib
import struct
import sys

PART = 8 * 1024 * 1024


def main():
    path, size, etag = sys.argv[1], int(sys.argv[2]), sys.argv[3]
    count, z_offset = int(sys.argv[4]), float(sys.argv[5])
    sha = hashlib.sha256()
    whole = hashlib.md5()
    part_md5s = []
    total = 0
    with open(path, "rb") as fh:
        head = fh.read(375)
        fh.seek(0)
        while True:
            block = fh.read(PART)
            if not block:
                break
            total += len(block)
            sha.update(block)
            whole.update(block)
            part_md5s.append(hashlib.md5(block).digest())
    if total != size:
        raise SystemExit(f"size mismatch: {total} != {size}")
    if "-" in etag:
        digest, parts = etag.split("-")
        if int(parts) != len(part_md5s):
            raise SystemExit(f"part count mismatch: {len(part_md5s)} != {parts}")
        got = hashlib.md5(b"".join(part_md5s)).hexdigest()
    else:
        digest, got = etag, whole.hexdigest()
    if got != digest:
        raise SystemExit(f"ETag mismatch: {got} != {digest}")
    if len(head) < 375 or head[:4] != b"LASF" or head[24:26] != b"\x01\x04":
        raise SystemExit("not a LAS 1.4 file")
    pf = head[104]
    (rlen,) = struct.unpack_from("<H", head, 105)
    scale = struct.unpack_from("<3d", head, 131)
    offset = struct.unpack_from("<3d", head, 155)
    (n,) = struct.unpack_from("<Q", head, 247)
    if pf & 0x3F != 6 or not pf & 0x80 or rlen != 30:
        raise SystemExit(f"unexpected point format byte {pf} / record length {rlen}")
    if scale != (0.01, 0.01, 0.01):
        raise SystemExit(f"unexpected scale {scale}")
    if n != count:
        raise SystemExit(f"point count {n} != pinned {count}")
    if offset[2] != z_offset:
        raise SystemExit(f"Z offset {offset[2]!r} != pinned {z_offset!r}")
    print(sha.hexdigest())


if __name__ == "__main__":
    main()
