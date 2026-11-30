#!/usr/bin/env bash
# Decode channel 1 (electroglottograph) of every orig/arctic_*.wav in the
# local WAVEGG zip into one little-endian int16 sample per utterance.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="cmu_arctic_bdl_egg_laryngograph_i16"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start candidate=$CANDIDATE_ID"

python3 -I "$RECIPE_DIR/scripts/egg.py" \
  --download-dir "$DATA_DIR/downloads/$CANDIDATE_ID" \
  --data-root "$DATA_DIR"

echo "[$(date -Is)] build done candidate=$CANDIDATE_ID"
