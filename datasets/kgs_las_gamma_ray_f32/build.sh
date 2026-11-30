#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="kgs_las_gamma_ray_f32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

# Complete flat yearly archives, in year order (must match download.sh).
YEARS="${KGS_LAS_YEARS:-2021 2022 2023 2024 2025}"
archive_args=()
for year in $YEARS; do
  archive="$DATA_ROOT/downloads/$DATASET_ID/$year.zip"
  if [ ! -s "$archive" ]; then
    echo "FATAL: missing $archive; run download.sh first" >&2
    exit 1
  fi
  archive_args+=(--archive "$year=$archive")
done

python3 -I "$RECIPE_DIR/scripts/kgs_las_gr.py" \
  "${archive_args[@]}" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
