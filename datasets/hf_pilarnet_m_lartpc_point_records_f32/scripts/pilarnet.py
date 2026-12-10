#!/usr/bin/env python3
"""PILArNet-M val file, chunk 0 of the `point` dataset: check the download and build samples.

Modes:
  check-download  validate the two local byte ranges structurally (used by download.sh)
  build           per event, write one raw little-endian float32 sample per emitted
                  scalar field series (dE, time, electrons, dx) + samples.jsonl
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5vlen as H  # noqa: E402

DATASET_ID = "hf_pilarnet_m_lartpc_point_records_f32"
REVISION = "f32f36bd1c17d707d0a24f0c63ec16419475c20f"
SOURCE_PATH = "val/generic_v2_66800_v2.h5"
FILE_SIZE = 9_343_531_083
PREFIX_LEN = 341_408_299  # bytes 0 .. 341,408,298
TAIL_START = 9_309_950_283  # 0x22aea914b: 'note' attribute heap + point object header
TAIL_LEN = 12_288
PREFIX_NAME = "generic_v2_66800_v2.h5.bytes_0-341408298"
TAIL_NAME = "generic_v2_66800_v2.h5.bytes_9309950283-9309962570"

POINT_HEADER = 0x22AEAA14B
EXPECTED_EVENTS = 66_800
CHUNK_EVENTS = 2_088
CHUNK0_ADDR = 341_374_891
EXPECTED_CHUNKS = 32
EXPECTED_SAMPLES = 2_088
EXPECTED_VALUES = 75_398_952
EXPECTED_MIN_POINTS = 135
EXPECTED_MAX_POINTS = 14_857
COLUMNS = ["x_voxel", "y_voxel", "z_voxel", "voxel_value_mev", "de_mev", "time_ns", "n_electrons", "dx_mm"]
VOXELS = 768
# (series_id, source column). Columns 0-2 (integer voxel indices 0..767 stored as float32,
# a widened <=16-bit code) and column 3 (voxel value, near-duplicate of dE) are not emitted;
# columns 0-2 are still validated as integer voxel indices on every decoded record.
SERIES = [
    ("deposited_energy_de_mev_f32", (4,)),
    ("absolute_time_ns_f32", (5,)),
    ("ionization_electrons_f32", (6,)),
    ("step_length_dx_mm_f32", (7,)),
]
EXPECTED_SERIES_VALUES = {
    "deposited_energy_de_mev_f32": 9_424_869,
    "absolute_time_ns_f32": 9_424_869,
    "ionization_electrons_f32": 9_424_869,
    "step_length_dx_mm_f32": 9_424_869,
}


def open_source(download_dir: Path) -> H.SparseFile:
    prefix = download_dir / PREFIX_NAME
    tail = download_dir / TAIL_NAME
    for path, size in ((prefix, PREFIX_LEN), (tail, TAIL_LEN)):
        if not path.is_file() or path.stat().st_size != size:
            raise H.H5Error(f"{path} missing or not {size} bytes")
    return H.SparseFile([(0, prefix), (TAIL_START, tail)])


def load_chunk0(f: H.SparseFile):
    info = H.open_vlen_dataset(f, "point")
    if info["superblock"]["eof"] != FILE_SIZE:
        raise H.H5Error(f"superblock EOF {info['superblock']['eof']} != {FILE_SIZE}")
    if info["header_addr"] != POINT_HEADER:
        raise H.H5Error("point object header moved")
    if info["dims"] != [EXPECTED_EVENTS]:
        raise H.H5Error(f"point dataspace {info['dims']} != [{EXPECTED_EVENTS}]")
    if info["layout"]["chunk_dims"] != [CHUNK_EVENTS, 16]:
        raise H.H5Error(f"chunk dims {info['layout']['chunk_dims']}")
    chunks = info["chunks"]
    if len(chunks) != EXPECTED_CHUNKS:
        raise H.H5Error(f"{len(chunks)} chunks, expected {EXPECTED_CHUNKS}")
    off, csize, fmask, addr = chunks[0]
    if (off, csize, fmask, addr) != (0, CHUNK_EVENTS * 16, 0, CHUNK0_ADDR):
        raise H.H5Error(f"unexpected chunk 0 entry {chunks[0]}")
    refs = H.chunk_refs(f, addr, csize)
    if len(refs) != EXPECTED_SAMPLES:
        raise H.H5Error(f"chunk 0 holds {len(refs)} refs")
    note = None
    try:  # the dataset's own 'note' attribute documents the (N, 8) layout
        note = H.GlobalHeap(f).read(TAIL_START, 1).decode("utf-8")
    except (H.H5Error, UnicodeDecodeError):
        note = None
    return info, refs, note


def decode_event(heap: H.GlobalHeap, ref) -> bytes:
    length, gaddr, gidx = ref
    if length == 0 or length % 8:
        raise H.H5Error(f"ref length {length} is not a positive multiple of 8")
    size = heap.size(gaddr, gidx)
    if size != 4 * length:
        raise H.H5Error(f"heap object size {size} != 4 * {length}")
    return heap.read(gaddr, gidx)


def f32_values(raw: bytes) -> array.array:
    vals = array.array("f")
    vals.frombytes(raw)
    if sys.byteorder != "little":
        vals.byteswap()
    return vals


def event_columns(raw: bytes) -> list:
    """Validate one (N, 8) event and return its 8 float32 columns (for policy and stats)."""
    vals = f32_values(raw)
    for v in vals:
        if not math.isfinite(v):
            raise H.H5Error("non-finite value")
    cols = [vals[c::8] for c in range(8)]
    for c in range(3):
        col = cols[c]
        if min(col) < 0 or max(col) > VOXELS - 1 or any(v != int(v) for v in col):
            raise H.H5Error(f"column {COLUMNS[c]} is not an integer voxel index in [0, {VOXELS - 1}]")
    if min(cols[6]) < 0 or any(v != int(v) for v in cols[6]):
        raise H.H5Error("n_electrons is not a non-negative integer")
    return cols


def split_event(raw: bytes) -> dict:
    """De-interleave one event's (N, 8) bytes into the emitted series.

    Words are copied as uint32 (bit-exact, no float conversion); each scalar series
    takes one column. Columns 0-2 (voxel indices) and 3 (voxel value) are not emitted.
    """
    words = array.array("I")
    if words.itemsize != 4:
        raise H.H5Error("array('I') is not 4 bytes on this platform")
    words.frombytes(raw)
    return {sid: words[cols[0]::8].tobytes() for sid, cols in SERIES}


def cmd_check(args) -> int:
    f = open_source(Path(args.download_dir))
    info, refs, note = load_chunk0(f)
    lengths = [r[0] for r in refs]
    if sum(lengths) != EXPECTED_VALUES:
        raise H.H5Error(f"chunk 0 value total {sum(lengths)} != {EXPECTED_VALUES}")
    heap = H.GlobalHeap(f)
    for i, ref in enumerate(refs):
        length, gaddr, gidx = ref
        if length % 8:
            raise H.H5Error(f"event {i}: length {length} not divisible by 8")
        if heap.size(gaddr, gidx) != 4 * length:
            raise H.H5Error(f"event {i}: heap object size mismatch")
    points = [n // 8 for n in lengths]
    print(
        f"check ok: superblock v{info['superblock']['version']} eof={info['superblock']['eof']} "
        f"dims={info['dims']} chunks={len(info['chunks'])} refs={len(refs)} values={sum(lengths)} "
        f"points min={min(points)} median={statistics.median(points)} max={max(points)} "
        f"gcols={len({r[1] for r in refs})} note={'yes' if note else 'no'}"
    )
    if (min(points), max(points)) != (EXPECTED_MIN_POINTS, EXPECTED_MAX_POINTS):
        raise H.H5Error("event point-count range differs from the probe")
    f.close()
    return 0


def cmd_build(args) -> int:
    root = Path(args.repo_root) / args.data_dir
    download_dir = root / "downloads" / DATASET_ID
    sample_root = root / "samples" / DATASET_ID
    index_dir = root / "index" / DATASET_ID
    filtered_dir = root / "filtered" / DATASET_ID
    if sample_root.exists():  # remove every earlier output, including retired series dirs
        for old in sorted(sample_root.rglob("*"), reverse=True):
            old.unlink() if old.is_file() else old.rmdir()
    for d in [sample_root / sid for sid, _ in SERIES] + [index_dir, filtered_dir]:
        d.mkdir(parents=True, exist_ok=True)

    f = open_source(download_dir)
    info, refs, note = load_chunk0(f)
    heap = H.GlobalHeap(f)
    rows = []
    per_series = {sid: {"samples": 0, "values": 0, "bytes": 0, "min": math.inf, "max": -math.inf,
                        "value_counts": [], "hashes": set()} for sid, _ in SERIES}
    col_min, col_max = [math.inf] * 8, [-math.inf] * 8
    points = []
    vv_eq_de = 0
    gcol_shared = 0
    for i, ref in enumerate(refs):
        raw = decode_event(heap, ref)
        cols = event_columns(raw)
        n = len(cols[0])
        points.append(n)
        gcol_shared += ref[2] != 1
        for c in range(8):
            col_min[c] = min(col_min[c], min(cols[c]))
            col_max[c] = max(col_max[c], max(cols[c]))
        vv_eq_de += sum(1 for a, b in zip(cols[3], cols[4]) if a == b)
        parts = split_event(raw)
        for sid, src_cols in SERIES:
            data = parts[sid]
            vals = f32_values(data)  # stored float32 values of this sample
            lo, hi = min(vals), max(vals)
            if lo == hi:
                raise H.H5Error(f"event {i}: series {sid} is constant")
            digest = hashlib.sha256(data).hexdigest()
            acc = per_series[sid]
            if digest in acc["hashes"]:
                raise H.H5Error(f"event {i}: series {sid} duplicates an earlier event")
            acc["hashes"].add(digest)
            rel = Path("samples") / DATASET_ID / sid / f"event_{i:06d}.bin"
            (root / rel).write_bytes(data)
            shape = [n]
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": str(rel),
                "numeric_kind": "float",
                "bit_width": 32,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(data),
                "value_count": len(vals),
                "sample_shape": shape,
                "source_columns": list(src_cols),
                "event_index": i,
                "point_count": n,
                "min": lo,
                "max": hi,
                "sha256": digest,
                "source_file": SOURCE_PATH,
                "source_revision": REVISION,
                "gcol_address": ref[1],
                "gcol_object_index": ref[2],
            })
            acc["samples"] += 1
            acc["values"] += len(vals)
            acc["bytes"] += len(data)
            acc["min"] = min(acc["min"], lo)
            acc["max"] = max(acc["max"], hi)
            acc["value_counts"].append(len(vals))
    f.close()
    if len(points) != EXPECTED_SAMPLES or sum(points) * 8 != EXPECTED_VALUES:
        raise H.H5Error(f"realized {len(points)} events / {sum(points) * 8} source values")
    for sid, acc in per_series.items():
        if acc["samples"] != EXPECTED_SAMPLES or acc["values"] != EXPECTED_SERIES_VALUES[sid]:
            raise H.H5Error(f"series {sid}: {acc['samples']} samples / {acc['values']} values")
    with open(index_dir / "samples.jsonl", "w") as out:
        for row in rows:
            out.write(json.dumps(row, sort_keys=True) + "\n")
    stats = {
        "dataset_id": DATASET_ID,
        "source": f"https://huggingface.co/datasets/DeepLearnPhysics/PILArNet-M/resolve/{REVISION}/{SOURCE_PATH}",
        "point_dims": info["dims"],
        "chunk_dims": info["layout"]["chunk_dims"],
        "chunks_in_file": len(info["chunks"]),
        "chunk_used": 0,
        "event_indices": [0, len(points) - 1],
        "events": len(points),
        "source_values": sum(points) * 8,
        "points_min": min(points),
        "points_median": statistics.median(points),
        "points_max": max(points),
        "source_columns": COLUMNS,
        "source_column_min": col_min,
        "source_column_max": col_max,
        "voxel_value_equals_de_points": vv_eq_de,
        "voxel_value_equals_de_fraction": vv_eq_de / sum(points),
        "dropped_columns": {
            "0": "x_voxel: integer-valued 0..767 lattice index stored as float32 (widened <=16-bit code)",
            "1": "y_voxel: integer-valued 0..767 lattice index stored as float32 (widened <=16-bit code)",
            "2": "z_voxel: integer-valued 0..767 lattice index stored as float32 (widened <=16-bit code)",
            "3": "voxel_value_mev (near-duplicate of de_mev)",
        },
        "series": {
            sid: {
                "source_columns": list(cols),
                "samples": per_series[sid]["samples"],
                "values": per_series[sid]["values"],
                "bytes": per_series[sid]["bytes"],
                "min": per_series[sid]["min"],
                "max": per_series[sid]["max"],
                "median_values_per_sample": statistics.median(per_series[sid]["value_counts"]),
            }
            for sid, cols in SERIES
        },
        "total_values": sum(a["values"] for a in per_series.values()),
        "total_bytes": sum(a["bytes"] for a in per_series.values()),
        "shared_collections": gcol_shared,
        "note_attribute": note,
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "note_attribute"}, indent=1))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check-download")
    c.add_argument("--download-dir", required=True)
    b = sub.add_parser("build")
    b.add_argument("--repo-root", required=True)
    b.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    try:
        return cmd_check(args) if args.cmd == "check-download" else cmd_build(args)
    except H.H5Error as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
