#!/usr/bin/env python3
"""Semantic payload check used by download.sh: one downloaded FEI TIFF must
have the pinned size and sha256, the documented TIFF layout, and an FEI INI
naming the ETD detector, ResolutionX/Y 2048/1768 and DatabarHeight 119.

usage: check_tiff.py <file> <tif_size> <tif_sha256> <label>
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sem_common as C  # noqa: E402


def main() -> int:
    path, size, sha, label = Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3], sys.argv[4]
    got = path.stat().st_size
    if got != size:
        print(f"REJECT {label}: size {got} != pinned {size}", file=sys.stderr)
        return 1
    digest = C.sha256_file(path)
    if digest != sha:
        print(f"REJECT {label}: sha256 {digest} != pinned {sha}", file=sys.stderr)
        return 1
    try:
        _offs, ini = C.check_layout(path.read_bytes(), label)
    except C.TiffError as exc:
        print(f"REJECT {label}: {exc}", file=sys.stderr)
        return 1
    print(f"ok {label}: {size} B sha256 ok, ETD, 2048x1768+119, pixel {ini[('Scan', 'PixelWidth')]} m")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
