#!/usr/bin/env bash
# Independent re-derivation (Info-ZIP unzip -p streams + separate parser) of
# every sample, plus invariant checks; see scripts/mf6_verify.py.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="sciencebase_usgs_desmoines_mf6_groundwater_head_flow_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

# Same sentinel policy as build.sh: inactive == HNOFLO (1e30) exactly and is
# excluded; HDRY (-1e30) is the only sentinel kept in head samples.
python3 -I "$RECIPE_DIR/scripts/mf6_verify.py" \
  --recipe-dir "$RECIPE_DIR" \
  --data-root "$DATA_ROOT" \
  --model-zip "$DATA_ROOT/downloads/$DATASET_ID/model.zip" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --expected-active 207847

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
