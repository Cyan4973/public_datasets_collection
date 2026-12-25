#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ncei_icoads_imma1_ship_visual_wave_height_period_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

# Download-side integrity: recorded sha256 of every pinned file.
( cd "$DATA_ROOT/downloads/$DATASET_ID" && sha256sum --quiet -c SHA256SUMS ) \
  || { echo "FATAL: SHA256SUMS check failed" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/icoads_verify.py" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --pinned "$RECIPE_DIR/scripts/pinned_files.tsv" \
  --manifest "$RECIPE_DIR/manifest.toml" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
