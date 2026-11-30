#!/usr/bin/env python3
"""Build f64 samples from the pinned CORSS_8001 X-band TAU_01KM tables (local files only).

usage: build.py <recipe_dir> <data_root>

For each of the 50 tables in sources.tsv: split every 180-byte CRLF record on
',' (13 fields), take column 7 (NORMAL OPTICAL DEPTH) and column 8 (PHASE
SHIFT, degrees), parse each with float() and write them, in file (radius)
order, as raw little-endian IEEE-754 binary64 arrays, one sample per table and
series.
"""

import hashlib
import json
import math
import shutil
import struct
import sys
from array import array
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import corss  # noqa: E402

DATASET_ID = "pds_rings_corss_xband_ring_occultation_profile_f64"
SERIES = {
    "normal_optical_depth_f64": 6,
    "phase_shift_deg_f64": 7,
}
EXPECTED_EVENTS = 50
MAX_DOMINANT_FRACTION = 0.5


def f32_roundtrip_loses(text: str, value: float, fmt: str) -> bool:
    as_f32 = struct.unpack("<f", struct.pack("<f", value))[0]
    return (fmt % as_f32) != (fmt % value)


def main() -> int:
    recipe_dir, data_root = Path(sys.argv[1]), Path(sys.argv[2])
    if sys.byteorder != "little":
        raise SystemExit("FATAL build assumes a little-endian host for array('d').tobytes()")
    sources = corss.read_sources(recipe_dir / "sources.tsv")
    if len(sources) != EXPECTED_EVENTS:
        raise SystemExit(f"FATAL sources.tsv has {len(sources)} rows, expected {EXPECTED_EVENTS}")
    dl = data_root / "downloads" / DATASET_ID
    samples_root = data_root / "samples" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    if samples_root.exists():
        shutil.rmtree(samples_root)
    for sid in SERIES:
        (samples_root / sid).mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)

    index_rows = []
    stats = {"dataset_id": DATASET_ID, "events": [], "totals": {}}
    tot_rows = tot_neg_tau = tot_above_thr = tot_f32_tau = tot_f32_phase = 0
    for src in sources:
        product = src["product_id"]
        tab = dl / "tab" / Path(src["tab_url"]).name
        lbl = dl / "labels" / Path(src["lbl_url"]).name
        lab = corss.parse_label(lbl)
        corss.check_label(lab)
        n = lab["rows"]
        if n != int(src["rows"]) or tab.stat().st_size != n * corss.RECORD_BYTES or tab.stat().st_size != int(src["tab_size"]):
            raise SystemExit(f"FATAL {tab.name}: size/rows disagree with label or sources.tsv")
        raw = tab.read_bytes()
        cols = {sid: array("d") for sid in SERIES}
        neg_tau = above_thr = f32_tau = f32_phase = 0
        rmin = lab["radius_min"]
        for i in range(n):
            rec = raw[i * 180 : (i + 1) * 180]
            if rec[178:180] != b"\r\n":
                raise SystemExit(f"FATAL {tab.name} row {i}: missing CRLF")
            fields = rec[:178].decode("ascii").split(",")
            if len(fields) != 13:
                raise SystemExit(f"FATAL {tab.name} row {i}: {len(fields)} fields")
            radius = float(fields[0])
            if abs(radius - (rmin + 0.25 * i)) > 1e-4:
                raise SystemExit(f"FATAL {tab.name} row {i}: radius {radius} off the 0.25 km grid")
            tau = float(fields[6])
            phase = float(fields[7])
            thr = float(fields[8])
            if not (math.isfinite(tau) and math.isfinite(phase) and math.isfinite(thr)):
                raise SystemExit(f"FATAL {tab.name} row {i}: non-finite value")
            if not -180.0 <= phase <= 180.0:
                raise SystemExit(f"FATAL {tab.name} row {i}: phase {phase} outside [-180, 180]")
            cols["normal_optical_depth_f64"].append(tau)
            cols["phase_shift_deg_f64"].append(phase)
            neg_tau += tau < 0.0
            above_thr += tau > thr
            f32_tau += f32_roundtrip_loses(fields[6], tau, "%.6e")
            f32_phase += f32_roundtrip_loses(fields[7], phase, "%.6f")
        ev = {
            "product_id": product,
            "rev": int(src["rev"]),
            "direction": src["direction"],
            "dsn": int(src["dsn"]),
            "rows": n,
            "radius_min_km": rmin,
            "radius_max_km": lab["radius_max"],
            "tau_negative_fraction": round(neg_tau / n, 6),
            "tau_above_threshold_fraction": round(above_thr / n, 6),
            "tau_f32_lossy_fraction": round(f32_tau / n, 6),
            "phase_f32_lossy_fraction": round(f32_phase / n, 6),
        }
        tot_rows += n
        tot_neg_tau += neg_tau
        tot_above_thr += above_thr
        tot_f32_tau += f32_tau
        tot_f32_phase += f32_phase
        for sid, arr in cols.items():
            data = arr.tobytes()
            out = samples_root / sid / f"{product}.f64"
            out.write_bytes(data)
            top_value, top_count = Counter(arr).most_common(1)[0]
            dominant = top_count / n
            if dominant > MAX_DOMINANT_FRACTION or min(arr) == max(arr):
                raise SystemExit(f"FATAL {sid}/{product}: degenerate (dominant value {top_value} fraction {dominant:.3f})")
            ev[f"{sid}_dominant_fraction"] = round(dominant, 6)
            index_rows.append(
                {
                    "dataset_id": DATASET_ID,
                    "series_id": sid,
                    "sample_path": str(out.relative_to(data_root)),
                    "numeric_kind": "float",
                    "bit_width": 64,
                    "float_format": "ieee754",
                    "endianness": "little",
                    "element_size_bytes": 8,
                    "sample_size_bytes": len(data),
                    "value_count": n,
                    "product_id": product,
                    "source_table": Path(src["tab_url"]).name,
                    "rev": int(src["rev"]),
                    "direction": src["direction"],
                    "dsn_station": int(src["dsn"]),
                    "ring_event_start": src["ring_event_start"],
                    "radius_start_km": rmin,
                    "radius_step_km": 0.25,
                    "min": min(arr),
                    "max": max(arr),
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
            )
        stats["events"].append(ev)
        print(f"built {product} rows={n} neg_tau={neg_tau} above_thr={above_thr} f32_lossy_tau={f32_tau} f32_lossy_phase={f32_phase}", flush=True)

    index_rows.sort(key=lambda r: (r["series_id"], r["sample_path"]))
    with (index_dir / "samples.jsonl").open("w", encoding="ascii") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=False) + "\n")
    per_series = {}
    for sid in SERIES:
        rows = [r for r in index_rows if r["series_id"] == sid]
        per_series[sid] = {
            "sample_count": len(rows),
            "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
            "value_count": sum(r["value_count"] for r in rows),
            "min": min(r["min"] for r in rows),
            "max": max(r["max"] for r in rows),
        }
    stats["totals"] = {
        "rows": tot_rows,
        "tau_negative_fraction": round(tot_neg_tau / tot_rows, 6),
        "tau_above_threshold_fraction": round(tot_above_thr / tot_rows, 6),
        "tau_f32_lossy_fraction": round(tot_f32_tau / tot_rows, 6),
        "phase_f32_lossy_fraction": round(tot_f32_phase / tot_rows, 6),
        "series": per_series,
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n", encoding="ascii")
    print(json.dumps(stats["totals"], indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
