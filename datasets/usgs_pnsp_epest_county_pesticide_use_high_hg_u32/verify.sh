#!/usr/bin/env bash
# Independently re-derive every annual sample (splitlines + rsplit parsing,
# integer string arithmetic for kg -> hg, same California-drop and blank-HIGH
# policy) and check bytes, index fields, the 21-year set, degeneracy, fill,
# u32 headroom use, floors and manifest totals.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usgs_pnsp_epest_county_pesticide_use_high_hg_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"
python3 -I "$RECIPE_DIR/scripts/verify_epest.py" --data-root "$DATA_ROOT" --manifest "$RECIPE_DIR/manifest.toml"
echo "[$(date -Is)] verify done"
