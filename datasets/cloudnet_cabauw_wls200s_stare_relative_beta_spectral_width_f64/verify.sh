#!/usr/bin/env bash
# Independently re-derive every sample: re-check each source file (size, md5),
# decode it with a second path (links resolved through the HDF5 creation-order
# index instead of the name index; dataspace/datatype/layout read from the raw
# message list; values unpacked with struct instead of array), compare the
# re-packed float64 arrays byte-for-byte with the samples, re-check on the
# STORED values the same missing-value policy as build (no NaN/inf), the
# lattices (beta: x == round(x*1e9)/1e9, x >= 0, no -0.0,
# zero share < 5%; width: x == round(x*100)/100,
# 0 < x <= 10) and degeneracy rules (constant, too few distinct values, mode
# share, duplicate samples), then the index rows and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="cloudnet_cabauw_wls200s_stare_relative_beta_spectral_width_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
python3 -I "$RECIPE_DIR/scripts/wls.py" verify \
  --sources "$RECIPE_DIR/sources.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
