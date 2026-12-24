#!/usr/bin/env python3
"""Semantic checks of what download.sh fetched (no network access here).

  check_download.py listing <files.tsv> <tree.json>
      the weizmann-sampl data/ folder at the pinned revision lists exactly the
      30 pinned HDF5 files (29 used + 30_1.hdf5, excluded), each with the
      pinned size and LFS sha256
  check_download.py readme <README.md>
      the subset card still declares CC BY 4.0, the contributors, the
      Verasonics Vantage 128 / L11-5v acquisition, 31.25 MHz sampling and the
      raw_data layout
  check_download.py block <file> <expected_len>
  check_download.py chunk <file> <expected_size>
      a fetched raw_data chunk is a complete blosc1 frame (version 2, flags
      0x94, typesize 2, nbytes 8,355,840, blocks tiling the frame exactly)
  check_download.py screen <download_dir>
      decode every planned chunk not screened yet and apply the shared content
      rules (common.py). A chunk that breaks a rule, or decodes to the same
      values as an already kept chunk, is a dropped frame: it is moved to
      rejected/ and appended to dropped.tsv, so the next planning round picks
      the following frame. Prints "dropped <n>" (n new drops this pass).
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import zea_h5 as z  # noqa: E402
import weizmann_plan as wp  # noqa: E402
import common as c  # noqa: E402


def fail(msg: str) -> int:
    print(f"CHECK FAIL: {msg}", file=sys.stderr)
    return 1


def listing(files_path: Path, tree_path: Path) -> int:
    tree = json.loads(tree_path.read_text())
    listed = {e["path"].rsplit("/", 1)[-1]: e for e in tree if e.get("type") == "file"}
    pins = wp.read_files(files_path, include_excluded=True)
    for p in pins:
        e = listed.get(p["file"])
        if e is None:
            return fail(f"{p['file']} not listed at the pinned revision")
        if e.get("size") != p["size"] or (e.get("lfs") or {}).get("oid") != p["lfs_sha256"]:
            return fail(f"{p['file']}: listed size/oid {e.get('size')}/{(e.get('lfs') or {}).get('oid')} != pins")
    hdf5 = sorted(n for n in listed if n.endswith(".hdf5"))
    if hdf5 != sorted(p["file"] for p in pins):
        return fail(f"listed HDF5 files differ from the 30 pins: {hdf5}")
    used = [p for p in pins if p["use"] == "use"]
    print(f"listing ok: {len(pins)} pinned files ({len(used)} used, "
          f"{sum(p['size'] for p in used)} bytes upstream, range-read only)")
    return 0


README_NEEDLES = (
    "license: cc-by-4.0",
    "Creative Commons Attribution 4.0 International (CC BY 4.0)",
    "Retain attribution and identify modifications when reusing the data.",
    "Yonina C. Eldar", "Adi Wegerhoff", "Ditza Auerbach",
    "Verasonics Vantage 128", "L11-5v", "center frequency 7.6 MHz",
    "RF sampling frequency 31.25 MHz",
    "(nframes, 128, 2176, 128, 1)",
    "the axial dimension is 2176 in 29 of the 30 acquisitions",
    "dropped frames",
    "IRB-approved",
)


def readme(path: Path) -> int:
    text = path.read_text(encoding="utf-8", errors="replace")
    for needle in README_NEEDLES:
        if needle not in text:
            return fail(f"weizmann-sampl README lacks {needle!r}")
    print("readme ok: CC BY 4.0, Eldar / Wegerhoff / Auerbach, Vantage 128 + L11-5v, 31.25 MHz, "
          "raw_data (nframes,128,2176,128,1)")
    return 0


def block(path: Path, expected: int) -> int:
    size = path.stat().st_size
    if size != expected:
        return fail(f"{path.name}: {size} bytes, expected {expected}")
    return 0


def chunk(path: Path, expected_size: int) -> int:
    data = path.read_bytes()
    nbytes = wp.CHUNK_NBYTES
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


def screen(download_dir: Path) -> int:
    screened_path = download_dir / "screened.tsv"
    dropped_path = download_dir / "dropped.tsv"
    rejected = download_dir / "rejected"
    rejected.mkdir(exist_ok=True)
    screened = {}
    if screened_path.is_file():
        for line in screened_path.read_text().splitlines():
            if line and not line.startswith("#"):
                name, chunk_sha, decoded_sha = line.split("\t")
                screened[name] = (chunk_sha, decoded_sha)
    kept_decoded = {}
    new_drops = 0
    rows = [l.split("\t") for l in (download_dir / "plan.tsv").read_text().splitlines()
            if l and not l.startswith("#")]
    for name_file, base, frame, addr, size in rows:
        name = c.chunk_name(name_file, int(frame))
        path = download_dir / "chunks" / f"{name}.blosc"
        data = path.read_bytes()
        if len(data) != int(size):
            return fail(f"{name}: chunk file {len(data)} bytes != planned {size}")
        chunk_sha = hashlib.sha256(data).hexdigest()
        if name in screened and screened[name][0] == chunk_sha:
            decoded_sha = screened[name][1]
            if decoded_sha in kept_decoded:
                return fail(f"{name}: screened chunk duplicates {kept_decoded[decoded_sha]}")
            kept_decoded[decoded_sha] = name
            continue
        decoded = z.blosc_decode(data, wp.CHUNK_NBYTES)
        decoded_sha = hashlib.sha256(decoded).hexdigest()
        problems = c.rule_problems(c.chunk_stats(decoded))
        if decoded_sha in kept_decoded:
            problems.append(f"same values as {kept_decoded[decoded_sha]}")
        if problems:
            reason = "; ".join(problems)
            print(f"DROPPED {name} (base frame {base}): {reason}")
            path.rename(rejected / path.name)
            with dropped_path.open("a") as fh:
                fh.write(f"{name_file}\t{frame}\t{reason}\n")
            new_drops += 1
            continue
        kept_decoded[decoded_sha] = name
        with screened_path.open("a") as fh:
            fh.write(f"{name}\t{chunk_sha}\t{decoded_sha}\n")
    print(f"dropped {new_drops}")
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
    if len(argv) == 3 and argv[1] == "screen":
        return screen(Path(argv[2]))
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
