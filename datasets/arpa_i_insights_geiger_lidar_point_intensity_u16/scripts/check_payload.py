#!/usr/bin/env python3
"""Validate one downloaded INSIGHTS COPC tile against its pinned sources.tsv facts.

Checks, in order:
  * the exact byte size;
  * the S3 ETag, which for every pinned tile is a single-part ETag, i.e. the
    plain MD5 of the object. This was confirmed on a probe tile on 2026-12-21;
    multipart ETags are rejected because none are pinned;
  * the optional pinned SHA-256;
  * the LAS 1.4 signature, compressed point format 7 with 36-byte records,
    and the pinned 64-bit point count;
  * a 'copc' VLR and a 'laszip encoded' VLR in the header region.
Prints the SHA-256 on success and exits non-zero otherwise.
Usage: check_payload.py FILE SIZE ETAG POINT_COUNT [SHA256]
"""
import hashlib
import struct
import sys


def main():
    path, size, etag, count = sys.argv[1], int(sys.argv[2]), sys.argv[3], int(sys.argv[4])
    want_sha = sys.argv[5] if len(sys.argv) > 5 else ""
    if "-" in etag:
        raise SystemExit(f"multipart ETag {etag} not expected for pinned tiles")
    sha = hashlib.sha256()
    md5 = hashlib.md5()
    total = 0
    with open(path, "rb") as fh:
        head = fh.read(65536)
        fh.seek(0)
        while True:
            block = fh.read(8 * 1024 * 1024)
            if not block:
                break
            total += len(block)
            sha.update(block)
            md5.update(block)
    if total != size:
        raise SystemExit(f"size mismatch: {total} != {size}")
    if md5.hexdigest() != etag:
        raise SystemExit(f"ETag (MD5) mismatch: {md5.hexdigest()} != {etag}")
    if len(head) < 375 or head[:4] != b"LASF" or head[24:26] != b"\x01\x04":
        raise SystemExit("not a LAS 1.4 file")
    pf = head[104]
    (rlen,) = struct.unpack_from("<H", head, 105)
    (n,) = struct.unpack_from("<Q", head, 247)
    if pf & 0x3F != 7 or not pf & 0x80 or rlen != 36:
        raise SystemExit(f"unexpected point format byte {pf} / record length {rlen}")
    if n != count:
        raise SystemExit(f"point count {n} != pinned {count}")
    (offset_points,) = struct.unpack_from("<I", head, 96)
    region = head[:min(offset_points, len(head))]
    if b"copc" not in region or b"laszip encoded" not in region:
        raise SystemExit("missing 'copc' or 'laszip encoded' VLR")
    hexsha = sha.hexdigest()
    if want_sha and hexsha != want_sha:
        raise SystemExit(f"SHA-256 mismatch: {hexsha} != {want_sha}")
    print(hexsha)


if __name__ == "__main__":
    main()
