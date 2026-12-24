#!/usr/bin/env python3
"""Resolve the chunk plan of the 29 weizmann-sampl files from cached HDF5 metadata blocks.

Usage:
  weizmann_plan.py missing <files.tsv> <meta_dir> <dropped.tsv>
      Print "<file>\t<block>\t<start>\t<end>" for every 64 KiB metadata block
      still needed (one dependency level per call); prints nothing once every
      file and every target chunk resolves. The raw_data chunk B-tree nodes
      are interleaved with the data, so a chunk lookup needs a few scattered
      blocks (authoring probe: 0-5 blocks per file).
  weizmann_plan.py plan <files.tsv> <meta_dir> <dropped.tsv> <plan.tsv> <files.json>
      Validate every file's header against the pins and write the chunk plan
      (file, base frame, frame, chunk address, stored size) plus per-file
      metadata (no subject metadata is read).

raw_data is (n_frames, 128 transmits, 2176 axial samples, 128 elements, 1)
int16, chunked (1, 15, 2176, 128, 1): one chunk = 15 consecutive focused
transmit events of one frame. Every sample is transmit chunk TX_CHUNK (= 4,
transmits 60..74, the centre of the 128-beam sweep) of one frame.

Frame rule (deterministic): base frames floor(k * n_frames / 4), k = 1, 2, 3.
A frame listed in dropped.tsv (a Verasonics transfer drop or degenerate
chunk found by check_download.py screen) is replaced by the next frame not
listed, at most MAX_SKIP frames past its base.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import zea_h5 as z  # noqa: E402

BLOCK_SIZE = 1 << 16
N_FILES_TOTAL = 30
N_FILES = 29
EXCLUDED = {"30_1.hdf5": "exclude_nax2048"}
N_TX = 128
N_AX = 2176
N_EL = 128
TX_PER_CHUNK = 15
TX_CHUNK = 4
TX_START = TX_CHUNK * TX_PER_CHUNK                  # 60
CHUNK_VALUES = TX_PER_CHUNK * N_AX * N_EL           # 4,177,920
CHUNK_NBYTES = CHUNK_VALUES * 2                     # 8,355,840
FRACTIONS = (1, 2, 3)                               # base frame = n_frames * k // 4
MAX_SKIP = 16
FS_HZ = 31250000.0                                  # scan/sampling_frequency (float32)
FC_HZ = 7600000.0                                   # scan/center_frequency
PROBE_FC_HZ = 7600000.0                             # probe/probe_center_frequency
DEMOD_HZ = 7812500.0                                # scan/demodulation_frequency
BLOSC_CD = (2, 2, 2, CHUNK_NBYTES, 7, 2, 5)         # filter v2, blosc v2, typesize 2, chunk bytes, clevel 7, bitshuffle, zstd
MIN_FRAMES = 4 * MAX_SKIP                           # keeps the three fallback windows disjoint


def read_files(path: Path, include_excluded: bool = False) -> list[dict]:
    rows = []
    for line in path.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        name, size, sha, use = line.split("\t")
        if use != "use" and EXCLUDED.get(name) != use:
            raise z.H5Error(f"files.tsv row {name}: unexpected use {use!r}")
        if use == "use" or include_excluded:
            rows.append({"file": name, "size": int(size), "lfs_sha256": sha, "use": use})
    n_use = sum(r["use"] == "use" for r in rows)
    if n_use != N_FILES or (include_excluded and len(rows) != N_FILES_TOTAL):
        raise z.H5Error(f"files.tsv holds {n_use} used files, expected {N_FILES}")
    return rows


def read_dropped(path: Path) -> dict[str, set[int]]:
    out: dict[str, set[int]] = {}
    if path.is_file():
        for line in path.read_text().splitlines():
            if not line or line.startswith("#"):
                continue
            name, frame = line.split("\t")[:2]
            out.setdefault(name, set()).add(int(frame))
    return out


def targets(n_frames: int, dropped: set[int]) -> list[tuple[int, int]]:
    """[(base_frame, frame)] by the deterministic frame rule."""
    out = []
    for k in FRACTIONS:
        base = n_frames * k // 4
        for frame in range(base, min(base + MAX_SKIP, n_frames)):
            if frame not in dropped:
                out.append((base, frame))
                break
        else:
            raise z.H5Error(f"no usable frame within {MAX_SKIP} frames of base {base}")
    return out


def resolve(entry: dict, meta_dir: Path, dropped: set[int]) -> dict:
    stem = entry["file"].removesuffix(".hdf5")
    store = z.BlockStore(meta_dir / stem, entry["size"], BLOCK_SIZE)
    zf = z.ZeaFile(store)                  # superblock checksum + EOF == pinned size
    fs = zf.scalar_f32("tracks/track_0/scan/sampling_frequency")
    fc = zf.scalar_f32("tracks/track_0/scan/center_frequency")
    pfc = zf.scalar_f32("probe/probe_center_frequency")
    dmf = zf.scalar_f32("tracks/track_0/scan/demodulation_frequency")
    if (fs, fc, pfc, dmf) != (FS_HZ, FC_HZ, PROBE_FC_HZ, DEMOD_HZ):
        raise z.H5Error(f"{entry['file']}: fs/fc/probe fc/demod {fs}/{fc}/{pfc}/{dmf} unexpected")
    info = zf.dataset("tracks/track_0/data/raw_data")
    shape = info.get("shape") or ()
    if len(shape) != 5 or shape[1:] != (N_TX, N_AX, N_EL, 1) or shape[0] < MIN_FRAMES:
        raise z.H5Error(f"{entry['file']}: raw_data shape {shape} out of plan")
    if info.get("layout") != 2 or info.get("chunk") != (1, TX_PER_CHUNK, N_AX, N_EL, 1, 2):
        raise z.H5Error(f"{entry['file']}: raw_data chunking {info.get('chunk')} unexpected")
    # fixed-point, 2 bytes, little-endian (bit 0 clear), signed (bit 3 set)
    if info["dtype_class"] != 0 or info["dtype_size"] != 2 or info["dtype_flags"] & 0x09 != 0x08:
        raise z.H5Error(f"{entry['file']}: raw_data dtype is not little-endian int16")
    filters = info.get("filters") or []
    if len(filters) != 1 or filters[0][0] != z.BLOSC_FILTER_ID or filters[0][2] != BLOSC_CD:
        raise z.H5Error(f"{entry['file']}: filter pipeline {filters} unexpected")
    n_frames = shape[0]
    chunks = []
    for base, frame in targets(n_frames, dropped):
        addr, size, mask = zf.find_chunk(info, (frame, TX_START, 0, 0, 0))
        if mask != 0:
            raise z.H5Error(f"{entry['file']}: frame {frame} filter mask {mask}")
        if not 16 < size <= CHUNK_NBYTES + 4096 or addr + size > entry["size"]:
            raise z.H5Error(f"{entry['file']}: frame {frame} chunk size {size} at {addr} implausible")
        chunks.append({"base_frame": base, "frame": frame, "addr": addr, "size": size})
    return {"file": entry["file"], "n_frames": n_frames, "sampling_frequency_hz": fs,
            "center_frequency_hz": fc, "probe_center_frequency_hz": pfc,
            "demodulation_frequency_hz": dmf, "shape": list(shape),
            "chunk_shape": [1, TX_PER_CHUNK, N_AX, N_EL, 1], "chunk_nbytes": CHUNK_NBYTES,
            "transmit_start": TX_START, "chunks": chunks}


def cmd_missing(files_path: Path, meta_dir: Path, dropped_path: Path) -> int:
    dropped = read_dropped(dropped_path)
    for entry in read_files(files_path):
        stem = entry["file"].removesuffix(".hdf5")
        (meta_dir / stem).mkdir(parents=True, exist_ok=True)
        try:
            resolve(entry, meta_dir, dropped.get(entry["file"], set()))
        except z.MissingBlock as missing:
            start = missing.index * BLOCK_SIZE
            end = min(entry["size"], start + BLOCK_SIZE) - 1
            print(f"{entry['file']}\t{missing.index}\t{start}\t{end}")
    return 0


def cmd_plan(files_path: Path, meta_dir: Path, dropped_path: Path, plan_path: Path, json_path: Path) -> int:
    dropped = read_dropped(dropped_path)
    resolved = []
    lines = ["# file\tbase_frame\tframe\tchunk_addr\tchunk_size"]
    for entry in read_files(files_path):
        r = resolve(entry, meta_dir, dropped.get(entry["file"], set()))
        resolved.append(r)
        for c in r["chunks"]:
            lines.append(f"{entry['file']}\t{c['base_frame']}\t{c['frame']}\t{c['addr']}\t{c['size']}")
    keys = [(row.split("\t")[0], row.split("\t")[3]) for row in lines[1:]]
    if len(set(keys)) != len(keys):
        raise z.H5Error("duplicate chunk addresses in plan")
    plan_path.write_text("\n".join(lines) + "\n")
    json_path.write_text(json.dumps(resolved, indent=1) + "\n")
    print(f"plan: {len(resolved)} files, {len(lines) - 1} chunks, "
          f"{sum(c['size'] for r in resolved for c in r['chunks'])} stored bytes, "
          f"frames per file {min(r['n_frames'] for r in resolved)}..{max(r['n_frames'] for r in resolved)}")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) == 5 and argv[1] == "missing":
        return cmd_missing(Path(argv[2]), Path(argv[3]), Path(argv[4]))
    if len(argv) == 7 and argv[1] == "plan":
        return cmd_plan(Path(argv[2]), Path(argv[3]), Path(argv[4]), Path(argv[5]), Path(argv[6]))
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
