#!/usr/bin/env bash
# Build little-endian float64 samples (one per qualifying EXFOR subentry) from
# the local EXFOR-2026 zip. Uses only local files.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ABS="$DATA_DIR" ;; *) DATA_ABS="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="iaea_exfor2026_measured_reaction_cross_section_barn_f64"
LOG_DIR="$DATA_ABS/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

ZIP="$DATA_ABS/downloads/$DATASET_ID/exfor-2026.zip"
[ -s "$ZIP" ] || { echo "FATAL: missing $ZIP; run download.sh first" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/exfor_sig.py" selftest
python3 -I "$RECIPE_DIR/scripts/exfor_sig.py" build \
  --archive "$ZIP" \
  --samples-dir "$DATA_ABS/samples/$DATASET_ID" \
  --index "$DATA_ABS/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ABS/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ABS"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
