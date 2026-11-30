#!/usr/bin/env bash
# Build EMX_HPRG / EMZ_HPRG float32 samples (one per survey block and traverse
# Line) from the locally downloaded, validated ZIP entries. Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ga_ausaem20_tempest_em_hprg_windows_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

for short in eg_em_dat ey_em_dat eg_em_dfn ey_em_dfn eg_em_des ey_em_des; do
  [ -s "$DOWNLOAD_DIR/$short.zipentry" ] && [ -s "$DOWNLOAD_DIR/$short.ok" ] \
    || { echo "FATAL: $short not downloaded/validated; run download.sh" >&2; exit 1; }
done
for txt in eg_em_dfn eg_em_des ey_em_dfn ey_em_des; do
  [ -s "$DOWNLOAD_DIR/$txt.txt" ] || { echo "FATAL: missing $txt.txt" >&2; exit 1; }
done

rm -rf "$DATA_ROOT/samples/$DATASET_ID" "$DATA_ROOT/index/$DATASET_ID"
python3 "$RECIPE_DIR/scripts/build_aem.py" --data-root "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
