#!/usr/bin/env python3
"""Discovery probe for the KGS yearly LAS archives (documentation, not part of
the build). Uses only small HTTP range requests through curl.

For each archive: read the ZIP end record, fetch the central directory to EOF
and print its offset, size, member count and SHA-256 (the pins used by
download.sh), list members that are not flat .las files, and, using batched
multi-range requests, inflate the first bytes of every member to list the
members that lack a LAS ~V section in their first 4 KiB (the per-archive
non-LAS allowlist).

Usage: python3 -I probe_archives.py 2021 2022 2023 2025   (run from scratch dir)
"""

from __future__ import annotations

import hashlib
import re
import struct
import subprocess
import sys
import zlib

BASE = "https://www.kgs.ku.edu/PRS/Scans/Log_Summary/{}.zip"
HEAD_BYTES = 4096
RANGE_BATCH = 80


def curl(url: str, ranges: str) -> tuple[bytes, bytes]:
    proc = subprocess.run(
        ["curl", "-sS", "--fail", "--max-time", "300", "-D", "-", "-r", ranges, url],
        check=True, capture_output=True)
    out = proc.stdout
    # Strip proxy and HTTP headers (last header block before the body).
    idx = 0
    while True:
        m = re.compile(rb"\r\n\r\n").search(out, idx)
        head = out[idx:m.start()]
        idx = m.end()
        if b" 206 " in head.split(b"\r\n")[0] or b" 200 OK" in head.split(b"\r\n")[0]:
            return head, out[idx:]


def size_of(url: str) -> int:
    proc = subprocess.run(["curl", "-sSI", "--fail", url], check=True, capture_output=True, text=True)
    return int(re.search(r"(?im)^content-length:\s*(\d+)", proc.stdout).group(1))


def multipart(head: bytes, body: bytes) -> dict[int, bytes]:
    m = re.search(rb"boundary=(\S+)", head)
    if not m:
        rng = re.search(rb"(?i)content-range: bytes (\d+)-(\d+)", head)
        return {int(rng.group(1)): body}
    boundary = b"--" + m.group(1)
    parts = {}
    for chunk in body.split(boundary)[1:]:
        if chunk.startswith(b"--"):
            break
        hdr, _, payload = chunk.partition(b"\r\n\r\n")
        rng = re.search(rb"(?i)content-range: bytes (\d+)-(\d+)", hdr)
        start, end = int(rng.group(1)), int(rng.group(2))
        parts[start] = payload[: end - start + 1]
    return parts


def probe(year: str) -> None:
    url = BASE.format(year)
    total = size_of(url)
    tail_len = min(total, 65557)
    head, tail = curl(url, f"{total - tail_len}-{total - 1}")
    eocd = tail.rfind(b"PK\x05\x06")
    (_sig, _d, _dcd, _n_disk, n_total, cd_size, cd_off, _cl) = struct.unpack("<IHHHHIIH", tail[eocd:eocd + 22])
    head, cd = curl(url, f"{cd_off}-{total - 1}")
    assert len(cd) == total - cd_off, (len(cd), total - cd_off)
    members = []
    p = 0
    while cd[p:p + 4] == b"PK\x01\x02":
        (method, crc, csize, usize, nlen, xlen, clen, lho) = (
            struct.unpack("<H", cd[p + 10:p + 12])[0], *struct.unpack("<III", cd[p + 16:p + 28]),
            *struct.unpack("<HHH", cd[p + 28:p + 34]), struct.unpack("<I", cd[p + 42:p + 46])[0])
        name = cd[p + 46:p + 46 + nlen].decode("cp437")
        members.append((name, method, crc, csize, usize, lho))
        p += 46 + nlen + xlen + clen
    print(f"year={year} size={total} cd_offset={cd_off} cd_size={cd_size} members_eocd={n_total} "
          f"members_parsed={len(members)} cd_tail_sha256={hashlib.sha256(cd).hexdigest()} "
          f"uncompressed={sum(m[4] for m in members)}")
    odd = [m[0] for m in members if "/" in m[0] or not m[0].lower().endswith(".las")]
    print(f"  non_flat_or_non_las_names={odd[:20]} count={len(odd)}")
    print(f"  methods={sorted(set(m[1] for m in members))} dup_names={len(members) - len(set(m[0] for m in members))}")
    non_las = []
    for b in range(0, len(members), RANGE_BATCH):
        batch = members[b:b + RANGE_BATCH]
        spec = ",".join(f"{m[5]}-{min(m[5] + 30 + 512 + m[3], m[5] + 30 + 512 + HEAD_BYTES * 2) - 1}" for m in batch)
        head, body = curl(url, spec)
        parts = multipart(head, body)
        for name, method, _crc, csize, usize, lho in batch:
            start = max(k for k in parts if k <= lho)
            blob = parts[start][lho - start:]
            nlen, xlen = struct.unpack("<HH", blob[26:30])
            data = blob[30 + nlen + xlen:]
            if method == 8:
                text = zlib.decompressobj(-15).decompress(data, HEAD_BYTES)
            else:
                text = data[:HEAD_BYTES]
            if b"~V" not in text[:HEAD_BYTES].upper():
                non_las.append((name, usize, text[:24]))
    print(f"  non_las_members={len(non_las)}")
    for item in non_las:
        print(f"    {item}")


if __name__ == "__main__":
    for y in sys.argv[1:]:
        probe(y)
