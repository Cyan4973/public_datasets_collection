#!/usr/bin/env python3
"""Shared constants, plan loading, transposition and content rules for build and verify."""
from __future__ import annotations

import array
import collections
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import twente_plan as tp  # noqa: E402

DATASET_ID = "hf_openhrf_twente_passive_cavitation_rf_i16"
SERIES_ID = "twente_passive_cavitation_rf_i16"
SAMPLE_REL = f"samples/{DATASET_ID}/{SERIES_ID}"
DOWNLOAD_REL = f"downloads/{DATASET_ID}"

# --- content rules (identical in build and verify; every violation is fatal) --
# Authoring probes (8 frames of the 10/100/500/1000 kPa files): mean -0.022 to
# -0.023 in every file, odd-value share 0.499-0.500, modal value 0 (share
# 0.04-0.19), stdev 2.2 (10 kPa) to 125 (500 kPa), median |x| 1-24, per-element
# stdev >= 2.0. These rules pin one ADC regime (same offset, unit lattice, a
# noise floor in every frame); they are not tuned to pressure.
MEAN_RANGE = (-1.0, 1.0)
ODD_SHARE_RANGE = (0.45, 0.55)        # unit lattice (no x2/x4 gain-step regime)
ZERO_SHARE_RANGE = (0.01, 0.30)
MODE_VALUES = (-1, 0, 1)
MAX_MODE_SHARE = 0.30
MIN_DISTINCT = 16
MIN_STDEV = 1.5
MAX_ABS_P50 = 64                       # a receiver-noise floor dominates every frame
MIN_ELEMENT_STDEV = 0.5                # a flat (dead / disconnected) element trace is fatal


def load_plan(recipe_dir: Path, data_root: Path) -> list[dict]:
    """plan.tsv written by download.sh, cross-checked against files.tsv and FRAMES."""
    files = tp.read_files(recipe_dir / "files.tsv")
    by_name = {f["file"]: (i, f) for i, f in enumerate(files)}
    expected = {(f["file"], fr) for f in files for fr in tp.FRAMES}
    items = []
    for line in (data_root / DOWNLOAD_REL / "plan.tsv").read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        name, frame, addr, size = line.split("\t")
        if name not in by_name:
            raise SystemExit(f"FATAL plan row for unpinned file {name}")
        pos, f = by_name[name]
        stem = name.removesuffix(".hdf5")
        items.append({"file": name, "stem": stem, "file_pos": pos, "frame": int(frame),
                      "pressure_kpa": f["pressure_kpa"], "flow_ml_per_min": f["flow_ml_per_min"],
                      "chunk_addr": int(addr), "chunk_size": int(size),
                      "chunk_name": f"{stem}_f{int(frame):03d}"})
    if {(i["file"], i["frame"]) for i in items} != expected or len(items) != len(expected):
        raise SystemExit("FATAL plan.tsv does not hold exactly the planned frames of the pinned files")
    items.sort(key=lambda i: (i["file_pos"], i["frame"]))
    return items


def chunk_rel(item: dict) -> str:
    return f"{DOWNLOAD_REL}/chunks/{item['chunk_name']}.blosc"


def sample_name(item: dict) -> str:
    return f"{item['chunk_name']}.bin"


def to_element_major(decoded: bytes) -> bytes:
    """(16384 axial, 128 element) C-order int16 -> (128 element, 16384 axial) C-order."""
    if len(decoded) != tp.CHUNK_NBYTES:
        raise SystemExit(f"FATAL decoded frame is {len(decoded)} bytes, expected {tp.CHUNK_NBYTES}")
    src = array.array("h")
    src.frombytes(decoded)
    out = array.array("h", bytes(tp.CHUNK_NBYTES))
    for e in range(tp.N_EL):
        out[e * tp.N_AX:(e + 1) * tp.N_AX] = src[e::tp.N_EL]
    return out.tobytes()       # array was filled from LE bytes; tobytes() keeps that byte order


def values_le(sample: bytes) -> array.array:
    v = array.array("h")
    v.frombytes(sample)
    if sys.byteorder != "little":
        v.byteswap()
    return v


def frame_stats(sample: bytes) -> dict:
    """Statistics of one element-major sample (computed from the stored int16 values)."""
    v = values_le(sample)
    n = len(v)
    if n != tp.FRAME_VALUES:
        raise SystemExit(f"FATAL sample holds {n} values, expected {tp.FRAME_VALUES}")
    counts = collections.Counter(v)
    s = sum(k * c for k, c in counts.items())
    ss = sum(k * k * c for k, c in counts.items())
    abs_counts: collections.Counter = collections.Counter()
    for k, c in counts.items():
        abs_counts[abs(k)] += c

    def abs_quantile(q: float) -> int:
        target = int(q * n)
        run = 0
        for k in sorted(abs_counts):
            run += abs_counts[k]
            if run > target:
                return k
        return max(abs_counts)

    el_sd = []
    for e in range(tp.N_EL):
        t = v[e * tp.N_AX:(e + 1) * tp.N_AX]
        es, ess = sum(t), sum(x * x for x in t)
        el_sd.append(math.sqrt(max(0, ess * tp.N_AX - es * es)) / tp.N_AX)
    mode_value, mode_count = counts.most_common(1)[0]
    return {
        "value_count": n, "min": min(counts), "max": max(counts), "distinct": len(counts),
        "zeros": counts.get(0, 0), "mode_value": mode_value, "mode_share": round(mode_count / n, 6),
        "mean": round(s / n, 6), "stdev": round(math.sqrt(max(0, ss * n - s * s)) / n, 4),
        "odd_share": round(sum(c for k, c in counts.items() if k % 2) / n, 6),
        "max_abs": max(abs_counts), "abs_p50": abs_quantile(0.5), "abs_p99": abs_quantile(0.99),
        "abs_p999": abs_quantile(0.999),
        "element_stdev_min": round(min(el_sd), 4), "element_stdev_max": round(max(el_sd), 4),
    }


def check_frame(name: str, st: dict) -> None:
    problems = []
    if st["min"] == st["max"]:
        problems.append("constant")
    if not MEAN_RANGE[0] <= st["mean"] <= MEAN_RANGE[1]:
        problems.append(f"mean {st['mean']} outside {MEAN_RANGE}")
    if not ODD_SHARE_RANGE[0] <= st["odd_share"] <= ODD_SHARE_RANGE[1]:
        problems.append(f"odd-value share {st['odd_share']} outside {ODD_SHARE_RANGE}")
    zero_share = st["zeros"] / st["value_count"]
    if not ZERO_SHARE_RANGE[0] <= zero_share <= ZERO_SHARE_RANGE[1]:
        problems.append(f"zero share {zero_share:.3f} outside {ZERO_SHARE_RANGE}")
    if st["mode_value"] not in MODE_VALUES or st["mode_share"] > MAX_MODE_SHARE:
        problems.append(f"modal value {st['mode_value']} share {st['mode_share']}")
    if st["distinct"] < MIN_DISTINCT:
        problems.append(f"only {st['distinct']} distinct values")
    if st["stdev"] < MIN_STDEV:
        problems.append(f"stdev {st['stdev']} < {MIN_STDEV}")
    if st["abs_p50"] > MAX_ABS_P50:
        problems.append(f"median |x| {st['abs_p50']} > {MAX_ABS_P50} (no noise floor)")
    if st["element_stdev_min"] < MIN_ELEMENT_STDEV:
        problems.append(f"an element trace is flat (stdev {st['element_stdev_min']})")
    if problems:
        raise SystemExit(f"FATAL {name}: " + "; ".join(problems))


def index_row(item: dict, st: dict, digest: str, size: int) -> dict:
    return {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID,
        "sample_path": f"{SAMPLE_REL}/{sample_name(item)}",
        "numeric_kind": "int", "bit_width": 16, "endianness": "little",
        "element_size_bytes": 2, "sample_size_bytes": size, "value_count": st["value_count"],
        "sample_shape": [tp.N_EL, tp.N_AX], "sample_axes": ["element", "axial_sample"],
        "source_file": item["file"], "frame": item["frame"],
        "pressure_kpa": item["pressure_kpa"], "flow_ml_per_min": float(item["flow_ml_per_min"]),
        "chunk_addr": item["chunk_addr"], "chunk_size": item["chunk_size"],
        "min": st["min"], "max": st["max"], "distinct": st["distinct"], "zeros": st["zeros"],
        "mean": st["mean"], "stdev": st["stdev"], "mode_share": st["mode_share"],
        "abs_p50": st["abs_p50"], "abs_p99": st["abs_p99"], "abs_p999": st["abs_p999"],
        "max_abs": st["max_abs"], "element_stdev_min": st["element_stdev_min"],
        "element_stdev_max": st["element_stdev_max"], "sha256": digest,
    }
