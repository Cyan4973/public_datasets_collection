#!/usr/bin/env bash
# Independently re-check the build: pinned CRC32/sizes of every local source file, info.yml
# depth_scale/mode for every selected view, byte-identical re-decode of every PNG against the
# stored sample, index fields, sha256 uniqueness, recomputed per-frame statistics, regime gates
# (non-constant, zero fraction <= 0.8, plausible 0.1 mm range, ~10.27-code level lattice), the
# exact sample-directory contents, and manifest sample_count / total_size_bytes.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="cvut_tless_kinect2_tof_depth_frames_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/tless.py" verify --table "$RECIPE_DIR/scripts/members.tsv" \
  --data-root "$DATA_ROOT" --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
