#!/usr/bin/env bash
# Decode the 72 pinned FM3.1 (MMaxOff7.6, DsrTap, EllB|HB08|Shaw09Mod) branch rates.bin members into
# little-endian float64 samples. Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="opensha_ucerf3_fm31_branch_rupture_rates_f64"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

archive="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID/full_ucerf3_compound_sol.zip"
if [ ! -f "$archive" ]; then
  echo "FATAL: missing $archive; run download.sh first" >&2
  exit 1
fi

python3 -I "$RECIPE_DIR/scripts/ucerf3_rates.py" build \
  --archive "$archive" \
  --pins "$RECIPE_DIR/scripts/selected_members.tsv" \
  --data-root "$REPO_ROOT/$DATA_DIR" \
  --samples-dir "$REPO_ROOT/$DATA_DIR/samples/$DATASET_ID" \
  --index "$REPO_ROOT/$DATA_DIR/index/$DATASET_ID/samples.jsonl" \
  --stats "$REPO_ROOT/$DATA_DIR/filtered/$DATASET_ID/ingest_stats.json"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
