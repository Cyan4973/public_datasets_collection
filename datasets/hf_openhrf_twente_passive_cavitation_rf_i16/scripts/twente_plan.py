#!/usr/bin/env python3
"""Resolve the frame/chunk plan of the 19 twente-cavitation files from cached metadata blocks.

Usage:
  twente_plan.py missing <files.tsv> <meta_dir>
      Print "<file>\t<block>\t<start>\t<end>" for every 1 MiB metadata block
      still needed (one dependency level per call); prints nothing once every
      file resolves. In the authoring probe each file needed exactly two
      blocks: block 0 (superblock, object headers, group B-trees, heaps and
      the whole raw_data chunk B-tree) and the last block (end-of-file group
      symbol nodes / heaps).
  twente_plan.py plan <files.tsv> <meta_dir> <plan.tsv> <files.json>
      Validate every file's header against the pins and write the chunk plan
      (file, frame, chunk address, stored size) plus per-file metadata.

The parser never touches the network: download.sh fetches the printed blocks
with curl and calls ``missing`` again.

raw_data is (400 frames, 1 transmit, 16384 axial samples, 128 elements, 1)
int16, chunked (1, 1, 16384, 128, 1): one chunk = one whole passive receive
frame. Every file contributes the same evenly spaced frames FRAMES (centres of
six equal 400/6-frame intervals), so the selection is identical per file.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import zea_h5 as z  # noqa: E402

BLOCK_SIZE = 1 << 20
N_FILES = 19
N_FRAMES = 400
N_AX = 16384
N_EL = 128
FRAME_VALUES = N_AX * N_EL                 # 2,097,152
CHUNK_NBYTES = FRAME_VALUES * 2            # 4,194,304
FRAMES = tuple(int((2 * k + 1) * N_FRAMES / 12) for k in range(6))   # (33, 100, 166, 233, 300, 366)
FS_HZ = 27777778.0                         # float32 value stored in scan/sampling_frequency
PROBE_FC_HZ = 7240000.0                    # probe/probe_center_frequency
RX_FC_HZ = 7352941.0                       # scan/center_frequency
BLOSC_CD = (2, 2, 2, CHUNK_NBYTES, 7, 2, 5)  # filter v2, blosc v2, typesize 2, chunk bytes, clevel 7, bitshuffle, zstd
NAME_RE = re.compile(r"cavitation_bubbles_(\d+)kPa_(01|05|2)mL_per_min\.hdf5")
FLOW_CODE = {"01": "0.1", "05": "0.5", "2": "2"}


def read_files(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        name, size, sha, pressure, flow = line.split("\t")
        m = NAME_RE.fullmatch(name)
        if not m or int(m.group(1)) != int(pressure) or FLOW_CODE[m.group(2)] != flow:
            raise z.H5Error(f"files.tsv row {name}: name does not match pressure {pressure} / flow {flow}")
        rows.append({"file": name, "size": int(size), "lfs_sha256": sha,
                     "pressure_kpa": int(pressure), "flow_ml_per_min": flow})
    if len(rows) != N_FILES:
        raise z.H5Error(f"files.tsv holds {len(rows)} files, expected {N_FILES}")
    return rows


def resolve(entry: dict, meta_dir: Path) -> dict:
    stem = entry["file"].removesuffix(".hdf5")
    store = z.BlockStore(meta_dir / stem, entry["size"], BLOCK_SIZE)
    zf = z.ZeaFile(store)                  # superblock checksum + EOF == pinned size
    fs = zf.scalar_f32("tracks/track_0/scan/sampling_frequency")
    fc = zf.scalar_f32("tracks/track_0/scan/center_frequency")
    pfc = zf.scalar_f32("probe/probe_center_frequency")
    if (fs, fc, pfc) != (FS_HZ, RX_FC_HZ, PROBE_FC_HZ):
        raise z.H5Error(f"{entry['file']}: fs/fc/probe fc {fs}/{fc}/{pfc} != {FS_HZ}/{RX_FC_HZ}/{PROBE_FC_HZ}")
    info = zf.dataset("tracks/track_0/data/raw_data")
    shape = (N_FRAMES, 1, N_AX, N_EL, 1)
    if info.get("shape") != shape:
        raise z.H5Error(f"{entry['file']}: raw_data shape {info.get('shape')} != {shape}")
    if info.get("layout") != 2 or info.get("chunk") != (1, 1, N_AX, N_EL, 1, 2):
        raise z.H5Error(f"{entry['file']}: raw_data chunking {info.get('chunk')} unexpected")
    # fixed-point, 2 bytes, little-endian (bit 0 clear), signed (bit 3 set)
    if info["dtype_class"] != 0 or info["dtype_size"] != 2 or info["dtype_flags"] & 0x09 != 0x08:
        raise z.H5Error(f"{entry['file']}: raw_data dtype is not little-endian int16")
    filters = info.get("filters") or []
    if len(filters) != 1 or filters[0][0] != z.BLOSC_FILTER_ID or filters[0][2] != BLOSC_CD:
        raise z.H5Error(f"{entry['file']}: filter pipeline {filters} unexpected")
    chunks = []
    for frame in FRAMES:
        addr, size, mask = zf.find_chunk(info, (frame, 0, 0, 0, 0))
        if mask != 0:
            raise z.H5Error(f"{entry['file']}: frame {frame} filter mask {mask}")
        if not 16 < size <= CHUNK_NBYTES + 4096 or addr + size > entry["size"]:
            raise z.H5Error(f"{entry['file']}: frame {frame} chunk size {size} at {addr} implausible")
        chunks.append({"frame": frame, "addr": addr, "size": size})
    return {"file": entry["file"], "pressure_kpa": entry["pressure_kpa"],
            "flow_ml_per_min": entry["flow_ml_per_min"], "sampling_frequency_hz": fs,
            "center_frequency_hz": fc, "probe_center_frequency_hz": pfc,
            "shape": list(shape), "chunk_nbytes": CHUNK_NBYTES, "chunks": chunks}


def cmd_missing(files_path: Path, meta_dir: Path) -> int:
    for entry in read_files(files_path):
        stem = entry["file"].removesuffix(".hdf5")
        (meta_dir / stem).mkdir(parents=True, exist_ok=True)
        try:
            resolve(entry, meta_dir)
        except z.MissingBlock as missing:
            start = missing.index * BLOCK_SIZE
            end = min(entry["size"], start + BLOCK_SIZE) - 1
            print(f"{entry['file']}\t{missing.index}\t{start}\t{end}")
    return 0


def cmd_plan(files_path: Path, meta_dir: Path, plan_path: Path, json_path: Path) -> int:
    resolved = []
    lines = ["# file\tframe\tchunk_addr\tchunk_size"]
    for entry in read_files(files_path):
        r = resolve(entry, meta_dir)
        resolved.append(r)
        for c in r["chunks"]:
            lines.append(f"{entry['file']}\t{c['frame']}\t{c['addr']}\t{c['size']}")
    keys = [(row.split("\t")[0], row.split("\t")[2]) for row in lines[1:]]
    if len(set(keys)) != len(keys):
        raise z.H5Error("duplicate chunk addresses in plan")
    plan_path.write_text("\n".join(lines) + "\n")
    json_path.write_text(json.dumps(resolved, indent=1) + "\n")
    print(f"plan: {len(resolved)} files, {len(lines) - 1} chunks, "
          f"{sum(c['size'] for r in resolved for c in r['chunks'])} stored bytes")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) == 4 and argv[1] == "missing":
        return cmd_missing(Path(argv[2]), Path(argv[3]))
    if len(argv) == 6 and argv[1] == "plan":
        return cmd_plan(Path(argv[2]), Path(argv[3]), Path(argv[4]), Path(argv[5]))
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
