#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="sg15_oncvpsp_upf_beta_projector_f64"
ARCHIVE="$DATA_ROOT/downloads/$DATASET_ID/sg15_oncv_upf_2020-02-06.tar.gz"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

if [ ! -s "$ARCHIVE" ]; then
  echo "FATAL: missing $ARCHIVE; run download.sh first" >&2
  exit 1
fi

PYTHONDONTWRITEBYTECODE=1 python3 "$RECIPE_DIR/scripts/sg15_upf.py" build \
  --archive "$ARCHIVE" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
