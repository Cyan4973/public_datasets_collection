#!/usr/bin/env python3
"""Validate one downloaded CSE-CIC-IDS2018 processed CSV.

Checks: exact byte size, the S3 multipart ETag (MD5 of the concatenated
per-part MD5 digests, 16 MiB parts, "-<parts>" suffix; part size confirmed via
HEAD ?partNumber=1 on 2026-12-20), the exact CICFlowMeter-V3 80-column header
(CR-insensitive), and that the first data row has a plain integer
'Flow Duration'. Prints one JSON line with the whole-file SHA-256.

Usage: validate_csv.py <path> <expected_size> <expected_etag> <day_label> <name>
"""
import hashlib
import json
import os
import re
import sys

PART = 16 * 1024 * 1024
# MD5 of the CR/LF-stripped header line shared by all nine files used here.
HEADER_MD5 = "d8434b53de72c6a7f4b3ee19ba28381d"
FLOW_DURATION_INDEX = 3
N_FIELDS = 80


def multipart_etag(path):
    digests = []
    sha = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(PART)
            if not chunk:
                break
            digests.append(hashlib.md5(chunk).digest())
            sha.update(chunk)
    if len(digests) == 1:
        etag = digests[0].hex()
    else:
        etag = hashlib.md5(b"".join(digests)).hexdigest() + "-%d" % len(digests)
    return etag, sha.hexdigest()


def main():
    path, size, etag, label, name = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4], sys.argv[5]
    got = os.path.getsize(path)
    if got != size:
        sys.exit("size mismatch for %s: %d != %d" % (path, got, size))
    with open(path, "rb") as fh:
        head = fh.read(65536)
    if head[:1] in (b"<", b"{") or b"<Error>" in head[:512]:
        sys.exit("payload looks like an HTML/XML/JSON error page: %s" % path)
    lines = head.split(b"\n")
    header = lines[0].rstrip(b"\r")
    if hashlib.md5(header).hexdigest() != HEADER_MD5:
        sys.exit("unexpected header in %s: %r" % (path, header[:200]))
    cols = header.decode("ascii").split(",")
    if len(cols) != N_FIELDS or cols[FLOW_DURATION_INDEX] != "Flow Duration":
        sys.exit("header layout changed in %s" % path)
    first = lines[1].rstrip(b"\r").decode("ascii").split(",")
    if len(first) != N_FIELDS or not re.fullmatch(r"-?[0-9]+", first[FLOW_DURATION_INDEX]):
        sys.exit("first data row malformed in %s: %r" % (path, lines[1][:200]))
    got_etag, sha = multipart_etag(path)
    if got_etag != etag:
        sys.exit("multipart ETag mismatch for %s: %s != %s" % (path, got_etag, etag))
    print(json.dumps({"day": label, "file": name, "size_bytes": got, "s3_etag": got_etag,
                      "sha256": sha, "header_md5": HEADER_MD5}, sort_keys=True))


if __name__ == "__main__":
    main()
