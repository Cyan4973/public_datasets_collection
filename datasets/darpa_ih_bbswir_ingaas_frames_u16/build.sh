#!/usr/bin/env bash
# Build one raw little-endian uint16 1024x1280 sample per pinned BBSWIR collect
# from the locally downloaded single-frame byte ranges and ENVI headers.
# Values are copied exactly as stored (ENVI data type 12 = uint16, byte order
# 0 = little-endian, BSQ band = one frame). Frames outside the native dense
# 12-bit regime (saturated, dark/zero, flat, or on a sparse digital-gain code
# lattice) are skipped and listed in filtered/<id>/ingest_stats.json.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="darpa_ih_bbswir_ingaas_frames_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I - "$RECIPE_DIR/scripts" "$DATA_ROOT" <<'PY'
from __future__ import annotations

import collections
import hashlib
import json
import shutil
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
import ih_lib as L

scripts = Path(sys.argv[1])
data_root = Path(sys.argv[2])
dl = data_root / "downloads" / L.DATASET_ID
filter_dir = data_root / "filtered" / L.DATASET_ID
index_dir = data_root / "index" / L.DATASET_ID
samples_root = data_root / "samples" / L.DATASET_ID
out_dir = samples_root / L.SERIES_ID
MAX_PRIMARY_BYTES = 1_000_000_000

rows = L.load_selection(scripts)
for r in rows:
    for p in (dl / "hdr" / L.hdr_filename(r), dl / "frames" / L.frame_filename(r)):
        if not p.is_file():
            raise SystemExit(f"missing {p}; run download.sh first")

shutil.rmtree(samples_root, ignore_errors=True)
out_dir.mkdir(parents=True)
filter_dir.mkdir(parents=True, exist_ok=True)
index_dir.mkdir(parents=True, exist_ok=True)

index, skipped = [], []
total = 0
for r in rows:
    hdr_text = (dl / "hdr" / L.hdr_filename(r)).read_text(encoding="ascii")
    hdr_kv = L.check_header(hdr_text, r)
    raw = (dl / "frames" / L.frame_filename(r)).read_bytes()
    a = L.frame_values(raw)
    st = L.frame_stats(a)
    meta = {
        "campaign": "IHTest_202104", "sensor": "BBSWIR",
        "path": r["path"], "step": r["step"], "collect": r["collect"],
        "source_key": r["raw_key"], "source_object_size": r["raw_size"],
        "source_etag": r["raw_etag"], "source_bands": r["bands"],
        "frame_index": r["frame_index"],
        "byte_offset": r["frame_index"] * L.FRAME_BYTES,
        "hdr_description": hdr_kv.get("description", ""),
    }
    reason = L.degenerate_reason(st)
    if reason:
        skipped.append({**meta, "reason": reason, **st})
        print(f"skip {r['stem']} f{r['frame_index']} reason={reason} sat={st['saturated_count']} occ={st['dense_occupancy']}")
        continue
    name = L.sample_name(r)
    out = out_dir / name
    if out.exists():
        raise SystemExit(f"duplicate sample name {name}")
    out.write_bytes(raw)  # ENVI byte order 0: already little-endian uint16, row-major (y, x)
    total += len(raw)
    if total > MAX_PRIMARY_BYTES:
        raise SystemExit(f"primary output exceeds cap: {total}")
    index.append({
        "dataset_id": L.DATASET_ID, "series_id": L.SERIES_ID, "role": "primary",
        "sample_path": out.relative_to(data_root).as_posix(),
        "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
        "element_size_bytes": 2, "sample_size_bytes": len(raw), "value_count": L.NPIX,
        "sample_geometry": "2d_raster", "sample_rank": 2,
        "sample_shape": [L.HEIGHT, L.WIDTH], "sample_axes": ["y", "x"],
        "natural_record_kind": L.NATURAL_RECORD_KIND,
        **meta,
        "sha256": hashlib.sha256(raw).hexdigest(),
        **st,
    })

if len(index) < L.MIN_FRAMES_TOTAL:
    raise SystemExit(f"only {len(index)} frames emitted (< {L.MIN_FRAMES_TOTAL})")
if len({r["sha256"] for r in index}) != len(index):
    raise SystemExit("duplicate frame payloads")
with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
    for r in index:
        fh.write(json.dumps(r, sort_keys=True) + "\n")
per_path = collections.Counter(r["path"] for r in index)
stats = {
    "dataset_id": L.DATASET_ID,
    "selected": len(rows),
    "frames": len(index),
    "primary_bytes": total,
    "paths": len(per_path),
    "frames_per_path": {str(k): v for k, v in sorted(per_path.items())},
    "skipped": skipped,
    "skip_reasons": dict(collections.Counter(s["reason"] for s in skipped)),
    "global_min": min(r["min"] for r in index),
    "global_max": max(r["max"] for r in index),
    "median_of_medians": sorted(r["median"] for r in index)[len(index) // 2],
    "p1_range": [min(r["p1"] for r in index), max(r["p1"] for r in index)],
    "p99_range": [min(r["p99"] for r in index), max(r["p99"] for r in index)],
    "distinct_values_range": [min(r["distinct_values"] for r in index), max(r["distinct_values"] for r in index)],
    "min_dense_occupancy": min(r["dense_occupancy"] for r in index),
    "max_mode_fraction": max(r["mode_fraction"] for r in index),
    "max_saturated_fraction": max(r["saturated_count"] for r in index) / L.NPIX,
    "frames_with_saturated_pixels": sum(1 for r in index if r["saturated_count"]),
}
(filter_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
print(f"built frames={len(index)} skipped={len(skipped)} paths={len(per_path)} primary_bytes={total} "
      f"range={stats['global_min']}..{stats['global_max']} p1={stats['p1_range']} p99={stats['p99_range']} "
      f"skip_reasons={stats['skip_reasons']}")
PY

echo "[$(date -Is)] build done dataset=$DATASET_ID"
