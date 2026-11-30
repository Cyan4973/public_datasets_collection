#!/usr/bin/env python3
"""Resolve the frame plan of the ULMShare L22-14v acquisitions from cached metadata blocks.

Usage:
  zea_plan.py missing <acquisitions.tsv> <meta_dir>
      Print "<file>\t<block>\t<start>\t<end>" for every 16 KiB metadata block
      still needed (one dependency level per call); prints nothing once every
      acquisition resolves.
  zea_plan.py plan <acquisitions.tsv> <meta_dir> <plan.tsv> <acquisitions.json>
      Validate every acquisition's header against the pins and write the
      chunk plan (file, frame, address, stored size, n_ax) plus per-acquisition
      metadata.

The parser never touches the network: download.sh fetches the printed blocks
with curl and calls ``missing`` again.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import zea_h5 as z  # noqa: E402

BLOCK_SIZE = 16384
FRAME_FRACTIONS = (1, 2, 3)          # frames n_frames*k//4: quartiles of the acquisition
FRAME_DENOMINATOR = 4
N_TX = 11
N_EL = 128
PROBE = "L22-14v"
FS_HZ = 15625000.0                   # IQ sampling rate = centre frequency (BS100BW)
BLOSC_CD = lambda nbytes: (2, 2, 2, nbytes, 7, 2, 5)  # noqa: E731  filter v2, blosc v2, typesize 2, chunk bytes, clevel 7, bitshuffle, zstd


def read_acquisitions(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        name, size, sha, frames, n_ax = line.split("\t")
        rows.append({"file": name, "size": int(size), "lfs_sha256": sha, "n_frames": int(frames), "n_ax": int(n_ax)})
    return rows


def planned_frames(n_frames: int) -> list[int]:
    return [n_frames * k // FRAME_DENOMINATOR for k in FRAME_FRACTIONS]


def resolve(acq: dict, meta_dir: Path) -> dict:
    stem = acq["file"].removesuffix(".hdf5")
    store = z.BlockStore(meta_dir / stem, acq["size"], BLOCK_SIZE)
    zf = z.ZeaFile(store)
    probe = zf.scalar_string("probe/name")
    if probe != PROBE:
        raise z.H5Error(f"{acq['file']}: probe/name {probe!r} != {PROBE!r}")
    fs = zf.scalar_f32("tracks/track_0/scan/sampling_frequency")
    fc = zf.scalar_f32("tracks/track_0/scan/center_frequency")
    fdemod = zf.scalar_f32("tracks/track_0/scan/demodulation_frequency")
    if fs != FS_HZ or fc != FS_HZ or fdemod != FS_HZ:
        raise z.H5Error(f"{acq['file']}: fs/fc/fdemod {fs}/{fc}/{fdemod} != {FS_HZ}")
    frame_rate = zf.scalar_string("custom/frame_rate_hz")
    info = zf.dataset("tracks/track_0/data/raw_data")
    shape = (acq["n_frames"], N_TX, acq["n_ax"], N_EL, 2)
    if info.get("shape") != shape:
        raise z.H5Error(f"{acq['file']}: raw_data shape {info.get('shape')} != pinned {shape}")
    if info.get("layout") != 2 or info.get("chunk") != (1, N_TX, acq["n_ax"], N_EL, 2, 2):
        raise z.H5Error(f"{acq['file']}: raw_data chunking {info.get('chunk')} unexpected")
    # fixed-point, 2 bytes, little-endian (bit 0 clear), signed (bit 3 set)
    if info["dtype_class"] != 0 or info["dtype_size"] != 2 or info["dtype_flags"] & 0x09 != 0x08:
        raise z.H5Error(f"{acq['file']}: raw_data dtype is not little-endian int16")
    nbytes = N_TX * acq["n_ax"] * N_EL * 2 * 2
    filters = info.get("filters") or []
    if len(filters) != 1 or filters[0][0] != z.BLOSC_FILTER_ID or filters[0][2] != BLOSC_CD(nbytes):
        raise z.H5Error(f"{acq['file']}: filter pipeline {filters} unexpected")
    chunks = []
    for frame in planned_frames(acq["n_frames"]):
        addr, size, mask = zf.find_chunk(info, (frame, 0, 0, 0, 0))
        if mask != 0:
            raise z.H5Error(f"{acq['file']}: frame {frame} filter mask {mask}")
        if not 0 < size <= nbytes + 4096 or addr + size > acq["size"]:
            raise z.H5Error(f"{acq['file']}: frame {frame} chunk size {size} at {addr} implausible")
        chunks.append({"frame": frame, "addr": addr, "size": size})
    return {"file": acq["file"], "probe": probe, "sampling_frequency_hz": fs, "center_frequency_hz": fc,
            "frame_rate_hz": frame_rate, "shape": list(shape), "chunk_nbytes": nbytes, "chunks": chunks}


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
    lines = ["# file\tframe\tchunk_addr\tchunk_size\tn_ax\tchunk_nbytes"]
    for acq in read_acquisitions(acq_path):
        r = resolve(acq, meta_dir)
        resolved.append(r)
        for c in r["chunks"]:
            lines.append(f"{acq['file']}\t{c['frame']}\t{c['addr']}\t{c['size']}\t{acq['n_ax']}\t{r['chunk_nbytes']}")
    addrs = [line.split("\t")[0] + ":" + line.split("\t")[2] for line in lines[1:]]
    if len(set(addrs)) != len(addrs):
        raise z.H5Error("duplicate chunk addresses in plan")
    plan_path.write_text("\n".join(lines) + "\n")
    json_path.write_text(json.dumps(resolved, indent=1) + "\n")
    print(f"plan: {len(resolved)} acquisitions, {len(lines) - 1} chunks, "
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
