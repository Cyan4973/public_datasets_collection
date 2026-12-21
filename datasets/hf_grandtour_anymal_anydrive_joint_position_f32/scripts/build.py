#!/usr/bin/env python3
"""Build float32 ANYdrive joint-position samples from the range-fetched members.

Usage: build.py <data_root> <recipe_dir>

One sample per mission x actuator: the decoded zarr array
anymal_state_actuator/NN_state_joint_position ('<f8', [N]) narrowed to IEEE-754
float32 little-endian. The narrowing is accepted only when it is exact for
every value (the drive publishes float32; the zarr container widened it).
"""
from __future__ import annotations

import hashlib
import json
import math
import struct
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gt_zarr as gz  # noqa: E402
from validate_download import load_targets, range_path  # noqa: E402

DATASET_ID = "hf_grandtour_anymal_anydrive_joint_position_f32"
SERIES_ID = "anydrive_joint_position_f32"
JOINTS = ["LF_HAA", "LF_HFE", "LF_KFE", "RF_HAA", "RF_HFE", "RF_KFE",
          "LH_HAA", "LH_HFE", "LH_KFE", "RH_HAA", "RH_HFE", "RH_KFE"]
# Sample-level exclusion rules (verify.py re-applies the same constants):
MIN_VALUES = 1000            # natural-record floor
MAX_MODAL_FRACTION = 0.80    # one exact value covering >= 80% of a sample = fill-like standstill
MIN_DISTINCT = 100           # structurally degenerate below this
MIN_LATTICE_FRACTION = 0.999  # share of values equal to f32(k * f32(2*pi/2^18))
TICK_F32 = struct.unpack("<f", struct.pack("<f", 2 * math.pi / 2 ** 18))[0]


def to_f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", x))[0]


def analyse(raw64: bytes) -> tuple[bytes | None, dict]:
    n = len(raw64) // 8
    v = struct.unpack(f"<{n}d", raw64)
    st = {"value_count": n}
    nonfinite = sum(1 for x in v if not math.isfinite(x))
    st["nonfinite"] = nonfinite
    if nonfinite:
        return None, st
    raw32 = struct.pack(f"<{n}f", *v)
    back = struct.unpack(f"<{n}f", raw32)
    exact = sum(1 for a, b in zip(v, back) if a == b)
    st["f32_roundtrip_fraction"] = exact / n
    if exact != n:
        return None, st
    ks = [round(x / TICK_F32) for x in back]
    on = sum(1 for k, x in zip(ks, back) if to_f32(k * TICK_F32) == x)
    st["lattice_fraction"] = on / n
    st["tick_min"], st["tick_max"] = min(ks), max(ks)
    cnt = Counter(back)
    modal_val, modal_n = cnt.most_common(1)[0]
    st["distinct"] = len(cnt)
    st["modal_fraction"] = modal_n / n
    st["modal_value"] = modal_val
    st["repeat_prev_fraction"] = sum(1 for i in range(1, n) if back[i] == back[i - 1]) / max(1, n - 1)
    st["min"], st["max"] = min(back), max(back)
    return raw32, st


def exclusion_reason(st: dict) -> str | None:
    if st["value_count"] < MIN_VALUES:
        return "below_min_values"
    if st.get("nonfinite"):
        return "nonfinite_values"
    if st.get("f32_roundtrip_fraction", 0) != 1.0:
        return "not_float32_exact"
    if st["lattice_fraction"] < MIN_LATTICE_FRACTION:
        return "off_tick_lattice"
    if st["modal_fraction"] >= MAX_MODAL_FRACTION:
        return "fill_like_modal_fraction"
    if st["distinct"] < MIN_DISTINCT:
        return "degenerate_low_cardinality"
    return None


def main() -> None:
    data_root, recipe = Path(sys.argv[1]), Path(sys.argv[2])
    ddir = data_root / "downloads" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_root / "index" / DATASET_ID
    flt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    missions, targets, skipped = load_targets(recipe / "missions.tsv", ddir)
    index, excluded = [], []
    for t in targets:
        frame = bytes(gz.parse_member_range(range_path(ddir, t).read_bytes(), t["chunk_member"]))
        n, chunk, _fill = gz.check_zarray(t["zarray"])
        raw64, _ = gz.decode_f8_chunk(frame, n, chunk)
        raw32, st = analyse(raw64)
        joint = JOINTS[int(t["actuator"])]
        tag = f"{t['mission']}_{t['actuator']}_{joint}"
        why = exclusion_reason(st)
        if why:
            excluded.append({"sample": tag, "reason": why, **st})
            print(f"EXCLUDED {tag} reason={why} {json.dumps(st, sort_keys=True)}", flush=True)
            continue
        path = out_dir / f"{tag}.bin"
        path.write_bytes(raw32)
        index.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(path.relative_to(data_root)),
            "numeric_kind": "float",
            "bit_width": 32,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(raw32),
            "value_count": st["value_count"],
            "mission": t["mission"],
            "actuator": t["actuator"],
            "joint": joint,
            "source_member": f"{t['mission']}/data/anymal_state_actuator.tar:{t['chunk_member']}",
            "min": st["min"],
            "max": st["max"],
            "tick_min": st["tick_min"],
            "tick_max": st["tick_max"],
            "distinct": st["distinct"],
            "modal_fraction": st["modal_fraction"],
            "repeat_prev_fraction": st["repeat_prev_fraction"],
            "lattice_fraction": st["lattice_fraction"],
            "sha256": hashlib.sha256(raw32).hexdigest(),
        })
        print(f"{tag} n={n} ticks={st['tick_min']}..{st['tick_max']} distinct={st['distinct']} "
              f"modal={st['modal_fraction']:.4f} repeat={st['repeat_prev_fraction']:.3f} "
              f"lattice={st['lattice_fraction']:.6f}", flush=True)
    with (idx_dir / "samples.jsonl").open("w") as f:
        for row in index:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    total = sum(x["sample_size_bytes"] for x in index)
    summary = {
        "missions_pinned": len(missions),
        "missions_skipped_by_walk": skipped,
        "members": len(targets),
        "samples": len(index),
        "excluded": excluded,
        "total_size_bytes": total,
        "total_values": sum(x["value_count"] for x in index),
        "missions_realized": len({x["mission"] for x in index}),
    }
    (flt_dir / "build_stats.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(f"build_summary samples={len(index)} excluded={len(excluded)} missions={summary['missions_realized']} "
          f"total_values={summary['total_values']} total_size_bytes={total}")
    if not index:
        raise SystemExit("FATAL: no samples built")


if __name__ == "__main__":
    main()
