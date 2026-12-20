#!/usr/bin/env python3
"""Resolve the chunk plan of the 16 us4us forearm files from cached metadata blocks.

Usage:
  us4us_plan.py missing <files.tsv> <meta_dir>
      Print "<file>\t<block>\t<start>\t<end>" for every 16 KiB metadata block
      still needed (one dependency level per call); prints nothing once every
      file resolves.
  us4us_plan.py plan <files.tsv> <meta_dir> <plan.tsv> <files.json>
      Validate every file's header against the pins and write the chunk plan
      (file, slice, chunk index, first transmit, chunk address, stored size)
      plus per-file metadata (numbers only; no subject strings are written).

The parser never touches the network: download.sh fetches the printed blocks
with curl and calls ``missing`` again.

Chunk plan: raw_data (10 slices, 1024 transmits, 470 samples, 512 receivers, 1)
is chunked (1, 17, 470, 512, 1): one chunk = 17 consecutive whole transmit
events of one slice. Per file, slices SLICES; for slice position k of file i
the chunk is ALLOWED[(3*i + 17*k) % len(ALLOWED)], where ALLOWED is the full
chunks 0..59 (the last chunk, transmits 1020-1023, is partial) minus every
chunk that contains a transmitter the dataset card lists as damaged (those
events carry no transmitted pulse: max |x| ~44, ~20 distinct values).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import zea_h5 as z  # noqa: E402

BLOCK_SIZE = 16384
N_SLICES = 10
N_TX = 1024
N_T = 470
N_RX = 512
TX_PER_CHUNK = 17
CHUNK_NBYTES = TX_PER_CHUNK * N_T * N_RX * 2           # 8,181,760
EVENT_NBYTES = N_T * N_RX * 2                          # 481,280
SLICES = (1, 4, 7)
DAMAGED = (367, 368, 390, 409, 457, 470, 739, 764, 775, 776, 792)   # us4us README "Known Issues"
FULL_CHUNKS = N_TX // TX_PER_CHUNK                     # 60 full chunks; chunk 60 holds 4 transmits
ALLOWED = [c for c in range(FULL_CHUNKS)
           if not any(c * TX_PER_CHUNK <= d < (c + 1) * TX_PER_CHUNK for d in DAMAGED)]
PROBE_NAME = "usct"
FS_HZ = 8125000.0
FC_HZ = 2000000.0
BLOSC_CD = (2, 2, 2, CHUNK_NBYTES, 7, 2, 5)  # filter v2, blosc v2, typesize 2, chunk bytes, clevel 7, bitshuffle, zstd


def read_files(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        name, size, sha = line.split("\t")
        rows.append({"file": name, "size": int(size), "lfs_sha256": sha})
    return rows


def planned_chunks(file_index: int) -> list[tuple[int, int]]:
    """(slice, chunk index) pairs for the file at position file_index of files.tsv."""
    return [(s, ALLOWED[(3 * file_index + 17 * k) % len(ALLOWED)]) for k, s in enumerate(SLICES)]


def resolve(entry: dict, file_index: int, meta_dir: Path) -> dict:
    stem = entry["file"].removesuffix(".hdf5")
    store = z.BlockStore(meta_dir / stem, entry["size"], BLOCK_SIZE)
    zf = z.ZeaFile(store)
    probe = zf.scalar_string("probe/name")
    if probe != PROBE_NAME:
        raise z.H5Error(f"{entry['file']}: probe/name {probe!r} != {PROBE_NAME!r}")
    # Checked, never copied: the file must be an in-vivo human acquisition whose
    # subject id matches its file name (excludes the phantom and water files).
    if zf.scalar_string("metadata/subject/type") != "human":
        raise z.H5Error(f"{entry['file']}: metadata/subject/type is not 'human'")
    if zf.scalar_string("metadata/subject/id") != stem:
        raise z.H5Error(f"{entry['file']}: metadata/subject/id does not match the file name")
    pfc = zf.scalar_f32("probe/probe_center_frequency")
    fs = zf.scalar_f32("tracks/track_0/scan/sampling_frequency")
    fc = zf.scalar_f32("tracks/track_0/scan/center_frequency")
    if fs != FS_HZ or fc != FC_HZ or pfc != FC_HZ:
        raise z.H5Error(f"{entry['file']}: fs/fc/probe fc {fs}/{fc}/{pfc} != {FS_HZ}/{FC_HZ}")
    info = zf.dataset("tracks/track_0/data/raw_data")
    shape = (N_SLICES, N_TX, N_T, N_RX, 1)
    if info.get("shape") != shape:
        raise z.H5Error(f"{entry['file']}: raw_data shape {info.get('shape')} != {shape}")
    if info.get("layout") != 2 or info.get("chunk") != (1, TX_PER_CHUNK, N_T, N_RX, 1, 2):
        raise z.H5Error(f"{entry['file']}: raw_data chunking {info.get('chunk')} unexpected")
    # fixed-point, 2 bytes, little-endian (bit 0 clear), signed (bit 3 set)
    if info["dtype_class"] != 0 or info["dtype_size"] != 2 or info["dtype_flags"] & 0x09 != 0x08:
        raise z.H5Error(f"{entry['file']}: raw_data dtype is not little-endian int16")
    filters = info.get("filters") or []
    if len(filters) != 1 or filters[0][0] != z.BLOSC_FILTER_ID or filters[0][2] != BLOSC_CD:
        raise z.H5Error(f"{entry['file']}: filter pipeline {filters} unexpected")
    chunks = []
    for slice_, chunk_index in planned_chunks(file_index):
        tx0 = chunk_index * TX_PER_CHUNK
        addr, size, mask = zf.find_chunk(info, (slice_, tx0, 0, 0, 0))
        if mask != 0:
            raise z.H5Error(f"{entry['file']}: slice {slice_} chunk {chunk_index} filter mask {mask}")
        if not 0 < size <= CHUNK_NBYTES + 4096 or addr + size > entry["size"]:
            raise z.H5Error(f"{entry['file']}: chunk size {size} at {addr} implausible")
        chunks.append({"slice": slice_, "chunk_index": chunk_index, "tx_start": tx0, "addr": addr, "size": size})
    return {"file": entry["file"], "sampling_frequency_hz": fs, "center_frequency_hz": fc,
            "shape": list(shape), "chunk_nbytes": CHUNK_NBYTES, "chunks": chunks}


def cmd_missing(files_path: Path, meta_dir: Path) -> int:
    for i, entry in enumerate(read_files(files_path)):
        stem = entry["file"].removesuffix(".hdf5")
        (meta_dir / stem).mkdir(parents=True, exist_ok=True)
        try:
            resolve(entry, i, meta_dir)
        except z.MissingBlock as missing:
            start = missing.index * BLOCK_SIZE
            end = min(entry["size"], start + BLOCK_SIZE) - 1
            print(f"{entry['file']}\t{missing.index}\t{start}\t{end}")
    return 0


def cmd_plan(files_path: Path, meta_dir: Path, plan_path: Path, json_path: Path) -> int:
    resolved = []
    lines = ["# file\tslice\tchunk_index\ttx_start\tchunk_addr\tchunk_size"]
    for i, entry in enumerate(read_files(files_path)):
        r = resolve(entry, i, meta_dir)
        resolved.append(r)
        for c in r["chunks"]:
            lines.append(f"{entry['file']}\t{c['slice']}\t{c['chunk_index']}\t{c['tx_start']}\t{c['addr']}\t{c['size']}")
    keys = [(row.split("\t")[0], row.split("\t")[4]) for row in lines[1:]]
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
