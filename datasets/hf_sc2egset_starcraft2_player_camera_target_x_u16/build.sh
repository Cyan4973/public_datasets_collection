#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_sc2egset_starcraft2_player_camera_target_x_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
test -s "$DOWNLOAD_DIR/SHA256SUMS" || { echo "FATAL: run download.sh first" >&2; exit 1; }
(cd "$DOWNLOAD_DIR" && sha256sum --check --quiet SHA256SUMS) || {
  echo "FATAL: downloaded payloads changed since validation" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/sc2cam.py" build \
  --packs "$RECIPE_DIR/packs.tsv" \
  --pack-dir "$DOWNLOAD_DIR/packs" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --tmp-dir "$DATA_ROOT/extracted/$DATASET_ID/build_tmp" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
