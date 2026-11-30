#!/usr/bin/env python3
"""Independent verification for fairmast_rba_photron_fast_camera_u8.

Re-derives every sample from the downloaded Zarr chunks using the pure-Python
LZ4 path (not liblz4) and destination-driven placement (each output frame row is
looked up in its source chunk, instead of scattering chunks), then compares the
bytes, the index rows, the manifest totals and the movie statistics, and applies
the same dark / saturated / garbled / degenerate rejection rules as the build.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import blosc_lz4  # noqa: E402

DATASET_ID = "fairmast_rba_photron_fast_camera_u8"
SERIES_ID = "rba_camera_frames_u8"
H, W = 256, 512
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")
# Independent restatement of the pinned configuration (not imported from the build).
EXPECT_ATTRS = {"name": "rba", "depth": 8, "exposure": 1000.0, "gain": [4.0, 0.0],
                "view": "HM02 + 25mm lens + HeII 468nm filter", "height": H, "width": W,
                "left": 257, "top": 353, "hbin": 0, "vbin": 0, "offset": [0.0, 0.0]}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def rederive(rba_dir: Path) -> tuple[bytes, int]:
    attrs = json.loads((rba_dir / ".zattrs").read_text(encoding="utf-8"))
    for k, v in EXPECT_ATTRS.items():
        if attrs.get(k) != v:
            fail(f"{rba_dir}: .zattrs {k}={attrs.get(k)!r}")
    z = json.loads((rba_dir / "data" / ".zarray").read_text(encoding="utf-8"))
    if z["dtype"] != "|u1" or z["order"] != "C" or z["shape"] != attrs["shape"] or z["shape"][1:] != [H, W]:
        fail(f"{rba_dir}: .zarray {z}")
    T = z["shape"][0]
    ct, cy, cx = z["chunks"]
    out = bytearray()
    cache: dict[tuple[int, int, int], bytes] = {}
    for tt in range(T):
        t, f = divmod(tt, ct)
        if f == 0:
            cache.clear()  # one time slab of chunks at a time
        for yy in range(H):
            y, r = divmod(yy, cy)
            for x0 in range(0, W, cx):
                x = x0 // cx
                key = (t, y, x)
                if key not in cache:
                    raw, h = blosc_lz4.decode((rba_dir / "data" / f"{t}.{y}.{x}").read_bytes(), pure_python=True)
                    if h["typesize"] != 1 or len(raw) != ct * cy * cx:
                        fail(f"{rba_dir}/data/{t}.{y}.{x}: bad chunk")
                    cache[key] = raw
                n = min(cx, W - x0)
                s = (f * cy + r) * cx
                out += cache[key][s:s + n]
    return bytes(out), T


def stats(v: bytes, T: int) -> dict:
    hist = [0] * 256
    for b, c in zip(*_counts(v)):
        hist[b] = c
    fsz = H * W
    lit = sum(1 for f in range(T) if sum(v[f * fsz:(f + 1) * fsz]) >= 5.0 * fsz)
    present = [b for b in range(256) if hist[b]]
    # coherence: mean |row-neighbour difference| of the middle frame, first-frame mean
    m0 = (T // 2) * fsz
    left = v[m0:m0 + fsz]
    tot = 0
    for c in range(W - 1):
        tot += sum(abs(left[i] - left[i + 1]) for i in range(c, fsz, W))
    return {"min": present[0], "max": present[-1], "distinct_values": len(present),
            "zero_fraction": hist[0] / len(v), "saturated_fraction": hist[255] / len(v), "lit_frames": lit,
            "first_frame_mean": sum(v[:fsz]) / fsz, "mid_frame_texture_dx": tot / (H * (W - 1))}


def _counts(v: bytes) -> tuple[list[int], list[int]]:
    # per-value bytes.count histogram (C speed); totals must cover every byte
    vals, cnts = [], []
    for b in range(256):
        c = v.count(b.to_bytes(1, "little"))
        if c:
            vals.append(b)
            cnts.append(c)
    if sum(cnts) != len(v):
        fail("histogram does not cover the sample")
    return vals, cnts


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    root = Path(a.data_dir)
    recipe = Path(a.recipe_dir)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    ms = series[0]
    with open(recipe / "selected_shots.tsv", encoding="utf-8", newline="") as fh:
        sel = {int(r["shot"]): int(r["n_frames"]) for r in csv.DictReader(fh, delimiter="\t")}
    idx = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in idx.read_text(encoding="utf-8").splitlines() if line.strip()]
    if [r.get("shot") for r in rows] != list(sel):
        fail("index shots differ from selected_shots.tsv")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        fail(f"sample directory contents differ from index: {on_disk}")
    digests = set()
    total = 0
    for r in rows:
        for k in REQUIRED:
            if k not in r:
                fail(f"index row missing {k}")
        T = sel[r["shot"]]
        nvals = T * H * W
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"], r["value_count"], r["sample_size_bytes"], r["sample_shape"]) != (
                DATASET_ID, SERIES_ID, "uint", 8, "little", 1, nvals, nvals, [T, H, W]):
            fail(f"index row fields wrong for shot {r['shot']}")
        if r["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/shot_{r['shot']:05d}.bin":
            fail(f"unexpected sample_path {r['sample_path']}")
        p = root / r["sample_path"]
        data = p.read_bytes()
        if len(data) != nvals:
            fail(f"{p}: size {len(data)} != {nvals}")
        dig = hashlib.sha256(data).hexdigest()
        if dig != r["sha256"]:
            fail(f"{p}: sha256 differs from index")
        if dig in digests:
            fail(f"{p}: duplicate sample")
        digests.add(dig)
        ref, t_ref = rederive(root / "downloads" / DATASET_ID / "shots" / str(r["shot"]) / "rba")
        if t_ref != T or ref != data:
            fail(f"{p}: bytes differ from independent pure-Python re-derivation")
        st = stats(data, T)
        if st["lit_frames"] < 0.5 * T or st["zero_fraction"] > 0.5:
            fail(f"shot {r['shot']}: dark movie lit_frames={st['lit_frames']}/{T} zero={st['zero_fraction']:.3f}")
        if st["saturated_fraction"] > 0.5:
            fail(f"shot {r['shot']}: saturated movie {st['saturated_fraction']:.3f}")
        if st["mid_frame_texture_dx"] > 6.0 or st["first_frame_mean"] > 5.0:
            fail(f"shot {r['shot']}: garbled movie dx={st['mid_frame_texture_dx']:.2f} "
                 f"first_frame_mean={st['first_frame_mean']:.2f}")
        if st["min"] == st["max"] or st["distinct_values"] < 16:
            fail(f"shot {r['shot']}: degenerate ({st['distinct_values']} distinct)")
        for k in ("min", "max", "distinct_values", "lit_frames"):
            if st[k] != r[k]:
                fail(f"shot {r['shot']}: {k} {st[k]} differs from index {r[k]}")
        for k in ("zero_fraction", "saturated_fraction", "first_frame_mean", "mid_frame_texture_dx"):
            if abs(st[k] - r[k]) > 1e-5:
                fail(f"shot {r['shot']}: {k} {st[k]} differs from index {r[k]}")
        total += len(data)
        print(f"verified shot={r['shot']} frames={T} min={st['min']} max={st['max']} "
              f"distinct={st['distinct_values']} zero={st['zero_fraction']:.4f} "
              f"sat={st['saturated_fraction']:.5f} lit_frames={st['lit_frames']} "
              f"first_frame_mean={st['first_frame_mean']:.2f} mid_dx={st['mid_frame_texture_dx']:.2f}")
        sys.stdout.flush()
    if len(rows) != ms["sample_count"] or total != ms["total_size_bytes"]:
        fail(f"manifest totals {ms['sample_count']}/{ms['total_size_bytes']} != realized {len(rows)}/{total}")
    print(f"verify ok samples={len(rows)} bytes={total}")


if __name__ == "__main__":
    main()
