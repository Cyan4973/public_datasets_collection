#!/usr/bin/env bash
# Emit one native uint8 361x361 NIC total-concentration chart per sample.
# Local files only; no remapping, masking, cropping or resampling.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nsidc_g02172_nic_weekly_ice_chart_total_concentration_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
LOG_FILE="$LOG_DIR/build.$RUN_TS.log"
exec > >(tee "$LOG_FILE" "$LOG_DIR/build.latest.log") 2>&1

echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

export DATA_ROOT DATASET_ID
PYTHONPATH="$RECIPE_DIR/scripts" python3 - <<'PY'
from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections import Counter
from pathlib import Path

import nic_chart as nc

DATASET_ID = os.environ["DATASET_ID"]
SERIES_ID = "nic_total_ice_concentration_code_u8"
data_root = Path(os.environ["DATA_ROOT"])
download_dir = data_root / "downloads" / DATASET_ID
chart_dir = download_dir / "charts"
inventory = download_dir / "inventory.tsv"
out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
index_dir = data_root / "index" / DATASET_ID
filter_dir = data_root / "filtered" / DATASET_ID

if not inventory.is_file():
    raise SystemExit(f"missing {inventory}; run download.sh first")
rows = [ln.split("\t") for ln in inventory.read_text(encoding="ascii").splitlines()[1:]]
if len(rows) != nc.EXPECTED_FILES:
    raise SystemExit(f"inventory rows={len(rows)} expected {nc.EXPECTED_FILES}")

if out_dir.exists():
    shutil.rmtree(out_dir)
out_dir.mkdir(parents=True)
index_dir.mkdir(parents=True, exist_ok=True)
filter_dir.mkdir(parents=True, exist_ok=True)

LAND_TABLE = bytes(1 if v == 254 else 0 for v in range(256))
agg = Counter()
per_year = Counter()
land_masks: Counter = Counter()
digests: Counter = Counter()
first_by_sha: dict = {}
skipped: list = []
index_rows = []
for name, date, listed_size, _mtime in rows:
    src = chart_dir / name
    if not src.is_file():
        raise SystemExit(f"missing source chart {src}")
    data = src.read_bytes()
    try:
        hist = nc.check_chart(data, name)
    except ValueError as exc:
        raise SystemExit(str(exc))
    if int(listed_size) != len(data) or date != nc.chart_date(name):
        raise SystemExit(f"inventory mismatch for {name}")
    sha = hashlib.sha256(data).hexdigest()
    if sha in first_by_sha:
        # Upstream reissue: byte-identical to an earlier chart (2007-07-16 ==
        # 2007-07-02 in G02172 v1). Keep the first occurrence only.
        skipped.append({"file": name, "identical_to": first_by_sha[sha]})
        continue
    first_by_sha[sha] = name
    out = out_dir / name.replace("_tot.v0.bin", "_tot_361x361.bin")
    out.write_bytes(data)  # native bytes, unchanged
    digests[sha] += 1
    land = data.translate(LAND_TABLE)
    land_masks[hashlib.sha256(land).hexdigest()[:16]] += 1
    agg.update(hist)
    per_year[date[:4]] += 1
    index_rows.append({
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "role": "primary",
        "sample_path": out.relative_to(data_root).as_posix(),
        "numeric_kind": "uint",
        "bit_width": 8,
        "endianness": "little",
        "element_size_bytes": 1,
        "sample_size_bytes": len(data),
        "value_count": len(data),
        "sample_format": "raw homogeneous uint8 code grid",
        "sample_rank": 2,
        "sample_shape": [nc.ROWS, nc.COLS],
        "sample_axes": ["row", "col"],
        "natural_record_kind": "nic_weekly_arctic_ice_chart_total_concentration_grid",
        "source_format": "nsidc_na25_ease_grid_flat_binary_uint8",
        "source_field": "total ice concentration code (*_tot.v0.bin)",
        "source_file": src.relative_to(data_root).as_posix(),
        "chart_date": date,
        "sha256": sha,
        "min": min(data),
        "max": max(data),
        "code_histogram": {str(k): hist[k] for k in sorted(hist)},
    })

with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
    for r in index_rows:
        fh.write(json.dumps(r, sort_keys=True) + "\n")

total = sum(r["value_count"] for r in index_rows)
dup_charts = sum(c - 1 for c in digests.values() if c > 1)
stats = {
    "dataset_id": DATASET_ID,
    "series_id": SERIES_ID,
    "samples": len(index_rows),
    "primary_values": total,
    "primary_sample_bytes": total,
    "first_chart": index_rows[0]["chart_date"],
    "last_chart": index_rows[-1]["chart_date"],
    "charts_per_year": dict(sorted(per_year.items())),
    "code_histogram": {str(k): agg[k] for k in sorted(agg)},
    "code_fraction": {str(k): round(agg[k] / total, 6) for k in sorted(agg)},
    "distinct_land_masks": len(land_masks),
    "land_mask_usage": dict(land_masks.most_common()),
    "byte_identical_duplicate_charts": dup_charts,
    "downloaded_charts": len(rows),
    "skipped_byte_identical_reissues": skipped,
}
(filter_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
print(f"built samples={len(index_rows)} bytes={total} codes={sorted(agg)}")
print(f"code_fraction={stats['code_fraction']}")
print(f"distinct_land_masks={len(land_masks)} duplicate_charts={dup_charts} skipped_reissues={skipped}")
PY

echo "[$(date -Is)] build done dataset=$DATASET_ID"
