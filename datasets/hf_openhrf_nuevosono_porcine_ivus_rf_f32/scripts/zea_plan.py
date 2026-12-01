#!/usr/bin/env python3
"""Resolve the frame/chunk plan of the NuevoSono IVUS acquisitions from cached metadata blocks.

Usage:
  zea_plan.py missing <acquisitions.tsv> <meta_dir>
      Print "<file>\t<block>\t<start>\t<end>" for every 16 KiB metadata block
      still needed (one dependency level per call); prints nothing once every
      acquisition resolves.
  zea_plan.py plan <acquisitions.tsv> <meta_dir> <plan.tsv> <acquisitions.json>
      Validate every acquisition's header against the pins and write the
      chunk plan (file, frame, first A-line row of the chunk, address, stored
      size, valid rows) plus per-acquisition metadata.

The parser never touches the network: download.sh fetches the printed blocks
with curl and calls ``missing`` again.
"""
from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import zea_h5 as z  # noqa: E402

BLOCK_SIZE = 16384
N_AX = 8192                          # fast-time samples per A-line
CHUNK_ROWS = 256                     # A-lines per HDF5 chunk
TYPESIZE = 4
ROW_BYTES = N_AX * TYPESIZE          # 32,768 bytes per A-line
CHUNK_NBYTES = CHUNK_ROWS * ROW_BYTES  # 8,388,608
PROBE = "NuevoSono IVUS"
FS_HZ = 1.0e9
FC_HZ = 3.0e7
CREDIT = "Mosaic Intelligence - NuevoSono IVUS porcine dataset (CC BY 4.0)"
BLOSC_CD = (2, 2, TYPESIZE, CHUNK_NBYTES, 7, 2, 5)  # filter v2, blosc v2, typesize 4, chunk bytes, clevel 7, bitshuffle, zstd
# IEEE float32 properties: bit offset 0, precision 32, exponent at bit 23 (8 bits),
# mantissa at bit 0 (23 bits), exponent bias 127
F32_PROPS = (0, 32, 23, 8, 0, 23, 127)


def read_acquisitions(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        name, size, sha, frames, n_tx, rotation = line.split("\t")
        rows.append({"file": name, "size": int(size), "lfs_sha256": sha, "n_frames": int(frames),
                     "n_tx": int(n_tx), "rotation": rotation})
    return rows


def frames_per_acquisition(n_tx: int) -> int:
    """4 frames from 360-line acquisitions, 3 from 540-line ones (1,440 vs 1,620 A-lines each)."""
    if n_tx == 360:
        return 4
    if n_tx == 540:
        return 3
    raise z.H5Error(f"n_tx {n_tx} out of scope")


def planned_frames(n_frames: int, n_tx: int) -> list[int]:
    k_max = frames_per_acquisition(n_tx)
    return [n_frames * k // (k_max + 1) for k in range(1, k_max + 1)]


def chunk_rows(n_tx: int) -> list[tuple[int, int]]:
    """(first row, valid rows) of every chunk covering one frame of n_tx A-lines."""
    return [(r, min(CHUNK_ROWS, n_tx - r)) for r in range(0, n_tx, CHUNK_ROWS)]


def resolve(acq: dict, meta_dir: Path) -> dict:
    stem = acq["file"].removesuffix(".hdf5")
    store = z.BlockStore(meta_dir / stem, acq["size"], BLOCK_SIZE)
    zf = z.ZeaFile(store)
    probe = zf.scalar_string("probe/name")
    if probe != PROBE:
        raise z.H5Error(f"{acq['file']}: probe/name {probe!r} != {PROBE!r}")
    credit = zf.scalar_string("metadata/credit")
    if credit != CREDIT:
        raise z.H5Error(f"{acq['file']}: metadata/credit {credit!r} != {CREDIT!r}")
    report = zf.scalar_string("metadata/text_report")
    if report != f"Transducer rotation direction: {acq['rotation']}.":
        raise z.H5Error(f"{acq['file']}: text_report {report!r} disagrees with pinned rotation {acq['rotation']}")
    fs = zf.scalar_f32("tracks/track_0/scan/sampling_frequency")
    fc = zf.scalar_f32("tracks/track_0/scan/center_frequency")
    pfc = zf.scalar_f32("probe/probe_center_frequency")
    if fs != FS_HZ or fc != FC_HZ or pfc != FC_HZ:
        raise z.H5Error(f"{acq['file']}: fs/fc/probe fc {fs}/{fc}/{pfc} != {FS_HZ}/{FC_HZ}")
    info = zf.dataset("tracks/track_0/data/raw_data")
    shape = (acq["n_frames"], acq["n_tx"], N_AX, 1, 1)
    if info.get("shape") != shape:
        raise z.H5Error(f"{acq['file']}: raw_data shape {info.get('shape')} != pinned {shape}")
    if info.get("layout") != 2 or info.get("chunk") != (1, CHUNK_ROWS, N_AX, 1, 1, TYPESIZE):
        raise z.H5Error(f"{acq['file']}: raw_data chunking {info.get('chunk')} unexpected")
    # floating point class 1, 4 bytes, little-endian (bit 0 clear), sign at bit 31
    if info["dtype_class"] != 1 or info["dtype_size"] != 4 or info["dtype_flags"] & 0x01 \
            or (info["dtype_flags"] >> 8) & 0xFF != 31:
        raise z.H5Error(f"{acq['file']}: raw_data dtype is not little-endian float32")
    props = struct.unpack_from("<HHBBBBI", info["dtype_raw"], 8)
    if props != F32_PROPS:
        raise z.H5Error(f"{acq['file']}: float properties {props} != IEEE binary32 {F32_PROPS}")
    filters = info.get("filters") or []
    if len(filters) != 1 or filters[0][0] != z.BLOSC_FILTER_ID or filters[0][2] != BLOSC_CD:
        raise z.H5Error(f"{acq['file']}: filter pipeline {filters} unexpected")
    chunks = []
    for frame in planned_frames(acq["n_frames"], acq["n_tx"]):
        for row0, valid in chunk_rows(acq["n_tx"]):
            addr, size, mask = zf.find_chunk(info, (frame, row0, 0, 0, 0))
            if mask != 0:
                raise z.H5Error(f"{acq['file']}: frame {frame} row {row0} filter mask {mask}")
            if not 16 < size <= CHUNK_NBYTES + 4096 or addr + size > acq["size"]:
                raise z.H5Error(f"{acq['file']}: frame {frame} row {row0} chunk size {size} at {addr} implausible")
            chunks.append({"frame": frame, "row0": row0, "valid_rows": valid, "addr": addr, "size": size})
    return {"file": acq["file"], "probe": probe, "credit": credit, "text_report": report,
            "subject_id": zf.scalar_string("metadata/subject/id"),
            "sampling_frequency_hz": fs, "center_frequency_hz": fc, "shape": list(shape), "chunks": chunks}


def cmd_missing(acq_path: Path, meta_dir: Path) -> int:
    for acq in read_acquisitions(acq_path):
        stem = acq["file"].removesuffix(".hdf5")
        (meta_dir / stem).mkdir(parents=True, exist_ok=True)
        try:
            resolve(acq, meta_dir)
        except z.MissingBlock as missing:
            start = missing.index * BLOCK_SIZE
            end = min(acq["size"], start + BLOCK_SIZE) - 1
            print(f"{acq['file']}\t{missing.index}\t{start}\t{end}")
    return 0


def cmd_plan(acq_path: Path, meta_dir: Path, plan_path: Path, json_path: Path) -> int:
    resolved = []
    lines = ["# file\tframe\trow0\tchunk_addr\tchunk_size\tvalid_rows"]
    for acq in read_acquisitions(acq_path):
        r = resolve(acq, meta_dir)
        resolved.append(r)
        for c in r["chunks"]:
            lines.append(f"{acq['file']}\t{c['frame']}\t{c['row0']}\t{c['addr']}\t{c['size']}\t{c['valid_rows']}")
    addrs = [line.split("\t")[0] + ":" + line.split("\t")[3] for line in lines[1:]]
    if len(set(addrs)) != len(addrs):
        raise z.H5Error("duplicate chunk addresses in plan")
    plan_path.write_text("\n".join(lines) + "\n")
    json_path.write_text(json.dumps(resolved, indent=1) + "\n")
    n_frames = sum(len({c["frame"] for c in r["chunks"]}) for r in resolved)
    print(f"plan: {len(resolved)} acquisitions, {n_frames} frames, {len(lines) - 1} chunks, "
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
