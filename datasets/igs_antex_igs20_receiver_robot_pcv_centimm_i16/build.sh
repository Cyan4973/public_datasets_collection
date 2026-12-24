#!/usr/bin/env bash
# Decode the azimuth-dependent PCV grids of every unique METH ROBOT receiver
# antenna entry of the local pinned igs20_2447.atx.gz into one raw
# little-endian int16 sample per entry. Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="igs_antex_igs20_receiver_robot_pcv_centimm_i16"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
ATX="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID/igs20_2447.atx.gz"
ATX_SHA256="029c63c947218a6239c5006369dfea1d0407f4a6965ee5d3bb2d928a9f0b7e15"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

[[ -s "$ATX" ]] || { echo "FATAL: missing $ATX; run download.sh first" >&2; exit 1; }
printf '%s  %s\n' "$ATX_SHA256" "$ATX" | sha256sum --check --status || {
  echo "FATAL: $ATX SHA-256 mismatch" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/antex.py" selftest
python3 -I "$RECIPE_DIR/scripts/antex.py" build \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" --atx "$ATX"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
