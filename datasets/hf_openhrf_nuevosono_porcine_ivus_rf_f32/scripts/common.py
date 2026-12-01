#!/usr/bin/env python3
"""Shared constants, plan loading and content rules for build and verify."""
from __future__ import annotations

import array
import collections
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import zea_plan as zp  # noqa: E402

DATASET_ID = "hf_openhrf_nuevosono_porcine_ivus_rf_f32"
SERIES_ID = "nuevosono_ivus_rf_rotation_frame_f32"
SAMPLE_REL = f"samples/{DATASET_ID}/{SERIES_ID}"
DOWNLOAD_REL = f"downloads/{DATASET_ID}"
MIN_DISTINCT = 10000        # distinct float32 bit patterns per frame
MAX_MODE_SHARE = 0.01       # share of the most frequent bit pattern
MAX_ZERO_SHARE = 0.01       # share of +-0.0
MAX_EXTREME_SHARE = 0.001   # share of values equal to the frame min or max (clipping)
_EXP_MASK = 0x7F800000


def chunk_name(stem: str, frame: int, row0: int) -> str:
    return f"{stem}_f{frame:03d}_r{row0:03d}.blosc"


def load_plan(recipe_dir: Path, data_root: Path) -> list[dict]:
    """Frames of plan.tsv (written by download.sh), cross-checked against the pinned acquisitions."""
    acqs = {a["file"]: a for a in zp.read_acquisitions(recipe_dir / "acquisitions.tsv")}
    plan_path = data_root / DOWNLOAD_REL / "plan.tsv"
    frames: dict[tuple[str, int], dict] = {}
    for line in plan_path.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        name, frame, row0, addr, size, valid = line.split("\t")
        acq = acqs.get(name)
        if acq is None:
            raise SystemExit(f"FATAL plan row for unpinned file {name}")
        stem = name.removesuffix(".hdf5")
        key = (name, int(frame))
        item = frames.setdefault(key, {
            "file": name, "acquisition": stem, "frame": int(frame), "n_tx": acq["n_tx"],
            "n_frames": acq["n_frames"], "rotation": acq["rotation"],
            "name": f"{stem}_f{int(frame):03d}", "chunks": []})
        item["chunks"].append({"row0": int(row0), "addr": int(addr), "size": int(size), "valid_rows": int(valid),
                               "rel": f"{DOWNLOAD_REL}/chunks/{chunk_name(stem, int(frame), int(row0))}"})
    expected = sorted((a["file"], f) for a in acqs.values() for f in zp.planned_frames(a["n_frames"], a["n_tx"]))
    if expected != sorted(frames):
        raise SystemExit("FATAL plan.tsv does not hold exactly the planned frames of the pinned acquisitions")
    items = [frames[k] for k in expected]
    for item in items:
        layout = [(c["row0"], c["valid_rows"]) for c in item["chunks"]]
        if layout != zp.chunk_rows(item["n_tx"]):
            raise SystemExit(f"FATAL {item['name']}: chunk rows {layout} != {zp.chunk_rows(item['n_tx'])}")
    return items


def frame_stats(sample: bytes, n_tx: int) -> dict:
    expected = n_tx * zp.N_AX
    if len(sample) != expected * 4:
        raise SystemExit(f"FATAL frame holds {len(sample)} bytes, expected {expected * 4}")
    bits = array.array("I")
    bits.frombytes(sample)
    vals = array.array("f")
    vals.frombytes(sample)
    if sys.byteorder != "little":
        bits.byteswap()
        vals.byteswap()
    nonfinite = sum(1 for b in bits if b & _EXP_MASK == _EXP_MASK)
    counts = collections.Counter(bits)
    mode_bits, mode_count = counts.most_common(1)[0]
    stats = {"value_count": expected, "nonfinite": nonfinite, "distinct": len(counts),
             "zeros": counts.get(0, 0) + counts.get(0x80000000, 0),
             "mode_share": round(mode_count / expected, 6)}
    if nonfinite:
        return stats
    lo, hi = min(vals), max(vals)
    stats.update({"min": lo, "max": hi, "n_at_min": vals.count(lo), "n_at_max": vals.count(hi)})
    dead = []
    for line in range(n_tx):
        seg = vals[line * zp.N_AX:(line + 1) * zp.N_AX]
        if min(seg) == max(seg):
            dead.append(line)
    stats["dead_lines"] = dead
    return stats


def check_degenerate(name: str, stats: dict) -> None:
    n = stats["value_count"]
    if stats["nonfinite"]:
        raise SystemExit(f"FATAL {name}: {stats['nonfinite']} NaN/Inf values")
    if stats["distinct"] < MIN_DISTINCT:
        raise SystemExit(f"FATAL {name}: only {stats['distinct']} distinct values")
    if stats["mode_share"] > MAX_MODE_SHARE:
        raise SystemExit(f"FATAL {name}: modal bit pattern covers {stats['mode_share']:.4f} of the frame")
    if stats["zeros"] > MAX_ZERO_SHARE * n:
        raise SystemExit(f"FATAL {name}: {stats['zeros']} zero values")
    if max(stats["n_at_min"], stats["n_at_max"]) > MAX_EXTREME_SHARE * n:
        raise SystemExit(f"FATAL {name}: {stats['n_at_min']}/{stats['n_at_max']} values at min/max (clipping)")
    if stats["min"] == stats["max"]:
        raise SystemExit(f"FATAL {name}: constant frame")


def index_row(item: dict, stats: dict, digest: str, size: int) -> dict:
    return {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID,
        "sample_path": f"{SAMPLE_REL}/{item['name']}.bin",
        "numeric_kind": "float", "bit_width": 32, "endianness": "little", "float_format": "ieee754",
        "element_size_bytes": 4, "sample_size_bytes": size, "value_count": stats["value_count"],
        "sample_shape": [item["n_tx"], zp.N_AX], "sample_axes": ["a_line", "fast_time_sample"],
        "n_tx": item["n_tx"], "source_file": item["file"], "acquisition": item["acquisition"],
        "frame": item["frame"], "n_frames": item["n_frames"], "rotation": item["rotation"],
        "chunks": [[c["row0"], c["addr"], c["size"], c["valid_rows"]] for c in item["chunks"]],
        "min": stats["min"], "max": stats["max"], "distinct": stats["distinct"], "zeros": stats["zeros"],
        "mode_share": stats["mode_share"], "n_at_min": stats["n_at_min"], "n_at_max": stats["n_at_max"],
        "sha256": digest,
    }
