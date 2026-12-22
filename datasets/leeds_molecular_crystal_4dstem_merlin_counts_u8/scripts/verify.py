#!/usr/bin/env python3
"""Independent verification for leeds_molecular_crystal_4dstem_merlin_counts_u8.

* README sha256 + CC BY 4.0 statement; zip central directories re-checked
  against sources.tsv from the downloaded tails
* for every scan: prefix sha256 vs sidecar; the target chunks are re-located
  by an independent path (signature scan over *all* valid chunk leaves in the
  inflated prefix, not the build's leaf-chain walk), inflated with plain
  zlib.decompress and re-assembled frame by frame; each of the 510 patterns
  must be byte-identical to its sample file and match the index sha256
* per-pattern checks: every value <= 252 (2x2-binned 6-bit Medipix counters),
  not constant, detector cross gap (binned row 128 and column 128) exactly
  zero (native, axis-aligned geometry, i.e. not rotation-resampled); index
  min/max/zero_count/saturated_252_count recomputed
* per-scan checks: zero fraction in (0.5, 0.995), >= 32 distinct values
* rejects duplicate samples, stray files, index field errors; checks floors,
  the 1 GB cap and manifest sample_count / total_size_bytes
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tomllib
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import l4d  # noqa: E402
import prefix as pfx  # noqa: E402

DATASET_ID = "leeds_molecular_crystal_4dstem_merlin_counts_u8"
SERIES_ID = "diffraction_counts_u8"
README_SHA256 = "9248565733dd432b7f74476af3c6f4e678802eae300a344595248d1b1a845b98"
EXPECTED_SCANS = 16
FRAME = 257 * 257
FRAMES = 2 * 255
SAMPLE_BYTES = FRAMES * FRAME
MAX_PRIMARY_BYTES = 1_000_000_000


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def independent_sample(f: l4d.Prefix) -> bytes:
    chunks = l4d.target_chunks_by_scan(f)
    out = bytearray(SAMPLE_BYTES)
    for x0, (addr, size, mask) in chunks.items():
        raw = f.buf[addr:addr + size]
        if len(raw) != size:
            fail("chunk outside prefix")
        # filter pipeline is [shuffle, deflate]; mask bit 1 set = deflate skipped
        data = raw if mask & 0b10 else zlib.decompress(raw)
        if len(data) != 2 * 4 * FRAME:
            fail(f"chunk at {addr} inflates to {len(data)} bytes")
        for dy in range(2):
            for dx in range(4):
                x = x0 + dx
                if x >= 255:
                    continue
                src = (dy * 4 + dx) * FRAME
                dst = (dy * 255 + x) * FRAME
                out[dst:dst + FRAME] = data[src:src + FRAME]
    return bytes(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-dir", required=True)
    a = ap.parse_args()
    recipe = Path(a.recipe_dir)
    data = Path(a.data_dir)
    dl = data / "downloads" / DATASET_ID
    readme = (dl / "README_Pham_2024.txt").read_bytes()
    if hashlib.sha256(readme).hexdigest() != README_SHA256:
        fail("README sha256")
    if b"licensed under a Creative Commons Attribution 4.0 International Licence" not in readme:
        fail("README license statement")
    rows = pfx.load_sources(str(recipe / "sources.tsv"))
    if len(rows) != EXPECTED_SCANS:
        fail(f"{len(rows)} sources rows")
    for zkey in sorted({r["zip_key"] for r in rows}):
        zsize = next(r["zip_size"] for r in rows if r["zip_key"] == zkey)
        pfx.cmd_cdcheck(str(dl / "zip_tails" / f"{zkey}.tail"), zkey, zsize, str(recipe / "sources.tsv"))

    idx_path = data / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(ln) for ln in idx_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    expected_names = [f"{r['scan_id']}_y{y:03d}_x{x:03d}.u8" for r in rows for y in (32, 33) for x in range(255)]
    if [Path(r["sample_path"]).name for r in index] != expected_names:
        fail("index rows do not follow sources.tsv / nav_y / nav_x order")
    sdir = data / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sdir.iterdir())
    if on_disk != sorted(expected_names):
        fail(f"stray or missing sample files ({len(on_disk)} on disk, {len(expected_names)} expected)")
    digests = set()
    total = 0
    pos = 0
    for src in rows:
        sid = src["scan_id"]
        zpath = dl / "prefixes" / f"{sid}.zprefix"
        meta = json.loads((dl / "prefixes" / f"{sid}.json").read_text(encoding="utf-8"))
        z = zpath.read_bytes()
        if hashlib.sha256(z).hexdigest() != meta["prefix_sha256"]:
            fail(f"{sid}: prefix sha256 differs from sidecar")
        if src["prefix_sha256"] != "-" and meta["prefix_sha256"] != src["prefix_sha256"]:
            fail(f"{sid}: prefix sha256 differs from sources.tsv pin")
        name, crc, cs, us = pfx.member_args(src)
        f = l4d.Prefix(l4d.inflate_prefix(z, name, crc, cs, us), us)
        info = l4d.dataset_info(f)
        if info["filters"] != [2, 1]:
            fail(f"{sid}: filter pipeline {info['filters']}")
        block = independent_sample(f)
        scan_zero = 0
        seen_vals = set()
        for k in range(FRAMES):
            y, x = 32 + k // 255, k % 255
            row = index[pos]
            pos += 1
            want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
                    "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": FRAME,
                    "value_count": FRAME, "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{sid}_y{y:03d}_x{x:03d}.u8",
                    "shape": [257, 257], "scan_id": sid, "nav_y": y, "nav_x": x}
            for key, v in want.items():
                if row.get(key) != v:
                    fail(f"{sid} y={y} x={x}: index field {key}={row.get(key)!r}, expected {v!r}")
            fr = (data / row["sample_path"]).read_bytes()
            if fr != block[k * FRAME:(k + 1) * FRAME]:
                fail(f"{sid} y={y} x={x}: sample differs from the independent re-derivation")
            digest = hashlib.sha256(fr).hexdigest()
            if digest != row["sha256"]:
                fail(f"{sid} y={y} x={x}: sha256 differs from index")
            if digest in digests:
                fail(f"{sid} y={y} x={x}: duplicate pattern")
            digests.add(digest)
            vals = set(fr)
            lo, hi = min(vals), max(vals)
            if hi > 252 or lo == hi:
                fail(f"{sid} y={y} x={x}: max {hi} / constant={lo == hi}")
            if fr[128 * 257:129 * 257].count(0) != 257 or fr[128::257].count(0) != 257:
                fail(f"{sid} y={y} x={x}: counts in the detector cross gap (resampled geometry?)")
            z0 = fr.count(0)
            for key, v in (("min", lo), ("max", hi), ("zero_count", z0), ("saturated_252_count", fr.count(b"\xfc"))):
                if row.get(key) != v:
                    fail(f"{sid} y={y} x={x}: index {key}={row.get(key)} != recomputed {v}")
            scan_zero += z0
            seen_vals |= vals
            total += len(fr)
        zf = scan_zero / (FRAMES * FRAME)
        if not 0.5 < zf < 0.995:
            fail(f"{sid}: zero fraction {zf:.4f} outside (0.5, 0.995)")
        if len(seen_vals) < 32:
            fail(f"{sid}: only {len(seen_vals)} distinct values")
        print(f"ok {sid}: {FRAMES} patterns zero_fraction={zf:.4f} distinct={len(seen_vals)}")
    if pos != len(index):
        fail("index has extra rows")

    if total > MAX_PRIMARY_BYTES:
        fail(f"primary bytes {total} > 1 GB")
    man = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(index) * 1000 > total or total < 100_000:
        fail("below floors")
    if len(ser) != 1 or ser[0]["sample_count"] != len(index) or ser[0]["total_size_bytes"] != total:
        fail("manifest sample_count/total_size_bytes do not match the realized output")
    print(f"verify ok: {len(index)} samples, {total} bytes")


if __name__ == "__main__":
    main()
