#!/usr/bin/env bash
# Independently re-check the build: pinned CRC32/sizes of every local source file,
# scene_camera_cam1.json cam_K for every selected frame, byte-identical re-decode of every PNG with an
# independent per-byte reference unfilter (not the build's fast path) against the stored sample, index
# fields, sha256 uniqueness across both series, recomputed per-frame statistics (min/max/mode from the
# stored uint8), per-frame gates (non-constant, >= 64 distinct values, no value >= 80%), per-series
# gates (no value >= 80%, >= 128 distinct values), the exact sample-directory contents, and manifest
# sample_count / total_size_bytes for both series.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="bop_ipd_val_polarization_camera_aolp_dolp_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/ipdpol.py" selftest
python3 -I "$RECIPE_DIR/scripts/ipdpol.py" verify --table "$RECIPE_DIR/scripts/members.tsv" \
  --data-root "$DATA_ROOT" --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
