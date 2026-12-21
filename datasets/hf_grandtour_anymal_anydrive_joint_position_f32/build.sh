#!/usr/bin/env bash
# Build float32 ANYdrive joint-position samples (one per mission x actuator) from local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_grandtour_anymal_anydrive_joint_position_f32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/selftest_decoder.py"
[ -s "$DATA_ROOT/downloads/$DATASET_ID/ranges_sha256.tsv" ] || { echo "FATAL: downloads incomplete; run download.sh" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/validate_download.py" "$RECIPE_DIR/missions.tsv" "$DATA_ROOT/downloads/$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/build.py" "$DATA_ROOT" "$RECIPE_DIR"
echo "[$(date -Is)] build done"
