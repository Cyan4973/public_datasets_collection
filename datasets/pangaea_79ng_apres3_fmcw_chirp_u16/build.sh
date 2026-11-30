#!/usr/bin/env bash
# Build raw little-endian uint16 ApRES burst samples from the fetched member
# ranges (local files only). See scripts/apres_build.py for the burst parser.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="pangaea_79ng_apres3_fmcw_chirp_u16"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

if [ ! -d "$DATA_ROOT/downloads/$DATASET_ID/ranges" ]; then
  echo "FATAL: no downloaded member ranges; run download.sh first" >&2
  exit 1
fi
python3 -I "$RECIPE_DIR/scripts/apres_zip.py" check-set "$DATA_ROOT/downloads/$DATASET_ID/ranges" "$RECIPE_DIR/members.tsv"
python3 -I "$RECIPE_DIR/scripts/apres_build.py" selftest
python3 -I "$RECIPE_DIR/scripts/apres_build.py" build "$DATA_ROOT" "$RECIPE_DIR"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
