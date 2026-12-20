#!/usr/bin/env python3
"""Semantic validation of the downloaded NIST mds2-3631 zip.

Usage: check_zip.py <zip> [<expected_size> <expected_sha256>]

Rejects (exit 1) a file whose size or sha256 differs from the pinned values,
that is not a zip, whose member list is not exactly EDX_SI_{0,5,...,180}.hdf5,
whose members fail their CRC-32, or whose selected members are not HDF5 files
naming the expected tilt in their HyperSpy metadata.
"""
from __future__ import annotations

import hashlib
import os
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import edx_common as C  # noqa: E402


def check(path: str, size: int, sha: str) -> str | None:
    actual = os.path.getsize(path)
    if actual != size:
        return f"size {actual} != pinned {size}"
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    if h.hexdigest() != sha:
        return f"sha256 {h.hexdigest()} != pinned {sha}"
    if not zipfile.is_zipfile(path):
        return "not a zip archive"
    with zipfile.ZipFile(path) as zf:
        names = sorted(zf.namelist())
        want = sorted(C.member_name(k) for k in C.ALL_TILT_INDICES)
        if names != want:
            return f"member list {names} != expected {want}"
        bad = zf.testzip()
        if bad is not None:
            return f"CRC-32 failure in member {bad}"
        for k in C.SELECTED_TILT_INDICES:
            buf = zf.read(C.member_name(k))
            if buf[:8] != b"\x89HDF\r\n\x1a\n":
                return f"{C.member_name(k)} is not an HDF5 file"
            try:
                C.check_tilt_label(buf, k)
            except C.CubeError as exc:
                return str(exc)
    return None


def main() -> int:
    path = sys.argv[1]
    size = int(sys.argv[2]) if len(sys.argv) > 2 else C.ZIP_SIZE
    sha = sys.argv[3] if len(sys.argv) > 3 else C.ZIP_SHA256
    err = check(path, size, sha)
    if err:
        print(f"INVALID {path}: {err}", file=sys.stderr)
        return 1
    print(f"valid {path}: {size} bytes sha256={sha}, 37 members CRC-ok, selected members are HDF5 with matching tilt labels")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
