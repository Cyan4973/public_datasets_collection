#!/usr/bin/env bash
# Verify the SLXI intensity samples: index/file integrity, pinned tile scope,
# full re-decode from the local SRF prefixes, plausibility/degeneracy checks,
# and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="ena_prjeb2221_illumina_gaii_srf_slxi_intensity_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
WORKERS="${WORKERS:-16}"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/verify_samples.py" "$DATA_ROOT" "$DATASET_ID" \
  "$RECIPE_DIR/tiles.tsv" "$RECIPE_DIR/manifest.toml" "$WORKERS"
echo "[$(date -Is)] verify done"
