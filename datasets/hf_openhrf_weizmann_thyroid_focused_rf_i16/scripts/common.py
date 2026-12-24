#!/usr/bin/env python3
"""Shared constants, plan loading, statistics and content rules (download screen, build, verify)."""
from __future__ import annotations

import array
import collections
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import weizmann_plan as wp  # noqa: E402

DATASET_ID = "hf_openhrf_weizmann_thyroid_focused_rf_i16"
SERIES_ID = "weizmann_thyroid_focused_rf_i16"
SAMPLE_REL = f"samples/{DATASET_ID}/{SERIES_ID}"
DOWNLOAD_REL = f"downloads/{DATASET_ID}"
SLAB = wp.N_AX * wp.N_EL                 # values per transmit event (278,528)

# --- content rules --------------------------------------------------------
# Identical in the download screen (a chunk that breaks a rule is treated as a
# dropped frame and replaced by the next frame, see weizmann_plan.targets) and
# in build/verify (where a violation is fatal). Authoring probes (8 chunks of
# 4 subjects): mean -0.02..-0.03, odd share 0.50, modal value 0 (3.5-5.0%),
# stdev 160-392, median |x| 9-18, extremes +-6,300..15,000, 6,100-12,200
# distinct values, per-element stdev >= 4.4. The rules pin one ADC regime and
# reject empty/partial transfers; they are not tuned to anatomy or gain.
MEAN_RANGE = (-2.0, 2.0)
ODD_SHARE_RANGE = (0.45, 0.55)           # unit lattice
ZERO_SHARE_RANGE = (0.005, 0.30)
MODE_VALUES = (-1, 0, 1)
MAX_MODE_SHARE = 0.30
MIN_DISTINCT = 256
MIN_STDEV = 10.0
MAX_ABS_P50 = 128
MIN_MAX_ABS = 256                        # echoes / transmit ringdown present
MIN_ELEMENT_STDEV = 1.0                  # a flat (dead / not transferred) element is a drop
MIN_TX_STDEV = 5.0                       # a flat transmit event inside the chunk is a drop


def chunk_name(file: str, frame: int) -> str:
    return f"{file.removesuffix('.hdf5')}_f{frame:04d}"


def load_plan(recipe_dir: Path, data_root: Path) -> list[dict]:
    """plan.tsv written by download.sh, cross-checked against files.tsv and the frame rule."""
    files = wp.read_files(recipe_dir / "files.tsv")
    by_name = {f["file"]: i for i, f in enumerate(files)}
    items = []
    for line in (data_root / DOWNLOAD_REL / "plan.tsv").read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        name, base, frame, addr, size = line.split("\t")
        if name not in by_name:
            raise SystemExit(f"FATAL plan row for unpinned file {name}")
        items.append({"file": name, "file_pos": by_name[name], "base_frame": int(base),
                      "frame": int(frame), "chunk_addr": int(addr), "chunk_size": int(size),
                      "chunk_name": chunk_name(name, int(frame))})
    per_file = collections.Counter(i["file"] for i in items)
    if set(per_file) != set(by_name) or any(v != len(wp.FRACTIONS) for v in per_file.values()):
        raise SystemExit("FATAL plan.tsv does not hold 3 chunks for each of the 29 pinned files")
    items.sort(key=lambda i: (i["file_pos"], i["base_frame"]))
    return items


def chunk_rel(item: dict) -> str:
    return f"{DOWNLOAD_REL}/chunks/{item['chunk_name']}.blosc"


def sample_name(item: dict) -> str:
    return f"{item['chunk_name']}_tx{wp.TX_START:03d}.bin"


def values_le(sample: bytes) -> array.array:
    v = array.array("h")
    v.frombytes(sample)
    if sys.byteorder != "little":
        v.byteswap()
    return v


def _sd(seq) -> float:
    n = len(seq)
    s = sum(seq)
    ss = sum(x * x for x in seq)
    return math.sqrt(max(0, ss * n - s * s)) / n


def chunk_stats(sample: bytes) -> dict:
    """Statistics of one decoded chunk (stored int16 values, native order (tx, axial, element))."""
    v = values_le(sample)
    n = len(v)
    if n != wp.CHUNK_VALUES:
        raise SystemExit(f"FATAL chunk holds {n} values, expected {wp.CHUNK_VALUES}")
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

    el_sd = [_sd(v[e::wp.N_EL]) for e in range(wp.N_EL)]
    tx_sd = [_sd(v[t * SLAB:(t + 1) * SLAB]) for t in range(wp.TX_PER_CHUNK)]
    mode_value, mode_count = counts.most_common(1)[0]
    return {
        "value_count": n, "min": min(counts), "max": max(counts), "distinct": len(counts),
        "zeros": counts.get(0, 0), "mode_value": mode_value, "mode_share": round(mode_count / n, 6),
        "mean": round(s / n, 6), "stdev": round(math.sqrt(max(0, ss * n - s * s)) / n, 4),
        "odd_share": round(sum(c for k, c in counts.items() if k % 2) / n, 6),
        "max_abs": max(abs_counts), "abs_p50": abs_quantile(0.5), "abs_p99": abs_quantile(0.99),
        "abs_p999": abs_quantile(0.999),
        "element_stdev_min": round(min(el_sd), 4), "element_stdev_max": round(max(el_sd), 4),
        "transmit_stdev_min": round(min(tx_sd), 4), "transmit_stdev_max": round(max(tx_sd), 4),
    }


def rule_problems(st: dict) -> list[str]:
    problems = []
    if st["min"] == st["max"]:
        problems.append("constant")
    if not MEAN_RANGE[0] <= st["mean"] <= MEAN_RANGE[1]:
        problems.append(f"mean {st['mean']} outside {MEAN_RANGE}")
    if not ODD_SHARE_RANGE[0] <= st["odd_share"] <= ODD_SHARE_RANGE[1]:
        problems.append(f"odd-value share {st['odd_share']} outside {ODD_SHARE_RANGE}")
    zero_share = st["zeros"] / st["value_count"]
    if not ZERO_SHARE_RANGE[0] <= zero_share <= ZERO_SHARE_RANGE[1]:
        problems.append(f"zero share {zero_share:.4f} outside {ZERO_SHARE_RANGE}")
    if st["mode_value"] not in MODE_VALUES or st["mode_share"] > MAX_MODE_SHARE:
        problems.append(f"modal value {st['mode_value']} share {st['mode_share']}")
    if st["distinct"] < MIN_DISTINCT:
        problems.append(f"only {st['distinct']} distinct values")
    if st["stdev"] < MIN_STDEV:
        problems.append(f"stdev {st['stdev']} < {MIN_STDEV}")
    if st["abs_p50"] > MAX_ABS_P50:
        problems.append(f"median |x| {st['abs_p50']} > {MAX_ABS_P50}")
    if st["max_abs"] < MIN_MAX_ABS:
        problems.append(f"max |x| {st['max_abs']} < {MIN_MAX_ABS} (no echoes)")
    if st["element_stdev_min"] < MIN_ELEMENT_STDEV:
        problems.append(f"an element is flat (stdev {st['element_stdev_min']})")
    if st["transmit_stdev_min"] < MIN_TX_STDEV:
        problems.append(f"a transmit event is flat (stdev {st['transmit_stdev_min']})")
    return problems


def check_chunk(name: str, st: dict) -> None:
    problems = rule_problems(st)
    if problems:
        raise SystemExit(f"FATAL {name}: " + "; ".join(problems))


def index_row(item: dict, st: dict, digest: str, size: int) -> dict:
    return {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID,
        "sample_path": f"{SAMPLE_REL}/{sample_name(item)}",
        "numeric_kind": "int", "bit_width": 16, "endianness": "little",
        "element_size_bytes": 2, "sample_size_bytes": size, "value_count": st["value_count"],
        "sample_shape": [wp.TX_PER_CHUNK, wp.N_AX, wp.N_EL],
        "sample_axes": ["transmit", "axial_sample", "receive_element"],
        "source_file": item["file"], "base_frame": item["base_frame"], "frame": item["frame"],
        "transmit_start": wp.TX_START, "transmit_count": wp.TX_PER_CHUNK,
        "chunk_addr": item["chunk_addr"], "chunk_size": item["chunk_size"],
        "min": st["min"], "max": st["max"], "distinct": st["distinct"], "zeros": st["zeros"],
        "mean": st["mean"], "stdev": st["stdev"], "mode_share": st["mode_share"],
        "abs_p50": st["abs_p50"], "abs_p99": st["abs_p99"], "abs_p999": st["abs_p999"],
        "max_abs": st["max_abs"], "element_stdev_min": st["element_stdev_min"],
        "element_stdev_max": st["element_stdev_max"], "transmit_stdev_min": st["transmit_stdev_min"],
        "transmit_stdev_max": st["transmit_stdev_max"], "sha256": digest,
    }
