#!/usr/bin/env bash
# Independently re-derive every sample from acoustic.zip and check bytes, lattice,
# non-degeneracy, index fields and manifest totals.
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mendeley_kaist_scadas_bearing_microphone_sound_pressure_f64"
SERIES_ID="mic_sound_pressure_pa_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/verify_samples.py" --selftest
python3 -I -B "$RECIPE_DIR/scripts/verify_samples.py" "$DATA_ROOT/downloads/$DATASET_ID/acoustic.zip" \
  "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" "$RECIPE_DIR/manifest.toml" "$DATA_ROOT" \
  "$DATASET_ID" "$SERIES_ID"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
