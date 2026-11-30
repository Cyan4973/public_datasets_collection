#!/usr/bin/env bash
# Decode the two local raw X-ray image zips (central directory -> inflate ->
# Photron TIFF strips) and emit every 3rd full-field beam-on frame (p1 >= 4096) of each run as raw
# little-endian uint16 (values exactly as stored, 12-bit MSB-aligned).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="nist_ambench2022_ti64_photron_keyhole_xray_frames_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I - "$RECIPE_DIR/scripts" "$DATA_ROOT" <<'PY'
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
import ambench_lib as L

data_root = Path(sys.argv[2])
download_dir = data_root / "downloads" / L.DATASET_ID
filter_dir = data_root / "filtered" / L.DATASET_ID
index_dir = data_root / "index" / L.DATASET_ID
samples_root = data_root / "samples" / L.DATASET_ID
out_dir = samples_root / L.SERIES_ID

for run in L.RUNS:
    p = download_dir / run["local"]
    if not p.is_file() or p.stat().st_size != run["size"]:
        raise SystemExit(f"missing or incomplete {p}; run download.sh first")

shutil.rmtree(samples_root, ignore_errors=True)
out_dir.mkdir(parents=True)
filter_dir.mkdir(parents=True, exist_ok=True)
index_dir.mkdir(parents=True, exist_ok=True)

index = []
run_stats = {}
total = 0
global_or = 0
for run in L.RUNS:
    p = download_dir / run["local"]
    W, H = run["width"], run["height"]
    per_frame = []
    emitted = 0
    with p.open("rb") as fh:
        entries = L.read_central_directory(fh, p.stat().st_size)
        frames = L.check_zip_layout(run, entries)
        cih = None
        if run["has_cih"]:
            ce = [e for e in entries if e["name"].endswith(".cih")][0]
            cih = L.parse_cih(L.read_member(fh, ce).decode("latin1"))
            if (cih["Record Rate(fps)"] != str(L.FRAME_RATE_FPS) or cih["EffectiveBit Depth"] != "12"
                    or cih["EffectiveBit Side"] != "Higher" or cih["Color Bit"] != "16"
                    or cih["Image Width"] != str(W) or cih["Image Height"] != str(H)
                    or cih["Total Frame"] != str(run["frames"])):
                raise SystemExit(f"{run['run']}: .cih camera settings differ from expectation: {cih}")
        for fn, e in frames:
            pix = L.frame_pixels(L.read_member(fh, e), W, H)
            st = L.frame_stats(pix)
            if st["lsb_nonzero_values"]:
                raise SystemExit(f"{e['name']}: {st['lsb_nonzero_values']} distinct values with low 4 bits set (expected 12-bit MSB-aligned)")
            reason = L.classify(st)
            sel = L.selected(fn)
            per_frame.append({"frame": fn, "median": st["median"], "p1": st["p1"], "distinct": st["distinct_values"],
                              "excluded": reason, "on_stride": sel})
            if reason is not None or not sel:
                continue
            name = L.sample_name(run, fn)
            out = out_dir / name
            out.write_bytes(pix)
            total += len(pix)
            if total > L.MAX_PRIMARY_BYTES:
                raise SystemExit(f"primary output exceeds cap: {total}")
            global_or |= st["bitwise_or"]
            emitted += 1
            st.pop("lsb_nonzero_values")
            index.append({
                "dataset_id": L.DATASET_ID, "series_id": L.SERIES_ID, "role": "primary",
                "sample_path": out.relative_to(data_root).as_posix(),
                "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
                "element_size_bytes": 2, "sample_size_bytes": len(pix), "value_count": W * H,
                "sample_geometry": "2d_raster", "sample_rank": 2,
                "sample_shape": [H, W], "sample_axes": ["y", "x"],
                "roi_geometry": f"{W}x{H}",
                "natural_record_kind": L.NATURAL_RECORD_KIND,
                "run": run["run"], "source_archive": run["filepath"], "source_member": e["name"],
                "frame_number": fn, "frame_time_us": (fn - 1) * L.FRAME_PERIOD_US,
                "stride": L.STRIDE, "effective_bits": 12, "msb_aligned": True,
                "sha256": hashlib.sha256(pix).hexdigest(),
                **st,
            })
    on = [r["frame"] for r in per_frame if r["excluded"] is None]
    off = [r for r in per_frame if r["excluded"] is not None]
    if not on or on != list(range(1, len(on) + 1)):
        raise SystemExit(f"{run['run']}: beam-on frames are not a contiguous prefix starting at frame 1")
    if len(on) < L.MIN_BEAM_ON_FRAMES_PER_RUN:
        raise SystemExit(f"{run['run']}: only {len(on)} beam-on frames (< {L.MIN_BEAM_ON_FRAMES_PER_RUN})")
    if any(r["excluded"] != "beam_off_or_shutter_fade" for r in off):
        raise SystemExit(f"{run['run']}: unexpected exclusion reasons {sorted({r['excluded'] for r in off})}")
    run_stats[run["run"]] = {
        "archive": run["filepath"], "geometry": f"{W}x{H}", "frames_in_zip": len(frames),
        "beam_on_frames": len(on), "last_beam_on_frame": on[-1],
        "beam_off_frames": [r["frame"] for r in off],
        "emitted": emitted, "cih": cih,
        "beam_on_median_range": [min(r["median"] for r in per_frame if r["excluded"] is None),
                                 max(r["median"] for r in per_frame if r["excluded"] is None)],
        "beam_on_p1_range": [min(r["p1"] for r in per_frame if r["excluded"] is None),
                             max(r["p1"] for r in per_frame if r["excluded"] is None)],
        "excluded_p1_max": max(r["p1"] for r in off) if off else None,
        "per_frame": per_frame,
    }
    print(f"{run['run']}: frames={len(frames)} beam_on=1..{on[-1]} beam_off={len(off)} emitted={emitted} geometry={W}x{H}")

with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
    for r in index:
        fh.write(json.dumps(r, sort_keys=True) + "\n")
stats = {
    "dataset_id": L.DATASET_ID, "frames": len(index), "primary_bytes": total,
    "stride": L.STRIDE, "beam_on_p1_min": L.BEAM_ON_P1_MIN,
    "global_min": min(r["min"] for r in index), "global_max": max(r["max"] for r in index),
    "global_bitwise_or": global_or,
    "max_mode_fraction": max(r["mode_fraction"] for r in index),
    "frames_with_saturated_pixels": sum(1 for r in index if r["saturated_count"]),
    "max_saturated_fraction": max(r["saturated_count"] / r["value_count"] for r in index),
    "runs": run_stats,
}
(filter_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
print(f"built frames={len(index)} primary_bytes={total} range={stats['global_min']}..{stats['global_max']} "
      f"or=0x{global_or:04X} saturated_frames={stats['frames_with_saturated_pixels']} "
      f"max_sat_frac={stats['max_saturated_fraction']:.6f}")
PY

echo "[$(date -Is)] build done dataset=$DATASET_ID"
