"""Check a downloaded file against its pinned size and single-part S3 ETag (MD5).

Usage: python3 -I hashcheck.py <file> <size_bytes> <md5_etag>

All pinned OEDI objects of this recipe were uploaded as single-part objects,
so their ETag is the plain MD5 of the content (verified on probe downloads).
Prints the SHA-256 of the file on success; exits 1 on any mismatch.
"""

import hashlib
import os
import sys


def main():
    path, size, etag = sys.argv[1], int(sys.argv[2]), sys.argv[3].strip('"').lower()
    if "-" in etag or len(etag) != 32:
        sys.stderr.write("unexpected multipart or malformed etag %s for %s\n" % (etag, path))
        sys.exit(1)
    actual_size = os.path.getsize(path)
    if actual_size != size:
        sys.stderr.write("size mismatch file=%s expected=%d actual=%d\n" % (path, size, actual_size))
        sys.exit(1)
    md5 = hashlib.md5()
    sha = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            block = fh.read(1 << 20)
            if not block:
                break
            md5.update(block)
            sha.update(block)
    if md5.hexdigest() != etag:
        sys.stderr.write("md5 mismatch file=%s expected=%s actual=%s\n" % (path, etag, md5.hexdigest()))
        sys.exit(1)
    print(sha.hexdigest())


if __name__ == "__main__":
    main()
