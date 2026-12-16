#!/usr/bin/env python3
"""Semantic validation of the downloaded SHD resources.

Usage:
  validate_download.py readme <path>
  validate_download.py md5sums <path>
  validate_download.py gz <split> <path>

`gz` checks the pinned size and md5, the gzip member header, the trailer ISIZE,
and that the first decompressed bytes are an HDF5 superblock v0 whose
end-of-file address equals the pinned decompressed size.
"""
from __future__ import annotations

import hashlib
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import LICENSE_SENTENCE, README_SHA256, SPLITS  # noqa: E402


def fail(message: str) -> None:
    raise SystemExit(f"FATAL: {message}")


def digest(path: Path, name: str) -> str:
    h = hashlib.new(name)
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def check_readme(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    if digest(path, "sha256") != README_SHA256:
        fail(f"README.md sha256 changed: {digest(path, 'sha256')}")
    if LICENSE_SENTENCE not in text:
        fail("README.md no longer states the CC BY 4.0 license")
    if "Spiking Heidelberg Digits (SHD)" not in text:
        fail("README.md does not describe SHD")
    print("readme=ok license=CC-BY-4.0")


def check_md5sums(path: Path) -> None:
    listed = {}
    for line in path.read_text(encoding="ascii").splitlines():
        parts = line.split()
        if len(parts) == 2:
            listed[parts[1]] = parts[0].lower()
    for split, info in SPLITS.items():
        if listed.get(info["gz_name"]) != info["gz_md5"]:
            fail(f"md5sums.txt entry for {info['gz_name']} changed: {listed.get(info['gz_name'])}")
    print("md5sums=ok")


def check_gz(split: str, path: Path) -> None:
    info = SPLITS[split]
    size = path.stat().st_size
    if size != info["gz_size"]:
        fail(f"{path.name}: size {size} != pinned {info['gz_size']}")
    md5 = digest(path, "md5")
    if md5 != info["gz_md5"]:
        fail(f"{path.name}: md5 {md5} != pinned {info['gz_md5']}")
    with path.open("rb") as handle:
        head = handle.read(1 << 16)
        handle.seek(size - 4)
        isize = struct.unpack("<I", handle.read(4))[0]
    if head[:3] != b"\x1f\x8b\x08":
        fail(f"{path.name}: not a gzip deflate member")
    if isize != info["isize"] % (1 << 32):
        fail(f"{path.name}: gzip ISIZE {isize} != pinned {info['isize']}")
    inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
    start = inflater.decompress(head, 4096)
    if start[:8] != b"\x89HDF\r\n\x1a\n" or start[8] != 0:
        fail(f"{path.name}: decompressed payload is not an HDF5 superblock v0")
    eof = struct.unpack_from("<Q", start, 40)[0]
    if eof != info["isize"]:
        fail(f"{path.name}: HDF5 end-of-file address {eof} != pinned {info['isize']}")
    print(f"gz=ok split={split} size={size} md5={md5} isize={isize}")


def main() -> None:
    if len(sys.argv) < 3:
        fail(__doc__)
    kind = sys.argv[1]
    if kind == "readme":
        check_readme(Path(sys.argv[2]))
    elif kind == "md5sums":
        check_md5sums(Path(sys.argv[2]))
    elif kind == "gz" and len(sys.argv) == 4 and sys.argv[2] in SPLITS:
        check_gz(sys.argv[2], Path(sys.argv[3]))
    else:
        fail(__doc__)


if __name__ == "__main__":
    main()
