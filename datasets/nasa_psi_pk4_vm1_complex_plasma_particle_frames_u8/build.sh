#!/usr/bin/env bash
# Build the PK-4 VM1 particle-frame samples from the local probe chunks only
# (see scripts/build_frames.py for the screen and the per-clip cap).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="nasa_psi_pk4_vm1_complex_plasma_particle_frames_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
[ -d "$DATA_ROOT/downloads/$DATASET_ID" ] || { echo "FATAL: run download.sh first" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/pk4avi.py" selftest
python3 -I "$RECIPE_DIR/scripts/build_frames.py" "$RECIPE_DIR" "$DATA_ROOT"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
