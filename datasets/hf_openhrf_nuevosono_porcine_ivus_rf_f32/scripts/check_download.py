#!/usr/bin/env python3
"""Semantic checks of what download.sh fetched (no network access here).

  check_download.py listing <acquisitions.tsv> <tree.json>
      every pinned file is listed at the pinned revision with the pinned size
      and LFS sha256, and the listing holds exactly the 9 pinned HDF5 files
  check_download.py readme <README.md>
      the mosaic-nuevosono card still declares CC BY 4.0 and the IVUS context
  check_download.py block <file> <expected_len>
  check_download.py chunk <file> <expected_size>
      a fetched raw_data chunk is a complete blosc1 frame (version 2, flags
      0x94, typesize 4, nbytes 8,388,608, blocks tiling the frame exactly)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import zea_h5 as z  # noqa: E402
import zea_plan as zp  # noqa: E402

N_ACQ = 9


def fail(msg: str) -> int:
    print(f"CHECK FAIL: {msg}", file=sys.stderr)
    return 1


def listing(acq_path: Path, tree_path: Path) -> int:
    tree = json.loads(tree_path.read_text())
    if not isinstance(tree, list):
        return fail("tree listing is not a JSON list (rate-limited or error page?)")
    listed = {e["path"].rsplit("/", 1)[-1]: e for e in tree if e.get("type") == "file"}
    acqs = zp.read_acquisitions(acq_path)
    if len(acqs) != N_ACQ:
        return fail(f"{len(acqs)} pinned acquisitions, expected {N_ACQ}")
    for a in acqs:
        e = listed.get(a["file"])
        if e is None:
            return fail(f"{a['file']} not listed at the pinned revision")
        if e.get("size") != a["size"] or (e.get("lfs") or {}).get("oid") != a["lfs_sha256"]:
            return fail(f"{a['file']}: listed size/oid {e.get('size')}/{(e.get('lfs') or {}).get('oid')} != pins")
    hdf5 = sorted(n for n in listed if n.endswith(".hdf5"))
    if hdf5 != sorted(a["file"] for a in acqs):
        return fail(f"listed HDF5 files {hdf5} != pinned acquisitions")
    print(f"listing ok: {N_ACQ} pinned acquisitions, {sum(a['size'] for a in acqs)} bytes upstream (range-read only)")
    return 0


def readme(path: Path) -> int:
    text = path.read_text(encoding="utf-8", errors="replace")
    for needle in ("license: cc-by-4.0", "Creative Commons Attribution 4.0 International (CC BY 4.0)",
                   "Single-element IVUS, center frequency 30 MHz, sampling rate 1 GHz",
                   "`[n_frames, n_tx, n_ax, 1, 1]` | float32", "n_ax = 8192", "1010 frames total",
                   "no human subjects"):
        if needle not in text:
            return fail(f"mosaic-nuevosono README lacks {needle!r}")
    print("readme ok: CC BY 4.0, single-element 30 MHz IVUS at 1 GHz, float32 raw_data, n_ax 8192")
    return 0


def block(path: Path, expected: int) -> int:
    size = path.stat().st_size
    if size != expected:
        return fail(f"{path.name}: {size} bytes, expected {expected}")
    return 0


def chunk(path: Path, expected_size: int) -> int:
    data = path.read_bytes()
    if len(data) != expected_size:
        return fail(f"{path.name}: {len(data)} bytes, expected {expected_size}")
    h = z.blosc_header(data)
    if (h["version"], h["flags"], h["typesize"], h["nbytes"], h["cbytes"]) != \
            (2, z.BLOSC_FLAGS, zp.TYPESIZE, zp.CHUNK_NBYTES, expected_size):
        return fail(f"{path.name}: blosc header {h} unexpected")
    if h["blocksize"] <= 0 or h["blocksize"] % (8 * zp.TYPESIZE):
        return fail(f"{path.name}: blocksize {h['blocksize']}")
    nblocks = (zp.CHUNK_NBYTES + h["blocksize"] - 1) // h["blocksize"]
    starts = [int.from_bytes(data[16 + 4 * i:20 + 4 * i], "little") for i in range(nblocks)]
    # Multi-threaded blosc may store blocks in completion order, so the start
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
