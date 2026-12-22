#!/usr/bin/env bash
# Build one uint8 ITYPE sample per XRISM Resolve cleaned event file from the
# local files downloaded by download.sh. Local files only.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="heasarc_xrism_resolve_cleaned_event_itype_grade_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1

echo "[$(date -Is)] build start dataset=$DATASET_ID"
python3 -I -B "$RECIPE_DIR/scripts/xrism_cl.py" selftest
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
if [[ -s "$DL_DIR/SHA256SUMS" ]]; then
  ( cd "$DL_DIR" && sha256sum -c --quiet SHA256SUMS )
else
  echo "FATAL: $DL_DIR/SHA256SUMS missing; run download.sh first"; exit 1
fi
python3 -I -B "$RECIPE_DIR/scripts/build.py" "$RECIPE_DIR" "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
