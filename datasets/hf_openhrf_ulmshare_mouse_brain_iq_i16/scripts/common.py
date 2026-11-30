#!/usr/bin/env python3
"""Shared constants, plan loading and content rules for build and verify."""
from __future__ import annotations

import array
import collections
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import zea_plan as zp  # noqa: E402

DATASET_ID = "hf_openhrf_ulmshare_mouse_brain_iq_i16"
SERIES_ID = "ulm_l22_14v_planewave_iq_i16"
SAMPLE_REL = f"samples/{DATASET_ID}/{SERIES_ID}"
DOWNLOAD_REL = f"downloads/{DATASET_ID}"
MIN_DISTINCT = 1000
MAX_MODE_SHARE = 0.20
FULL_SCALE = 16384          # 14-bit magnitude reached by the Verasonics IQ conversion


def chunk_rel(item: dict) -> str:
    return f"{DOWNLOAD_REL}/chunks/{item['name']}.blosc"


def load_plan(recipe_dir: Path, data_root: Path) -> list[dict]:
    """plan.tsv written by download.sh, cross-checked against the pinned acquisition list."""
    acqs = {a["file"]: a for a in zp.read_acquisitions(recipe_dir / "acquisitions.tsv")}
    plan_path = data_root / DOWNLOAD_REL / "plan.tsv"
    items = []
    for line in plan_path.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        name, frame, addr, size, n_ax, nbytes = line.split("\t")
        acq = acqs.get(name)
        if acq is None:
            raise SystemExit(f"FATAL plan row for unpinned file {name}")
        if int(n_ax) != acq["n_ax"] or int(nbytes) != zp.N_TX * acq["n_ax"] * zp.N_EL * 4:
            raise SystemExit(f"FATAL plan row {name} frame {frame}: n_ax/nbytes disagree with pins")
        stem = name.removesuffix(".hdf5").removesuffix("_zea")
        items.append({"file": name, "acquisition": stem, "frame": int(frame), "chunk_addr": int(addr),
                      "chunk_size": int(size), "n_ax": int(n_ax), "chunk_nbytes": int(nbytes),
                      "name": f"{stem}_f{int(frame):06d}"})
    expected = [(a["file"], f) for a in acqs.values() for f in zp.planned_frames(a["n_frames"])]
    if sorted(expected) != sorted((i["file"], i["frame"]) for i in items):
        raise SystemExit("FATAL plan.tsv does not hold exactly the planned frames of the pinned acquisitions")
    return items


def frame_stats(decoded: bytes, n_ax: int) -> dict:
    values = array.array("h")
    values.frombytes(decoded)
    if sys.byteorder != "little":
        values.byteswap()
    expected = zp.N_TX * n_ax * zp.N_EL * 2
    if len(values) != expected:
        raise SystemExit(f"FATAL decoded frame holds {len(values)} values, expected {expected}")
    counts = collections.Counter(values)
    row = zp.N_EL * 2
    dead = []
    for element in range(zp.N_EL):
        if not any(values[2 * element::row]) and not any(values[2 * element + 1::row]):
            dead.append(element)
    mode_value, mode_count = counts.most_common(1)[0]
    return {
        "value_count": len(values), "min": min(counts), "max": max(counts), "distinct": len(counts),
        "zeros": counts.get(0, 0), "mode_value": mode_value, "mode_share": round(mode_count / len(values), 6),
        "saturated_14bit": sum(n for v, n in counts.items() if abs(v) == FULL_SCALE),
        "beyond_14bit": sum(n for v, n in counts.items() if abs(v) > FULL_SCALE),
        "dead_elements": dead,
    }


def check_degenerate(name: str, stats: dict) -> None:
    if stats["distinct"] < MIN_DISTINCT:
        raise SystemExit(f"FATAL {name}: only {stats['distinct']} distinct values")
    if stats["mode_share"] > MAX_MODE_SHARE:
        raise SystemExit(f"FATAL {name}: modal value {stats['mode_value']} covers {stats['mode_share']:.3f} of the frame")
    if stats["min"] == stats["max"]:
        raise SystemExit(f"FATAL {name}: constant frame")


def index_row(item: dict, stats: dict, digest: str, size: int) -> dict:
    return {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID,
        "sample_path": f"{SAMPLE_REL}/{item['name']}.bin",
        "numeric_kind": "int", "bit_width": 16, "endianness": "little",
        "element_size_bytes": 2, "sample_size_bytes": size, "value_count": stats["value_count"],
        "sample_shape": [zp.N_TX, item["n_ax"], zp.N_EL, 2],
        "sample_axes": ["transmit", "axial_sample", "receive_element", "iq"],
        "source_file": item["file"], "acquisition": item["acquisition"], "frame": item["frame"],
        "chunk_addr": item["chunk_addr"], "chunk_size": item["chunk_size"],
        "min": stats["min"], "max": stats["max"], "distinct": stats["distinct"], "zeros": stats["zeros"],
        "mode_share": stats["mode_share"], "saturated_14bit": stats["saturated_14bit"],
        "beyond_14bit": stats["beyond_14bit"], "sha256": digest,
    }
