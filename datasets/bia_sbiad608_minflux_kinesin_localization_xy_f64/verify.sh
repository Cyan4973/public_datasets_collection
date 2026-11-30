#!/usr/bin/env bash
# Independently re-derive every S-BIAD608 MINFLUX sample from the local zips
# and check bytes, counts, ranges, non-degeneracy, index and manifest totals.
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="bia_sbiad608_minflux_kinesin_localization_xy_f64"
SERIES_ID="minflux_localization_xy_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/verify_samples.py" "$RECIPE_DIR/scripts/members.tsv" \
  "$DATA_ROOT/downloads/$DATASET_ID" "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  "$DATA_ROOT/filtered/$DATASET_ID/build_stats.json" "$RECIPE_DIR/manifest.toml" "$DATA_ROOT" \
  "$DATASET_ID" "$SERIES_ID"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
