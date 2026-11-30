#!/usr/bin/env python3
"""Validate one downloaded M4Raw GRE H5 file.

Checks: exact byte size, sha256 (file_inventory.tsv), CRC-32 of the original
Zenodo zip member (acquisitions.tsv source_crc32), then a full pure-stdlib
HDF5 decode of `kspace`: complex64 compound {r@0, i@4} float32 LE, shape
[18, 4, 256, 256], deflate-only pipeline, complete 256-chunk grid of
[18, 4, 256, 1] column chunks, and the companion links reconstruction_rss and
ismrmrd_header present.  Exit status 0 only if everything holds.

usage: validate_download.py FILE BYTES SHA256 CRC32HEX
"""
from __future__ import annotations

import hashlib
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import m4raw_h5  # noqa: E402

SHAPE = (18, 4, 256, 256)
CHUNK = (18, 4, 256, 1, 8)


def validate(path: str, size: int, sha: str, crc: str, decode: bool = True) -> str:
    data = Path(path).read_bytes()
    if len(data) != size:
        raise SystemExit(f"{path}: size {len(data)} != {size}")
    got_sha = hashlib.sha256(data).hexdigest()
    if got_sha != sha:
        raise SystemExit(f"{path}: sha256 {got_sha} != {sha}")
    got_crc = f"{zlib.crc32(data) & 0xFFFFFFFF:08x}"
    if got_crc != crc.lower():
        raise SystemExit(f"{path}: crc32 {got_crc} != {crc}")
    if not decode:
        return "checksums ok"
    dec = m4raw_h5.decode_file(data)
    ds = dec.dataset
    for name in ("ismrmrd_header", "kspace", "reconstruction_rss"):
        if name not in dec.root_links:
            raise SystemExit(f"{path}: root link {name!r} missing ({dec.root_links})")
    if ds.shape != SHAPE:
        raise SystemExit(f"{path}: kspace shape {ds.shape} != {SHAPE}")
    if ds.chunk_shape != CHUNK:
        raise SystemExit(f"{path}: chunk shape {ds.chunk_shape} != {CHUNK}")
    if [f[0] for f in ds.filters] != [1]:
        raise SystemExit(f"{path}: filter pipeline {ds.filters} is not deflate-only")
    if dec.chunk_count != 256 or len(dec.raw) != 18 * 4 * 256 * 256 * 8:
        raise SystemExit(f"{path}: {dec.chunk_count} chunks / {len(dec.raw)} bytes")
    return (f"sha256/crc32 ok; kspace {ds.shape} complex64 dtv={ds.datatype_version} "
            f"chunks={dec.chunk_count} stored={dec.stored_bytes} filters={ds.filters}")


def main() -> int:
    if len(sys.argv) != 5:
        raise SystemExit(__doc__)
    print(validate(sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
