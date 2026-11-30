#!/usr/bin/env python3
"""Validate downloads and build samples for fairmast_rgb_bremsstrahlung_camera_u16.

Each selected MAST shot's level-1 rgb/data Zarr array (99 x 480 x 640, <u2,
chunks 25 x 120 x 160, Blosc LZ4 byte-shuffle) is decoded and reassembled in C
order (time, height, width) into one raw little-endian uint16 sample.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import struct
import sys
from array import array
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import blosc_lz4  # noqa: E402
import discover_helpers as dh  # noqa: E402

DATASET_ID = "fairmast_rgb_bremsstrahlung_camera_u16"
SERIES_ID = "rgb_camera_frames_u16"
T, Y, X = dh.SHAPE
CT, CY, CX = dh.CHUNKS
GT, GY, GX = dh.GRID
CHUNK_BYTES = CT * CY * CX * 2
FRAME_VALUES = Y * X
SAMPLE_VALUES = T * Y * X
SAMPLE_BYTES = SAMPLE_VALUES * 2
MAX_DN = 4095  # 12-bit camera (depth = 12)
DARK_MAX_MIN = 1024
LIT_FRAME_MEAN = 25.0
MIN_LIT_FRAMES = 10
MIN_DISTINCT = 256


def read_tsv(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def chunk_names() -> list[str]:
    return [f"{t}.{y}.{x}" for t in range(GT) for y in range(GY) for x in range(GX)]


def validate_downloads(args: argparse.Namespace) -> None:
    dl = Path(args.download_dir)
    shots = [r["shot"] for r in read_tsv(Path(args.shots))]
    if len(shots) != args.expected_shots or len(set(shots)) != len(shots):
        raise SystemExit(f"selected shot count {len(shots)} != {args.expected_shots}")
    rows = read_tsv(Path(args.sources))
    by_shot: dict[str, set] = {}
    for r in rows:
        by_shot.setdefault(r["shot"], set()).add(r["name"])
    for shot in shots:
        names = by_shot.get(shot, set())
        want = {".zattrs", "data/.zarray"} | {f"data/{n}" for n in chunk_names()}
        if names != want:
            raise SystemExit(f"shot {shot}: pinned object set incomplete ({len(names)})")
        base = dl / "shots" / shot / "rgb"
        if dh.check_attrs(str(base / ".zattrs")) != 0:
            raise SystemExit(f"shot {shot}: rgb/.zattrs no longer matches the pinned camera settings")
        if dh.check_zarray(str(base / "data" / ".zarray")) != 0:
            raise SystemExit(f"shot {shot}: rgb/data/.zarray layout mismatch")
        for n in chunk_names():
            p = base / "data" / n
            h = blosc_lz4.parse_header(p.read_bytes()[:16])
            if (h["version"] != 2 or h["compcode"] != blosc_lz4.LZ4_CODE or h["typesize"] != 2
                    or h["nbytes"] != CHUNK_BYTES or h["cbytes"] != p.stat().st_size):
                raise SystemExit(f"shot {shot} chunk {n}: unexpected Blosc header {h}")
    print(f"validate-downloads ok shots={len(shots)} objects={len(rows)}")


def assemble(base: Path) -> bytearray:
    out = bytearray(SAMPLE_BYTES)
    row_bytes = CX * 2
    for n in chunk_names():
        t, y, x = (int(v) for v in n.split("."))
        raw, _ = blosc_lz4.decode((base / "data" / n).read_bytes())
        if len(raw) != CHUNK_BYTES:
            raise SystemExit(f"{base}/data/{n}: decoded {len(raw)} bytes")
        for f in range(CT):
            tt = t * CT + f
            if tt >= T:
                break  # zarr pads the final time chunk; padding is not data
            for r in range(CY):
                yy = y * CY + r
                dst = ((tt * Y + yy) * X + x * CX) * 2
                src = ((f * CY + r) * CX) * 2
                out[dst:dst + row_bytes] = raw[src:src + row_bytes]
    return out


def movie_stats(payload: bytes) -> dict:
    vals = array("H")
    vals.frombytes(payload)
    if sys.byteorder != "little":
        vals.byteswap()
    frame_means = []
    for f in range(T):
        seg = vals[f * FRAME_VALUES:(f + 1) * FRAME_VALUES]
        frame_means.append(sum(seg) / FRAME_VALUES)
    distinct = len(set(vals))
    zeros = vals.count(0)
    return {
        "min": min(vals),
        "max": max(vals),
        "mean": sum(frame_means) / T,
        "distinct_values": distinct,
        "zero_fraction": zeros / len(vals),
        "lit_frames": sum(1 for m in frame_means if m >= LIT_FRAME_MEAN),
        "frame_mean_min": min(frame_means),
        "frame_mean_max": max(frame_means),
    }


def check_movie(shot: str, st: dict) -> None:
    if st["max"] > MAX_DN:
        raise SystemExit(f"shot {shot}: value {st['max']} exceeds 12-bit range")
    if st["max"] < DARK_MAX_MIN or st["lit_frames"] < MIN_LIT_FRAMES:
        raise SystemExit(f"shot {shot}: dark movie (max={st['max']} lit_frames={st['lit_frames']})")
    if st["distinct_values"] < MIN_DISTINCT or st["min"] == st["max"]:
        raise SystemExit(f"shot {shot}: degenerate movie ({st['distinct_values']} distinct values)")


def build(args: argparse.Namespace) -> None:
    data_root = Path(args.data_dir)
    dl = data_root / "downloads" / DATASET_ID / "shots"
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_root / "index" / DATASET_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    idx_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*"):
        stale.unlink()
    shots = read_tsv(Path(args.shots))
    records = []
    agg = hashlib.sha256()
    for row in shots:
        shot = row["shot"]
        base = dl / shot / "rgb"
        if dh.check_attrs(str(base / ".zattrs")) != 0 or dh.check_zarray(str(base / "data" / ".zarray")) != 0:
            raise SystemExit(f"shot {shot}: metadata mismatch")
        attrs = json.loads((base / ".zattrs").read_text(encoding="utf-8"))
        payload = assemble(base)
        st = movie_stats(payload)
        check_movie(shot, st)
        digest = hashlib.sha256(payload).hexdigest()
        agg.update(payload)
        rel = Path("samples") / DATASET_ID / SERIES_ID / f"shot_{int(shot):05d}.bin"
        tmp = data_root / (str(rel) + ".tmp")
        tmp.write_bytes(payload)
        tmp.replace(data_root / rel)
        rec = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel.as_posix(),
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": SAMPLE_VALUES,
            "sample_shape": [T, Y, X],
            "sample_axes": ["time", "height", "width"],
            "natural_record_kind": "mast_shot_rgb_camera_movie",
            "source_format": "zarr_v2_blosc_lz4_shuffle_u2",
            "source_field": "level1/shots/<shot>.zarr/rgb/data",
            "source_url": f"{dh.BASE}/level1/shots/{shot}.zarr/rgb/data/",
            "shot": int(shot),
            "date_time": attrs.get("date_time"),
            "selection_bin": int(row["bin"]),
            "sha256": digest,
            **{k: (round(v, 6) if isinstance(v, float) else v) for k, v in st.items()},
        }
        records.append(rec)
        print(f"shot={shot} max={st['max']} mean={st['mean']:.1f} distinct={st['distinct_values']} "
              f"zero_frac={st['zero_fraction']:.4f} lit_frames={st['lit_frames']} sha256={digest[:16]}")
        sys.stdout.flush()
    (idx_dir / "samples.jsonl").write_text(
        "".join(json.dumps(r, sort_keys=True) + "\n" for r in records), encoding="utf-8")
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(records),
        "value_count": sum(r["value_count"] for r in records),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in records),
        "aggregate_sha256": agg.hexdigest(),
        "shots": [r["shot"] for r in records],
    }
    (idx_dir / "build_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate-downloads")
    v.add_argument("--download-dir", required=True)
    v.add_argument("--sources", required=True)
    v.add_argument("--shots", required=True)
    v.add_argument("--expected-shots", type=int, required=True)
    b = sub.add_parser("build")
    b.add_argument("--data-dir", required=True)
    b.add_argument("--shots", required=True)
    a = ap.parse_args()
    if a.cmd == "validate-downloads":
        validate_downloads(a)
    else:
        build(a)


if __name__ == "__main__":
    main()
