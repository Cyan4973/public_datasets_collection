#!/usr/bin/env bash
# Independently re-derive and check every CADICA sample: one streaming pass
# over the bulk zip with a hand-written outer parser and inner local-header
# walker (reader B), independent selection re-derivation, PNG decoder B,
# byte-compare of every sample, every index field, sample directory contents
# and the manifest counts.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mendeley_cadica_siemens_artis_zee_coronary_angiography_cine_frames_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -B "$RECIPE_DIR/scripts/selftest.py"
python3 -B "$RECIPE_DIR/scripts/cadica_verify.py" "$DATA_ROOT" "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
