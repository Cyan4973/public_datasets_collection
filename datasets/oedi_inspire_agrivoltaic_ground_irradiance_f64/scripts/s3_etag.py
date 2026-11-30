"""Check a local file against an S3 ETag (plain MD5 or multipart MD5-of-MD5s).

Usage: python3 -I s3_etag.py <file> <etag> [part_size_bytes]

Multipart ETags ("<hex>-<N>") are recomputed with the given part size
(default 8 MiB, the AWS CLI default used for the OEDI data lake uploads).
Prints "<sha256>" on success, exits 1 on mismatch.
"""

import hashlib
import sys


def main():
    path, etag = sys.argv[1], sys.argv[2].strip('"')
    part_size = int(sys.argv[3]) if len(sys.argv) > 3 else 8 * 1024 * 1024
    sha = hashlib.sha256()
    whole = hashlib.md5()
    part_digests = []
    with open(path, "rb") as fh:
        while True:
            part = fh.read(part_size)
            if not part:
                break
            sha.update(part)
            whole.update(part)
            part_digests.append(hashlib.md5(part).digest())
    if "-" in etag:
        expected_hex, nparts = etag.split("-")
        actual = hashlib.md5(b"".join(part_digests)).hexdigest()
        ok = actual == expected_hex and len(part_digests) == int(nparts)
    else:
        actual = whole.hexdigest()
        ok = actual == etag
    if not ok:
        sys.stderr.write("etag mismatch file=%s expected=%s actual=%s parts=%d\n"
                         % (path, etag, actual, len(part_digests)))
        sys.exit(1)
    print(sha.hexdigest())


if __name__ == "__main__":
    main()
