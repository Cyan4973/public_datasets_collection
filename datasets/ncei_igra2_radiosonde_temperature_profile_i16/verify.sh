#!/usr/bin/env bash
# Independently re-derive every sample from the downloaded zips (byte-level
# decoder), compare byte-for-byte, and check index fields, pins.tsv (per-station
# sounding/value counts and SHA-256 of the truncated <=2025 output), manifest
# totals, acceptance floors and non-degeneracy.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ncei_igra2_radiosonde_temperature_profile_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/igra2.py" verify --data-root "$DATA_ROOT" \
  --stations "$RECIPE_DIR/stations.tsv" --manifest "$RECIPE_DIR/manifest.toml" \
  --pins "$RECIPE_DIR/pins.tsv"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
