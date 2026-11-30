#!/usr/bin/env python3
"""Validate downloads and build samples for fairmast_rba_photron_fast_camera_u8.

Each selected MAST shot's level-1 rba/data Zarr array (n_frames x 256 x 512,
|u1, per-shot chunk shape, Blosc LZ4) is decoded and reassembled in C order
(time, height, width) into one raw uint8 sample. The chunk shape and grid are
read from each shot's rba/data/.zarray and must equal the pinned values in
selected_shots.tsv.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import blosc_lz4  # noqa: E402
import discover_helpers as dh  # noqa: E402

DATASET_ID = "fairmast_rba_photron_fast_camera_u8"
SERIES_ID = "rba_camera_frames_u8"
Y, X = dh.FRAME_H, dh.FRAME_W
FRAME_VALUES = Y * X
LIT_FRAME_MEAN = 5.0      # DN; no-plasma frames sit at ~0.5 DN
MIN_LIT_FRACTION = 0.5    # at least half the frames must be lit
MAX_ZERO_FRACTION = 0.5   # a movie dominated by zeros is a dark/no-plasma movie
MAX_SAT_FRACTION = 0.5    # a movie dominated by saturated (255) pixels is rejected
MIN_DISTINCT = 16
# Coherence guard: mean |row-neighbour difference| over the middle frame (DN).
# Plasma images sit at 1.3-1.7 DN; garbled speckle movies (shot 29017: 22 DN) fail.
MAX_TEXTURE_DX = 6.0
# Frame 0 is the t = 1 ms pre-plasma frame and must be dark (0.3-0.8 DN observed).
MAX_FIRST_FRAME_MEAN = LIT_FRAME_MEAN


def read_tsv(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def ints(s: str) -> list[int]:
    return [int(v) for v in s.split(",")]


def check_meta(base: Path, row: dict) -> dict:
    """Re-check pinned attrs and array layout; return the .zarray dict."""
    attrs = dh.load(str(base / ".zattrs"))
    ok, msg = dh.attrs_match(attrs)
    if not ok:
        raise SystemExit(f"shot {row['shot']}: rba/.zattrs no longer matches the pinned camera settings: {msg}")
    z = dh.load(str(base / "data" / ".zarray"))
    ok, msg = dh.zarray_ok(z, attrs)
    if not ok:
        raise SystemExit(f"shot {row['shot']}: rba/data/.zarray layout mismatch: {msg}")
    if z["shape"][0] != int(row["n_frames"]) or z["chunks"] != ints(row["chunks"]) \
            or dh.grid(z) != ints(row["grid"]):
        raise SystemExit(f"shot {row['shot']}: shape/chunks/grid differ from selected_shots.tsv")
    return z


def validate_downloads(args: argparse.Namespace) -> None:
    dl = Path(args.download_dir)
    shots = read_tsv(Path(args.shots))
    if len(shots) != args.expected_shots or len({r["shot"] for r in shots}) != len(shots):
        raise SystemExit(f"selected shot count {len(shots)} != {args.expected_shots}")
    rows = read_tsv(Path(args.sources))
    by_shot: dict[str, set] = {}
    for r in rows:
        by_shot.setdefault(r["shot"], set()).add(r["name"])
    if set(by_shot) != {r["shot"] for r in shots}:
        raise SystemExit("sources.tsv shots differ from selected_shots.tsv")
    for row in shots:
        shot = row["shot"]
        base = dl / "shots" / shot / "rba"
        z = check_meta(base, row)
        names = dh.chunk_names(z)
        want = {".zattrs", "data/.zarray"} | {f"data/{n}" for n in names}
        if by_shot[shot] != want:
            raise SystemExit(f"shot {shot}: pinned object set incomplete ({len(by_shot[shot])} vs {len(want)})")
        cbytes = z["chunks"][0] * z["chunks"][1] * z["chunks"][2]
        for n in names:
            p = base / "data" / n
            h = blosc_lz4.parse_header(p.read_bytes()[:16])
            memcpyed = bool(h["flags"] & blosc_lz4.FLAG_MEMCPYED)
            if (h["version"] != 2 or h["typesize"] != 1 or h["nbytes"] != cbytes
                    or h["cbytes"] != p.stat().st_size
                    or h["flags"] & blosc_lz4.FLAG_BITSHUFFLE
                    or (not memcpyed and h["compcode"] != blosc_lz4.LZ4_CODE)):
                raise SystemExit(f"shot {shot} chunk {n}: unexpected Blosc header {h}")
    print(f"validate-downloads ok shots={len(shots)} objects={len(rows)}")


def assemble(base: Path, z: dict) -> tuple[bytearray, int]:
    T = z["shape"][0]
    ct, cy, cx = z["chunks"]
    out = bytearray(T * Y * X)
    memcpyed = 0
    for n in dh.chunk_names(z):
        t, y, x = (int(v) for v in n.split("."))
        raw, h = blosc_lz4.decode((base / "data" / n).read_bytes())
        if len(raw) != ct * cy * cx or h["typesize"] != 1:
            raise SystemExit(f"{base}/data/{n}: decoded {len(raw)} bytes typesize {h['typesize']}")
        memcpyed += bool(h["flags"] & blosc_lz4.FLAG_MEMCPYED)
        # Zarr stores edge chunks padded to the full chunk shape; padding is not data.
        nf = min(ct, T - t * ct)
        nr = min(cy, Y - y * cy)
        nc = min(cx, X - x * cx)
        for f in range(nf):
            for r in range(nr):
                dst = ((t * ct + f) * Y + y * cy + r) * X + x * cx
                src = (f * cy + r) * cx
                out[dst:dst + nc] = raw[src:src + nc]
    return out, memcpyed


def movie_stats(payload: bytes, T: int) -> dict:
    hist = [payload.count(bytes([v])) for v in range(256)]
    n = len(payload)
    frame_means = [sum(payload[f * FRAME_VALUES:(f + 1) * FRAME_VALUES]) / FRAME_VALUES for f in range(T)]
    nz = [v for v in range(256) if hist[v]]
    mid = payload[(T // 2) * FRAME_VALUES:(T // 2 + 1) * FRAME_VALUES]
    dx = 0
    for r in range(Y):
        row = mid[r * X:(r + 1) * X]
        dx += sum(abs(a - b) for a, b in zip(row, row[1:]))
    return {
        "min": nz[0],
        "max": nz[-1],
        "mean": sum(v * c for v, c in enumerate(hist)) / n,
        "distinct_values": len(nz),
        "zero_fraction": hist[0] / n,
        "saturated_fraction": hist[255] / n,
        "lit_frames": sum(1 for m in frame_means if m >= LIT_FRAME_MEAN),
        "frame_mean_min": min(frame_means),
        "frame_mean_max": max(frame_means),
        "first_frame_mean": frame_means[0],
        "mid_frame_texture_dx": dx / (Y * (X - 1)),
    }


def check_movie(shot: str, T: int, st: dict) -> None:
    if st["lit_frames"] < MIN_LIT_FRACTION * T or st["zero_fraction"] > MAX_ZERO_FRACTION:
        raise SystemExit(f"shot {shot}: dark movie (lit_frames={st['lit_frames']}/{T} "
                         f"zero_fraction={st['zero_fraction']:.3f})")
    if st["saturated_fraction"] > MAX_SAT_FRACTION:
        raise SystemExit(f"shot {shot}: saturated movie ({st['saturated_fraction']:.3f})")
    if st["mid_frame_texture_dx"] > MAX_TEXTURE_DX or st["first_frame_mean"] > MAX_FIRST_FRAME_MEAN:
        raise SystemExit(f"shot {shot}: garbled movie (mid-frame dx={st['mid_frame_texture_dx']:.2f}, "
                         f"first frame mean={st['first_frame_mean']:.2f})")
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
        base = dl / shot / "rba"
        z = check_meta(base, row)
        T = z["shape"][0]
        attrs = dh.load(str(base / ".zattrs"))
        payload, memcpyed = assemble(base, z)
        st = movie_stats(payload, T)
        check_movie(shot, T, st)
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
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(payload),
            "value_count": len(payload),
            "sample_shape": [T, Y, X],
            "sample_axes": ["time", "height", "width"],
            "natural_record_kind": "mast_shot_rba_camera_movie",
            "source_format": "zarr_v2_blosc1_lz4_uint8",
            "source_field": "level1/shots/<shot>.zarr/rba/data",
            "source_url": f"{dh.BASE}/level1/shots/{shot}.zarr/rba/data/",
            "shot": int(shot),
            "date_time": attrs.get("date_time"),
            "zarr_chunks": z["chunks"],
            "memcpyed_chunks": memcpyed,
            "sha256": digest,
            **{k: (round(v, 6) if isinstance(v, float) else v) for k, v in st.items()},
        }
        records.append(rec)
        print(f"shot={shot} frames={T} min={st['min']} max={st['max']} mean={st['mean']:.2f} "
              f"distinct={st['distinct_values']} zero_frac={st['zero_fraction']:.4f} "
              f"sat_frac={st['saturated_fraction']:.5f} lit_frames={st['lit_frames']}/{T} "
              f"first_frame_mean={st['first_frame_mean']:.2f} mid_dx={st['mid_frame_texture_dx']:.2f} "
              f"memcpyed_chunks={memcpyed} sha256={digest[:16]}")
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
