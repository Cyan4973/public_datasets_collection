#!/usr/bin/env python3
"""Validate one downloaded FMI PVOL file: exact size, S3 multipart ETag
(8 MiB parts, recomputed from part MD5s), HDF5 signature, and a full decode
of the PHIDP moment of all 13 pinned sweeps (signature, coding, filters)."""
from __future__ import annotations

import hashlib
import mmap
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from odim_h5 import H5Error  # noqa: E402
from phidp import extract_volume  # noqa: E402

PART = 8 * 1024 * 1024


def main() -> None:
    path, size, etag = sys.argv[1], int(sys.argv[2]), sys.argv[3]
    digests = []
    total = 0
    with open(path, "rb") as fh:
        while block := fh.read(PART):
            digests.append(hashlib.md5(block).digest())
            total += len(block)
    if total != size:
        raise SystemExit(f"{path}: size {total} != pinned {size}")
    local = hashlib.md5(b"".join(digests)).hexdigest() + f"-{len(digests)}"
    if local != etag:
        raise SystemExit(f"{path}: multipart ETag {local} != pinned {etag}")
    with open(path, "rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as mm:
        if mm[:8] != b"\x89HDF\r\n\x1a\n":
            raise SystemExit(f"{path}: missing HDF5 signature")
        try:
            payload, sweeps = extract_volume(mm)
        except H5Error as exc:
            raise SystemExit(f"{path}: {exc}")
    print(f"ok {Path(path).name} bytes={total} etag={local} sweeps={len(sweeps)} phidp_values={len(payload) // 2}")


if __name__ == "__main__":
    main()
