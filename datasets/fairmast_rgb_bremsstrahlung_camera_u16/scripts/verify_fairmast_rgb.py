#!/usr/bin/env python3
"""Independent verification for fairmast_rgb_bremsstrahlung_camera_u16.

Re-derives every sample from the downloaded Zarr chunks using the pure-Python
LZ4 path (not liblz4) and its own chunk-to-array placement, then compares the
bytes, the index rows, the manifest totals and the movie statistics.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
import tomllib
from array import array
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import blosc_lz4  # noqa: E402

DATASET_ID = "fairmast_rgb_bremsstrahlung_camera_u16"
SERIES_ID = "rgb_camera_frames_u16"
SHAPE = (99, 480, 640)
CHUNK = (25, 120, 160)
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def rederive(chunk_dir: Path) -> bytes:
    T, Y, X = SHAPE
    ct, cy, cx = CHUNK
    out = bytearray(T * Y * X * 2)
    seen = 0
    for t in range(-(-T // ct)):
        for y in range(Y // cy):
            for x in range(X // cx):
                raw, h = blosc_lz4.decode((chunk_dir / f"{t}.{y}.{x}").read_bytes(), pure_python=True)
                if h["typesize"] != 2 or len(raw) != ct * cy * cx * 2:
                    fail(f"{chunk_dir}/{t}.{y}.{x}: bad chunk")
                nframes = min(ct, T - t * ct)
                for f in range(nframes):
                    for r in range(cy):
                        s = (f * cy + r) * cx * 2
                        d = (((t * ct + f) * Y) + y * cy + r) * X * 2 + x * cx * 2
                        out[d:d + cx * 2] = raw[s:s + cx * 2]
                seen += 1
    if seen != 64:
        fail(f"{chunk_dir}: {seen} chunks")
    return bytes(out)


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
    shots = []
    with open(recipe / "selected_shots.tsv", encoding="utf-8", newline="") as fh:
        shots = [int(r["shot"]) for r in csv.DictReader(fh, delimiter="\t")]
    idx = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in idx.read_text(encoding="utf-8").splitlines() if line.strip()]
    if [r.get("shot") for r in rows] != shots:
        fail("index shots differ from selected_shots.tsv")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        fail(f"sample directory contents differ from index: {on_disk}")
    T, Y, X = SHAPE
    nvals = T * Y * X
    digests = set()
    total = 0
    for r in rows:
        for k in REQUIRED:
            if k not in r:
                fail(f"index row missing {k}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"], r["value_count"], r["sample_size_bytes"]) != (
                DATASET_ID, SERIES_ID, "uint", 16, "little", 2, nvals, nvals * 2):
            fail(f"index row fields wrong for shot {r['shot']}")
        p = root / r["sample_path"]
        data = p.read_bytes()
        if len(data) != nvals * 2:
            fail(f"{p}: size {len(data)}")
        dig = hashlib.sha256(data).hexdigest()
        if dig != r["sha256"]:
            fail(f"{p}: sha256 differs from index")
        if dig in digests:
            fail(f"{p}: duplicate sample")
        digests.add(dig)
        ref = rederive(root / "downloads" / DATASET_ID / "shots" / str(r["shot"]) / "rgb" / "data")
        if ref != data:
            fail(f"{p}: bytes differ from independent pure-Python re-derivation")
        v = array("H")
        v.frombytes(data)
        if sys.byteorder != "little":
            v.byteswap()
        lo, hi = min(v), max(v)
        distinct = len(set(v))
        lit = 0
        fsz = Y * X
        for f in range(T):
            if sum(v[f * fsz:(f + 1) * fsz]) >= 25.0 * fsz:
                lit += 1
        if hi > 4095:
            fail(f"shot {r['shot']}: value {hi} above 12-bit range")
        if hi < 1024 or lit < 10:
            fail(f"shot {r['shot']}: dark movie max={hi} lit_frames={lit}")
        if lo == hi or distinct < 256:
            fail(f"shot {r['shot']}: degenerate ({distinct} distinct)")
        if (lo, hi, distinct, lit) != (r["min"], r["max"], r["distinct_values"], r["lit_frames"]):
            fail(f"shot {r['shot']}: stats differ from index")
        total += len(data)
        print(f"verified shot={r['shot']} min={lo} max={hi} distinct={distinct} lit_frames={lit}")
        sys.stdout.flush()
    if len(rows) != ms["sample_count"] or total != ms["total_size_bytes"]:
        fail(f"manifest totals {ms['sample_count']}/{ms['total_size_bytes']} != realized {len(rows)}/{total}")
    print(f"verify ok samples={len(rows)} bytes={total}")


if __name__ == "__main__":
    main()
