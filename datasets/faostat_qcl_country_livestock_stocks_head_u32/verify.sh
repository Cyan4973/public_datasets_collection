#!/usr/bin/env bash
# Independently re-derive every sample (bytes regex over the zip stream, no
# csv module) and check bytes, index fields, row policy, degeneracy, manifest
# totals and repository floors.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="faostat_qcl_country_livestock_stocks_head_u32"
ZIP="$DATA_ROOT/downloads/$DATASET_ID/Production_Crops_Livestock_E_All_Data_(Normalized).zip"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

[ -f "$ZIP" ] || { echo "FATAL: missing $ZIP; run download.sh" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/verify_faostat.py" --zip "$ZIP" --data-root "$DATA_ROOT" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
