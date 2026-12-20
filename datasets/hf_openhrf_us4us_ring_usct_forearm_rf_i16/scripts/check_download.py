#!/usr/bin/env python3
"""Semantic checks of what download.sh fetched (no network access here).

  check_download.py listing <files.tsv> <tree.json>
      every pinned forearm file is listed at the pinned revision with the
      pinned size and LFS sha256, and the folder holds the 18 expected files
  check_download.py readme <README.md>
      the us4us card still declares CC BY 4.0, the us4R / ring-probe
      acquisition scheme, and the damaged-element list
  check_download.py block <file> <expected_len>
  check_download.py chunk <file> <expected_size>
      a fetched raw_data chunk is a complete blosc1 frame (version 2, flags
      0x94, typesize 2, nbytes 8,181,760, blocks tiling the frame exactly)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import zea_h5 as z  # noqa: E402
import us4us_plan as up  # noqa: E402

N_FILES = 16
N_LISTED_HDF5 = 18     # 16 forearm files + yezitronix phantom + reference_water (both excluded)


def fail(msg: str) -> int:
    print(f"CHECK FAIL: {msg}", file=sys.stderr)
    return 1


def listing(files_path: Path, tree_path: Path) -> int:
    tree = json.loads(tree_path.read_text())
    listed = {e["path"].rsplit("/", 1)[-1]: e for e in tree if e.get("type") == "file"}
    pins = up.read_files(files_path)
    if len(pins) != N_FILES:
        return fail(f"{len(pins)} pinned files, expected {N_FILES}")
    for p in pins:
        e = listed.get(p["file"])
        if e is None:
            return fail(f"{p['file']} not listed at the pinned revision")
        if e.get("size") != p["size"] or (e.get("lfs") or {}).get("oid") != p["lfs_sha256"]:
            return fail(f"{p['file']}: listed size/oid {e.get('size')}/{(e.get('lfs') or {}).get('oid')} != pins")
    hdf5 = sorted(n for n in listed if n.endswith(".hdf5"))
    if len(hdf5) != N_LISTED_HDF5:
        return fail(f"{len(hdf5)} HDF5 files listed, expected {N_LISTED_HDF5}: {hdf5}")
    print(f"listing ok: {N_FILES} pinned forearm files of {len(hdf5)} listed, "
          f"{sum(p['size'] for p in pins)} bytes upstream (range-read only)")
    return 0


def readme(path: Path) -> int:
    text = path.read_text(encoding="utf-8", errors="replace")
    for needle in ("license: cc-by-4.0", "Creative Commons Attribution 4.0 International",
                   "us4R", "Draminski ring probe", "number of elements: 1024", "sampling rate: 8125000.0",
                   "1024 subsequent single-element transmissions", "512-element aperture",
                   "8 healthy volunteers", "[367, 409, 457, 764, 775, 776, 368, 390, 470, 739, 792]"):
        if needle not in text:
            return fail(f"us4us README lacks {needle!r}")
    print("readme ok: CC BY 4.0, us4R + Draminski 1024-element ring, 8.125 MHz, damaged-element list unchanged")
    return 0


def block(path: Path, expected: int) -> int:
    size = path.stat().st_size
    if size != expected:
        return fail(f"{path.name}: {size} bytes, expected {expected}")
    return 0


def chunk(path: Path, expected_size: int) -> int:
    data = path.read_bytes()
    nbytes = up.CHUNK_NBYTES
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
