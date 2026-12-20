#!/usr/bin/env bash
# Decode the 115 local layer records (zip local record -> raw inflate, CRC32
# checked -> MAT v5 or MAT v7.3/HDF5 -> Layer.RadiantTemp uint16) and emit
# 12 evenly spaced active frames (>= 1% nonzero pixels) per layer as raw
# little-endian uint16, values unchanged, frame layout unchanged (column-major:
# camera row index fastest).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="nist_ambench2018_in625_lpbf_thermography_radiant_temp_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/selftest.py"

python3 -I - "$RECIPE_DIR" "$DATA_ROOT" <<'PY'
from __future__ import annotations

import collections
import hashlib
import json
import shutil
import sys
from pathlib import Path

recipe = Path(sys.argv[1])
sys.dont_write_bytecode = True
sys.path.insert(0, str(recipe / "scripts"))
import ambench18_lib as L

data_root = Path(sys.argv[2])
rec_dir = data_root / "downloads" / L.DATASET_ID / "records"
filter_dir = data_root / "filtered" / L.DATASET_ID
index_dir = data_root / "index" / L.DATASET_ID
samples_root = data_root / "samples" / L.DATASET_ID
out_dir = samples_root / L.SERIES_ID

rows = L.load_members(recipe)
for row in rows:
    p = rec_dir / f"b{row['build']}_l{row['layer']:03d}.zrec"
    if not p.is_file() or p.stat().st_size != row["range_end"] - row["range_start"] + 1:
        raise SystemExit(f"missing or incomplete {p}; run download.sh first")

shutil.rmtree(samples_root, ignore_errors=True)
out_dir.mkdir(parents=True)
filter_dir.mkdir(parents=True, exist_ok=True)
index_dir.mkdir(parents=True, exist_ok=True)

index, layers = [], []
total = 0
global_hist = collections.Counter()
for row in rows:
    raw = (rec_dir / f"b{row['build']}_l{row['layer']:03d}.zrec").read_bytes()
    mat = L.inflate_zip_record(raw, row)
    lay = L.layer_frames(mat)
    n, rows_, cols = lay["frames"], lay["rows"], lay["cols"]
    fv = rows_ * cols
    need = L.active_min_nonzero(fv)
    nz = [L.frame_nonzero(lay, k) for k in range(n)]
    active = [k for k in range(n) if nz[k] >= need]
    picks = L.select_frames(active)
    for k in picks:
        fr = L.frame_view(lay, k)
        b = bytes(fr)
        vals = fr.cast("H").tolist()
        hist = collections.Counter(vals)
        if len(hist) < 2:
            raise SystemExit(f"{row['member']} frame {k + 1}: constant frame selected")
        global_hist.update(hist)
        nzv = [v for v in hist if v]
        name = L.sample_name(row, k, rows_)
        (out_dir / name).write_bytes(b)
        total += len(b)
        if total > L.MAX_PRIMARY_BYTES:
            raise SystemExit(f"primary output exceeds cap: {total}")
        index.append({
            "dataset_id": L.DATASET_ID, "series_id": L.SERIES_ID, "role": "primary",
            "sample_path": (out_dir / name).relative_to(data_root).as_posix(),
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(b), "value_count": fv,
            "sample_geometry": "2d_raster", "sample_rank": 2,
            "sample_shape": [cols, rows_], "sample_axes": ["camera_column", "camera_row"],
            "memory_order": "matlab_column_major_row_index_fastest",
            "natural_record_kind": L.NATURAL_RECORD_KIND,
            "build": row["build"], "layer": row["layer"], "region": row["region"],
            "mat_format": lay["mat_format"], "frame_index": k + 1, "frames_in_layer": n,
            "raw_frame_number": lay["raw_frame_numbers"][k],
            "source_zip": row["zip"], "source_member": row["member"],
            "nonzero_count": nz[k], "zero_fraction": round(1 - nz[k] / fv, 6),
            "min": min(hist), "min_nonzero": min(nzv), "max": max(hist), "distinct_values": len(hist),
            "sha256": hashlib.sha256(b).hexdigest(),
        })
    layers.append({
        "build": row["build"], "layer": row["layer"], "region": row["region"], "member": row["member"],
        "mat_format": lay["mat_format"], "rows": rows_, "cols": cols, "frames": n,
        "active_frames": len(active), "emitted": len(picks), "picked_frame_indices": [k + 1 for k in picks],
    })
    print(f"b{row['build']} L{row['layer']:03d} {row['region']:<9} {lay['mat_format']:<13} {rows_}x{cols}x{n} "
          f"active={len(active)} emitted={len(picks)}", flush=True)
    del lay, mat, raw

emitting_layers = sum(1 for x in layers if x["emitted"])
if emitting_layers < L.MIN_LAYERS:
    raise SystemExit(f"only {emitting_layers} layers emitted frames (< {L.MIN_LAYERS})")
with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
    for r in index:
        fh.write(json.dumps(r, sort_keys=True) + "\n")
nonzero_total = sum(c for v, c in global_hist.items() if v)
all_total = sum(global_hist.values())
stats = {
    "dataset_id": L.DATASET_ID, "frames": len(index), "primary_bytes": total,
    "layers": len(layers), "emitting_layers": emitting_layers,
    "frames_per_layer": L.FRAMES_PER_LAYER, "active_fraction_percent": L.ACTIVE_FRACTION_PERCENT,
    "zero_fraction": round(1 - nonzero_total / all_total, 6),
    "min_nonzero": min(v for v in global_hist if v), "max": max(global_hist),
    "distinct_values": len(global_hist),
    "geometry_counts": dict(collections.Counter(f"{x['rows']}x{x['cols']}" for x in layers)),
    "format_counts": dict(collections.Counter(x["mat_format"] for x in layers)),
    "region_frame_counts": dict(collections.Counter(f"b{r['build']}_{r['region']}" for r in index)),
    "per_layer": layers,
}
(filter_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
print(f"built frames={len(index)} primary_bytes={total} layers={emitting_layers}/{len(layers)} "
      f"zero_fraction={stats['zero_fraction']} nonzero_range={stats['min_nonzero']}..{stats['max']} "
      f"distinct={stats['distinct_values']} geometry={stats['geometry_counts']} formats={stats['format_counts']}")
PY

echo "[$(date -Is)] build done dataset=$DATASET_ID"
