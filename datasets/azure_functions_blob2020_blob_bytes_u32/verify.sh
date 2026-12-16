#!/usr/bin/env bash
# Independently re-derive every region-day sample from the local trace and
# check bytes, index, stats, manifest totals and the missing-value policy.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="azure_functions_blob2020_blob_bytes_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

SRC="$DOWNLOAD_DIR/azurefunctions_dataset2020_azurefunctions-accesses-2020.csv.bz2"
printf '%s  %s\n' 5f8fc581d14d55f114b3f7bdc159bc7a22294e8053ad9d871f188cf4f146454b "$SRC" \
  | sha256sum --check --quiet || { echo "VERIFY FAILED: source checksum mismatch" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/verify_region_days.py" \
  --dataset-id "$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --source "$SRC" \
  --manifest "$RECIPE_DIR/manifest.toml" \
  --first-day 18589 \
  --days 14 \
  --min-accesses 1000 \
  --max-dropped-fraction 0.0001 \
  --max-over-u32 10 \
  --max-mode-share-percent 99 \
  --min-distinct-values 16

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
