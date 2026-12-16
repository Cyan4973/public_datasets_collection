#!/usr/bin/env bash
# Build one little-endian uint32 BlobBytes sample per (AnonRegion, UTC day)
# from the locally downloaded Azure Functions Blob Access Trace 2020 only.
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
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

SRC="$DOWNLOAD_DIR/azurefunctions_dataset2020_azurefunctions-accesses-2020.csv.bz2"
[[ -f "$SRC" ]] || { echo "FATAL: missing $SRC (run download.sh first)" >&2; exit 1; }
[[ "$(stat -c %s "$SRC")" == 900450549 ]] || { echo "FATAL: size mismatch for $SRC" >&2; exit 1; }
printf '%s  %s\n' 5f8fc581d14d55f114b3f7bdc159bc7a22294e8053ad9d871f188cf4f146454b "$SRC" \
  | sha256sum --check --status || { echo "FATAL: sha256 mismatch for $SRC" >&2; exit 1; }
echo "inputs ok"

# Day 18589 = 2020-11-23 UTC; the trace covers 14 UTC days (to 2020-12-06).
python3 -I "$RECIPE_DIR/scripts/build_region_days.py" \
  --dataset-id "$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --source "$SRC" \
  --first-day 18589 \
  --days 14 \
  --min-accesses 1000 \
  --max-dropped-fraction 0.0001 \
  --max-over-u32 10 \
  --max-mode-share-percent 99 \
  --min-distinct-values 16

echo "[$(date -Is)] build done dataset=$DATASET_ID"
