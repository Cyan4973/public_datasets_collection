#!/usr/bin/env bash
# Independently re-check every sample against the shuffled chunk bytes of its
# source FRP_in.nc (creation-order link lookup, own chunk B-tree read,
# streaming inflate, byte-lane comparison; no code shared with frp.py beyond
# the h5lite metadata walk), re-apply the missing-value policy (every value
# finite and > 0), recompute statistics and Day_night counts, and check index
# rows, build summary and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mpc_sentinel3_slstr_frp_fire_pixel_f1_radiance_bt_mir_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"
export PYTHONDONTWRITEBYTECODE=1

python3 "$RECIPE_DIR/scripts/verify_frp.py" --data-root "$DATA_ROOT" --manifest "$RECIPE_DIR/manifest.toml" \
  --plan "$RECIPE_DIR/granules.tsv"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
