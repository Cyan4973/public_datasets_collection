#!/usr/bin/env bash
# Independently re-derive every vdat sample from the extracted MAT members and
# check bytes, counts, value domain, non-degeneracy, index and manifest totals.
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="caltechdata_agajanian_lapusta_rsf_fault_slip_rate_f64"
SERIES_ID="rsf_fault_slip_rate_vdat_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/verify_samples.py" "$RECIPE_DIR/scripts/selection.tsv" \
  "$DATA_ROOT/downloads/$DATASET_ID/mat" "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  "$RECIPE_DIR/manifest.toml" "$DATA_ROOT" "$DATASET_ID" "$SERIES_ID"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
