#!/usr/bin/env python3
"""Independent verification for fairmast_xsx_tcam_soft_xray_f32.

Re-derives every sample from the downloaded Zarr chunks with the pure-Python
LZ4 path (not liblz4) and its own channel-major placement loop, byte-compares
it with the built sample, and re-checks the index rows, the manifest totals,
the no-NaN / live-chord policy and the per-chord ADC lattice.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import sys
import tomllib
from array import array
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import blosc_lz4  # noqa: E402

DATASET_ID = "fairmast_xsx_tcam_soft_xray_f32"
SERIES_ID = "xsx_tcam_soft_xray_f32"
NCH, NT = 18, 300000
CR, CT = 3, 75000
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def rederive(chunk_dir: Path) -> bytes:
    decoded = {}
    for r in range(NCH // CR):
        for c in range(NT // CT):
            raw, h = blosc_lz4.decode((chunk_dir / f"{r}.{c}").read_bytes(), pure_python=True)
            if h["typesize"] != 4 or len(raw) != CR * CT * 4:
                fail(f"{chunk_dir}/{r}.{c}: bad chunk")
            decoded[(r, c)] = raw
    parts = []
    for ch in range(NCH):
        r, k = divmod(ch, CR)
        for c in range(NT // CT):
            parts.append(decoded[(r, c)][k * CT * 4:(k + 1) * CT * 4])
    return b"".join(parts)


def lattice_dev(seg: array) -> float:
    u = sorted(set(seg))
    gaps = sorted(u[i + 1] - u[i] for i in range(len(u) - 1))
    g0 = gaps[0]
    near = [g for g in gaps if g < 1.5 * g0]
    step = near[len(near) // 2]  # median unit gap
    # Walk the distinct values, assigning integer codes gap by gap and refining
    # the step from the accumulated span; then measure every value's offset.
    ks = [0]
    for i in range(1, len(u)):
        ks.append(ks[-1] + round((u[i] - u[i - 1]) / step))
        if ks[-1] >= 50:
            step = (u[i] - u[0]) / ks[-1]
    return max(abs((x - u[0]) / step - k) for x, k in zip(u, ks)), step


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
        shots = [int(r["shot"]) for r in csv.DictReader(fh, delimiter="\t")]
    idx = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in idx.read_text(encoding="utf-8").splitlines() if line.strip()]
    if [r.get("shot") for r in rows] != shots:
        fail("index shots differ from selected_shots.tsv")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        fail(f"sample directory contents differ from index: {on_disk}")
    nvals = NCH * NT
    digests = set()
    total = 0
    quiet = []
    half_step = []
    step_lo, step_hi = 1.0, 0.0
    for r in rows:
        for k in REQUIRED:
            if k not in r:
                fail(f"index row missing {k}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"], r["value_count"], r["sample_size_bytes"]) != (
                DATASET_ID, SERIES_ID, "float", 32, "little", 4, nvals, nvals * 4):
            fail(f"index row fields wrong for shot {r['shot']}")
        if r["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/shot_{r['shot']:05d}.bin":
            fail(f"unexpected sample_path {r['sample_path']}")
        p = root / r["sample_path"]
        data = p.read_bytes()
        if len(data) != nvals * 4:
            fail(f"{p}: size {len(data)}")
        dig = hashlib.sha256(data).hexdigest()
        if dig != r["sha256"]:
            fail(f"{p}: sha256 differs from index")
        if dig in digests:
            fail(f"{p}: duplicate sample")
        digests.add(dig)
        ref = rederive(root / "downloads" / DATASET_ID / "shots" / str(r["shot"]) / "tcam")
        if ref != data:
            fail(f"{p}: bytes differ from independent pure-Python re-derivation")
        v = array("f")
        v.frombytes(data)
        if sys.byteorder != "little":
            v.byteswap()
        bad = sum(1 for x in v if not math.isfinite(x))
        if bad:
            fail(f"shot {r['shot']}: {bad} NaN/inf values")
        per_ch = []
        steps = []
        worst_dev = 0.0
        for ch in range(NCH):
            seg = v[ch * NT:(ch + 1) * NT]
            d = len(set(seg))
            if d < 64 or min(seg) == max(seg):
                fail(f"shot {r['shot']}: chord {ch} constant/degenerate ({d} distinct)")
            per_ch.append(d)
            dev, step = lattice_dev(seg)
            worst_dev = max(worst_dev, dev)
            steps.append(step)
        if worst_dev > 0.05:
            fail(f"shot {r['shot']}: off-lattice values (dev {worst_dev:.3f} steps)")
        # single ADC tick-lattice regime: every chord at ~4.8e-6 V/step
        if any(s < 3e-6 for s in steps):
            half_step.append(r["shot"])
        if not all(4.5e-6 <= s <= 5.1e-6 for s in steps):
            fail(f"shot {r['shot']}: per-chord steps outside [4.5e-6, 5.1e-6] V: {steps}")
        step_lo, step_hi = min(step_lo, min(steps)), max(step_hi, max(steps))
        lo, hi, distinct = min(v), max(v), len(set(v))
        if (lo, hi, distinct, per_ch) != (r["min"], r["max"], r["distinct_values"], r["channel_distinct"]):
            fail(f"shot {r['shot']}: stats differ from index")
        total += len(data)
        quiet.append(r["core_quiet_fraction"])
        print(f"verified shot={r['shot']} min={lo:.6f} max={hi:.6f} distinct={distinct} "
              f"min_ch_distinct={min(per_ch)} lattice_dev={worst_dev:.4f}")
        sys.stdout.flush()
    if len(rows) != ms["sample_count"] or total != ms["total_size_bytes"]:
        fail(f"manifest totals {ms['sample_count']}/{ms['total_size_bytes']} != realized {len(rows)}/{total}")
    if half_step:
        fail(f"half-step (~2.4e-6 V) shots present: {half_step}")
    print(f"single lattice regime: 0 half-step shots; chord steps {step_lo:.4e}..{step_hi:.4e} V")
    q = sorted(quiet)
    print(f"core-chord quiet fraction min={q[0]:.3f} median={q[len(q) // 2]:.3f} max={q[-1]:.3f}")
    print(f"verify ok samples={len(rows)} bytes={total}")


if __name__ == "__main__":
    main()
