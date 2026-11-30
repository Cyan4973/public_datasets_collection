#!/usr/bin/env python3
"""Validate downloads and build samples for fairmast_xsx_tcam_soft_xray_f32.

Each selected MAST shot's level-1 xsx/tcam Zarr array (18 x 300000, <f4,
chunks 3 x 75000, Blosc LZ4 byte-shuffle) is decoded and reassembled in C
order (channel, time) into one raw little-endian float32 sample. Values are
copied bit-for-bit; nothing is rescaled or requantised.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import sys
from array import array
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import blosc_lz4  # noqa: E402
import tcam_common as tc  # noqa: E402

DATASET_ID = "fairmast_xsx_tcam_soft_xray_f32"
SERIES_ID = "xsx_tcam_soft_xray_f32"
NCH, NT = tc.SHAPE
CR, CT = tc.CHUNKS
GR, GT = tc.GRID
SAMPLE_VALUES = NCH * NT
SAMPLE_BYTES = SAMPLE_VALUES * 4
MIN_CHANNEL_DISTINCT = 64     # per chord over the full 300,000-sample trace
MAX_LATTICE_DEV = 0.05        # every gap between distinct values is an integer number of steps
BASELINE_SAMPLES = 4000       # first 8 ms (t = -10 .. -2 ms), before breakdown
QUIET_WINDOW = 500            # 1 ms windows for the quiet-fraction statistic
SAT_V = 0.155                 # a chord max >= +SAT_V (or min <= -SAT_V) is at the digitizer rail (~+/-0.157 V)


def read_tsv(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def validate_downloads(args: argparse.Namespace) -> None:
    dl = Path(args.download_dir)
    shots = [r["shot"] for r in read_tsv(Path(args.shots))]
    if len(shots) != args.expected_shots or len(set(shots)) != len(shots):
        raise SystemExit(f"selected shot count {len(shots)} != {args.expected_shots}")
    rows = read_tsv(Path(args.sources))
    by_shot: dict[str, set] = {}
    for r in rows:
        by_shot.setdefault(r["shot"], set()).add(r["name"])
    want = {".zarray", ".zattrs"} | set(tc.chunk_names())
    for shot in shots:
        if by_shot.get(shot, set()) != want:
            raise SystemExit(f"shot {shot}: pinned object set incomplete ({len(by_shot.get(shot, ()))})")
        base = dl / "shots" / shot / "tcam"
        z = json.loads((base / ".zarray").read_text(encoding="utf-8"))
        if not tc.zarray_ok(z):
            raise SystemExit(f"shot {shot}: xsx/tcam/.zarray layout mismatch {z}")
        a = json.loads((base / ".zattrs").read_text(encoding="utf-8"))
        if not tc.attrs_ok(a, int(shot)):
            raise SystemExit(f"shot {shot}: xsx/tcam/.zattrs no longer matches the pinned attributes")
        for n in tc.chunk_names():
            p = base / n
            h = blosc_lz4.parse_header(p.read_bytes()[:16])
            if (h["version"] != 2 or h["compcode"] != blosc_lz4.LZ4_CODE or h["typesize"] != 4
                    or h["nbytes"] != tc.CHUNK_BYTES or h["cbytes"] != p.stat().st_size):
                raise SystemExit(f"shot {shot} chunk {n}: unexpected Blosc header {h}")
    print(f"validate-downloads ok shots={len(shots)} objects={len(rows)}")


def assemble(base: Path) -> bytearray:
    out = bytearray(SAMPLE_BYTES)
    seg = CT * 4
    for n in tc.chunk_names():
        r, c = (int(v) for v in n.split("."))
        raw, h = blosc_lz4.decode((base / n).read_bytes())
        if h["typesize"] != 4 or len(raw) != tc.CHUNK_BYTES:
            raise SystemExit(f"{base}/{n}: decoded {len(raw)} bytes typesize {h['typesize']}")
        for k in range(CR):
            ch = r * CR + k
            dst = (ch * NT + c * CT) * 4
            out[dst:dst + seg] = raw[k * seg:(k + 1) * seg]
    return out


def lattice(vals: list[float]) -> tuple[float, float]:
    """Return (step, max deviation in steps) of the sorted distinct values."""
    u = sorted(set(vals))
    diffs = [u[i + 1] - u[i] for i in range(len(u) - 1)]
    m = min(diffs)
    small = [d for d in diffs if d < 1.5 * m]
    step = sum(small) / len(small)
    dev = max(abs(d / step - round(d / step)) for d in diffs)
    return step, dev


def shot_stats(payload: bytes) -> dict:
    v = array("f")
    v.frombytes(payload)
    if sys.byteorder != "little":
        v.byteswap()
    nonfinite = sum(1 for x in v if not math.isfinite(x))
    if nonfinite:
        return {"nonfinite": nonfinite}
    distinct, steps, devs, p2p = [], [], [], []
    for ch in range(NCH):
        seg = v[ch * NT:(ch + 1) * NT]
        d = len(set(seg))
        distinct.append(d)
        lo, hi = min(seg), max(seg)
        p2p.append(hi - lo)
        if d >= 2:
            s, dev = lattice(list(seg))
        else:
            s, dev = 0.0, 0.0
        steps.append(s)
        devs.append(dev)
    sat_frac, sat_ch, longest_run = 0.0, 0, 0
    base_rms = []
    for ch in range(NCH):
        seg = v[ch * NT:(ch + 1) * NT]
        b = seg[:BASELINE_SAMPLES]
        bm = sum(b) / len(b)
        base_rms.append(math.sqrt(sum((x - bm) ** 2 for x in b) / len(b)))
        hi, lo = max(seg), min(seg)
        f = sum(1 for x in seg if (x == hi and hi >= SAT_V) or (x == lo and lo <= -SAT_V)) / NT
        if f > sat_frac:
            sat_frac, sat_ch = f, ch
        run = best = 1
        for i in range(1, NT):
            run = run + 1 if seg[i] == seg[i - 1] else 1
            if run > best:
                best = run
        longest_run = max(longest_run, best)
    core = v[tc.CORE_CHANNEL * NT:(tc.CORE_CHANNEL + 1) * NT]
    base = core[:BASELINE_SAMPLES]
    mu = sum(base) / len(base)
    sigma = math.sqrt(sum((x - mu) ** 2 for x in base) / len(base))
    thr = max(5 * sigma, 0.001)
    nwin = NT // QUIET_WINDOW
    quiet = 0
    for w in range(nwin):
        seg = core[w * QUIET_WINDOW:(w + 1) * QUIET_WINDOW]
        if abs(sum(seg) / QUIET_WINDOW - mu) < thr:
            quiet += 1
    return {
        "nonfinite": 0,
        "min": min(v),
        "max": max(v),
        "distinct_values": len(set(v)),
        "channel_distinct": distinct,
        "min_channel_distinct": min(distinct),
        "channel_step_v": [float(f"{s:.6e}") for s in steps],
        "max_lattice_dev": max(devs),
        "channel_p2p_v": [round(x, 6) for x in p2p],
        "core_quiet_fraction": quiet / nwin,
        "max_full_scale_fraction": round(sat_frac, 6),
        "max_full_scale_chord": sat_ch,
        "longest_constant_run": longest_run,
        "channel_baseline_rms_v": [float(f"{x:.4e}") for x in base_rms],
    }


def check_shot(shot: str, st: dict) -> None:
    if st["nonfinite"]:
        raise SystemExit(f"shot {shot}: {st['nonfinite']} NaN/inf values (fill_value NaN)")
    if st["min_channel_distinct"] < MIN_CHANNEL_DISTINCT:
        ch = st["channel_distinct"].index(st["min_channel_distinct"])
        raise SystemExit(f"shot {shot}: chord {ch} dead/degenerate ({st['min_channel_distinct']} distinct values)")
    if st["max_lattice_dev"] > MAX_LATTICE_DEV:
        raise SystemExit(f"shot {shot}: values are off the per-chord ADC lattice (dev {st['max_lattice_dev']:.3f})")
    # One ADC tick-lattice regime only: ~4.8e-6 V/step, full scale ~0.158 V.
    # The early-2010 halved-range configuration (~2.4e-6 V/step, ~0.078 V) is a
    # different lattice and is rejected.
    steps = st["channel_step_v"]
    if not all(tc.STEP_LO <= s <= tc.STEP_HI for s in steps):
        raise SystemExit(f"shot {shot}: per-chord step outside [{tc.STEP_LO}, {tc.STEP_HI}] V: {steps}")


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
        base = dl / shot / "tcam"
        z = json.loads((base / ".zarray").read_text(encoding="utf-8"))
        a = json.loads((base / ".zattrs").read_text(encoding="utf-8"))
        if not tc.zarray_ok(z) or not tc.attrs_ok(a, int(shot)):
            raise SystemExit(f"shot {shot}: metadata mismatch")
        payload = assemble(base)
        st = shot_stats(payload)
        check_shot(shot, st)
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
            "numeric_kind": "float",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(payload),
            "value_count": SAMPLE_VALUES,
            "sample_shape": [NCH, NT],
            "sample_axes": ["channel", "time"],
            "natural_record_kind": "mast_shot_xsx_tcam_array",
            "source_format": "zarr_v2_blosc1_lz4_byteshuffle_float32",
            "source_field": "level1/shots/<shot>.zarr/xsx/tcam",
            "source_url": f"{tc.BASE}/level1/shots/{shot}.zarr/xsx/tcam/",
            "units": "V",
            "shot": int(shot),
            "uuid": a.get("uuid"),
            "selection_bin": int(row["bin"]),
            "t_first_s": row["t_first_s"],
            "dt_s": row["dt_s"],
            "sha256": digest,
            **st,
        }
        records.append(rec)
        print(f"shot={shot} min={st['min']:.6f} max={st['max']:.6f} distinct={st['distinct_values']} "
              f"min_ch_distinct={st['min_channel_distinct']} lattice_dev={st['max_lattice_dev']:.4f} "
              f"core_quiet={st['core_quiet_fraction']:.3f} sha256={digest[:16]}")
        sys.stdout.flush()
    (idx_dir / "samples.jsonl").write_text(
        "".join(json.dumps(r, sort_keys=True) + "\n" for r in records), encoding="utf-8")
    quiet = [r["core_quiet_fraction"] for r in records]
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(records),
        "value_count": sum(r["value_count"] for r in records),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in records),
        "aggregate_sha256": agg.hexdigest(),
        "core_quiet_fraction_min_median_max": [min(quiet), sorted(quiet)[len(quiet) // 2], max(quiet)],
        "max_full_scale_fraction": max((r["max_full_scale_fraction"], r["shot"], r["max_full_scale_chord"]) for r in records),
        "longest_constant_run": max((r["longest_constant_run"], r["shot"]) for r in records),
        "channel_step_v_min_max": [min(min(r["channel_step_v"]) for r in records),
                                   max(max(r["channel_step_v"]) for r in records)],
        "max_lattice_dev": max(r["max_lattice_dev"] for r in records),
        "distinct_values_min_max": [min(r["distinct_values"] for r in records), max(r["distinct_values"] for r in records)],
        "min_channel_distinct_min_max": [min(r["min_channel_distinct"] for r in records),
                                         max(r["min_channel_distinct"] for r in records)],
        "value_min_max": [min(r["min"] for r in records), max(r["max"] for r in records)],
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
