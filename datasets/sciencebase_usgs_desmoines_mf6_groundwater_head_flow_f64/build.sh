#!/usr/bin/env bash
# Local-only build: decode MODFLOW 6 head/budget binaries from the downloaded
# archives into raw little-endian float64 samples plus samples.jsonl.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="sciencebase_usgs_desmoines_mf6_groundwater_head_flow_f64"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

for f in model.zip output.zip; do
  [ -s "$DL/$f" ] || { echo "FATAL: missing $DL/$f; run download.sh first" >&2; exit 1; }
done

# Sentinel policy (shared with verify.sh): inactive cells are exactly
# HNOFLO=1e30 and are dropped by the IDOMAIN>0 projection; dry cells keep the
# MODFLOW 6 HDRY=-1e30 value as stored. FLOW-JA-FACE is emitted unmodified.
python3 -I "$RECIPE_DIR/scripts/mf6_build.py" \
  --output-zip "$DL/output.zip" \
  --model-zip "$DL/model.zip" \
  --data-root "$DATA_ROOT" \
  --extract-dir "$DATA_ROOT/extracted/$DATASET_ID" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --hds-name output__dmww_tr6.hds \
  --cbb-name output__dmww_tr6.cbb \
  --expected-active 207847 \
  --flow-snapshots 24 \
  --primary-budget 900000000

echo "[$(date -Is)] build done dataset=$DATASET_ID"
