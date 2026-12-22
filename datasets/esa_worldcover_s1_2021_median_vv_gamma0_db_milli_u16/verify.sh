#!/usr/bin/env bash
# Independently re-derive every sample with TIFF reader B / decoder B (minimal
# tag lookup, streaming inflate, explicit per-pixel predictor loop), byte-compare
# with the built samples, and re-check span/sample sha256s, the value policy
# (0 = nodata share <= 20%, no single value >= 80%, >= 200 distinct values, not
# constant, no duplicate samples), index rows and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="esa_worldcover_s1_2021_median_vv_gamma0_db_milli_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I -B "$RECIPE_DIR/scripts/selftest_wcs1.py"
python3 -I -B "$RECIPE_DIR/scripts/wcs1.py" verify \
  --data-root "$DATA_ROOT" --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
