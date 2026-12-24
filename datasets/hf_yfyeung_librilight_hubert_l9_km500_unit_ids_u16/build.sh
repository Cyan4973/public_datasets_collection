#!/usr/bin/env bash
# Decode the 23 local truncated cut-manifest ranges and emit one little-endian
# uint16 sample of HuBERT-L9-km500 unit IDs per complete MonoCut (one chapter).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_yfyeung_librilight_hubert_l9_km500_unit_ids_u16"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

[ -d "$DL/ranges" ] || { echo "FATAL: $DL/ranges missing; run download.sh first" >&2; exit 1; }
printf '%s  %s\n' "391b6d503cafe1057f807bf69c861902cf16657f22b6d6e770904965d9fa2d15" "$DL/README.md" \
  | sha256sum --check --status || { echo "FATAL: dataset card missing or changed" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/hubert_units.py" selftest
python3 -I "$RECIPE_DIR/scripts/hubert_units.py" build \
  --dl "$DL" \
  --data-root "$DATA_ROOT" \
  --ranges "$RECIPE_DIR/scripts/ranges.tsv" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
