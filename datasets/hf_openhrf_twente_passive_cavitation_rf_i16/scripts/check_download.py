#!/usr/bin/env python3
"""Semantic checks of what download.sh fetched (no network access here).

  check_download.py listing <files.tsv> <tree.json>
      the twente-cavitation data/ folder at the pinned revision lists exactly
      the 19 pinned HDF5 files, each with the pinned size and LFS sha256
  check_download.py readme <README.md>
      the subset card still declares CC BY 4.0, the contributors, the
      Verasonics / L11-4v passive acquisition and the raw_data layout
  check_download.py block <file> <expected_len>
  check_download.py chunk <file> <expected_size>
      a fetched raw_data chunk is a complete blosc1 frame (version 2, flags
      0x94, typesize 2, nbytes 4,194,304, blocks tiling the frame exactly)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import zea_h5 as z  # noqa: E402
import twente_plan as tp  # noqa: E402


def fail(msg: str) -> int:
    print(f"CHECK FAIL: {msg}", file=sys.stderr)
    return 1


def listing(files_path: Path, tree_path: Path) -> int:
    tree = json.loads(tree_path.read_text())
    listed = {e["path"].rsplit("/", 1)[-1]: e for e in tree if e.get("type") == "file"}
    pins = tp.read_files(files_path)
    for p in pins:
        e = listed.get(p["file"])
        if e is None:
            return fail(f"{p['file']} not listed at the pinned revision")
        if e.get("size") != p["size"] or (e.get("lfs") or {}).get("oid") != p["lfs_sha256"]:
            return fail(f"{p['file']}: listed size/oid {e.get('size')}/{(e.get('lfs') or {}).get('oid')} != pins")
    hdf5 = sorted(n for n in listed if n.endswith(".hdf5"))
    if hdf5 != sorted(p["file"] for p in pins):
        return fail(f"listed HDF5 files differ from the 19 pins: {hdf5}")
    print(f"listing ok: {len(pins)} pinned files, {sum(p['size'] for p in pins)} bytes upstream (range-read only)")
    return 0


def readme(path: Path) -> int:
    text = path.read_text(encoding="utf-8", errors="replace")
    for needle in ("license: cc-by-4.0", "Creative Commons Attribution 4.0 International (CC BY 4.0)",
                   "Hermen de Roo", "Michel Versluis", "Guillaume Lajoinie",
                   "Verasonics Vantage 256", "L11-4v", "27.778 MHz sampling rate",
                   "(400, 1, 16384, 128, 1)", "This is a passive acquisition",
                   "19 aquisitions of 400 frames each"):
        if needle not in text:
            return fail(f"twente-cavitation README lacks {needle!r}")
    print("readme ok: CC BY 4.0, de Roo / Versluis / Lajoinie, Vantage 256 + L11-4v passive, raw_data (400,1,16384,128,1)")
    return 0


def block(path: Path, expected: int) -> int:
    size = path.stat().st_size
    if size != expected:
        return fail(f"{path.name}: {size} bytes, expected {expected}")
    return 0


def chunk(path: Path, expected_size: int) -> int:
    data = path.read_bytes()
    nbytes = tp.CHUNK_NBYTES
    if len(data) != expected_size:
        return fail(f"{path.name}: {len(data)} bytes, expected {expected_size}")
    h = z.blosc_header(data)
    if (h["version"], h["flags"], h["typesize"], h["nbytes"], h["cbytes"]) != (2, 0x94, 2, nbytes, expected_size):
        return fail(f"{path.name}: blosc header {h} unexpected")
    if h["blocksize"] <= 0 or h["blocksize"] % 16:
        return fail(f"{path.name}: blocksize {h['blocksize']}")
    nblocks = (nbytes + h["blocksize"] - 1) // h["blocksize"]
    starts = [int.from_bytes(data[16 + 4 * i:20 + 4 * i], "little") for i in range(nblocks)]
    # Multi-threaded blosc stores blocks in completion order, so the start
    # table need not be monotonic; the blocks must still tile the frame exactly.
    end = 16 + 4 * nblocks
    for s in sorted(starts):
        if s != end:
            return fail(f"{path.name}: block start {s} != expected {end}")
        csize = int.from_bytes(data[s:s + 4], "little")
        end = s + 4 + csize
    if end != expected_size:
        return fail(f"{path.name}: blocks end at {end}, frame is {expected_size}")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) == 4 and argv[1] == "listing":
        return listing(Path(argv[2]), Path(argv[3]))
    if len(argv) == 3 and argv[1] == "readme":
        return readme(Path(argv[2]))
    if len(argv) == 4 and argv[1] == "block":
        return block(Path(argv[2]), int(argv[3]))
    if len(argv) == 4 and argv[1] == "chunk":
        return chunk(Path(argv[2]), int(argv[3]))
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
