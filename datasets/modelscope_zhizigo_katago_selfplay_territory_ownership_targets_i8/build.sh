#!/usr/bin/env bash
# Decode the downloaded KataGo tdata .npz files into int8 samples:
# one sample per npz per series (C4 final area/territory, C2 board +8 turns).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="modelscope_zhizigo_katago_selfplay_territory_ownership_targets_i8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SAMPLES_DIR="$DATA_ROOT/samples/$DATASET_ID"
INDEX="$DATA_ROOT/index/$DATASET_ID/samples.jsonl"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

[ -s "$DOWNLOAD_DIR/LICENSE" ] || { echo "FATAL: missing downloads (run download.sh)" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/katago_vt.py" selftest
rm -rf "$SAMPLES_DIR"
python3 -I "$RECIPE_DIR/scripts/katago_vt.py" build \
  --members "$RECIPE_DIR/scripts/members.tsv" \
  --download-dir "$DOWNLOAD_DIR" \
  --data-root "$DATA_ROOT" \
  --index "$INDEX"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
