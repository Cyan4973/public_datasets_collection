#!/usr/bin/env bash
# Build one uint8 IPv6 prefix-length sample per RIB snapshot from local downloads.
# Resumable per sample; parallel across files (BUILD_JOBS, default = #files).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="routeviews_rv6_rib_ipv6_prefix_length_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/rv6_mrt.py" selftest
python3 -I "$RECIPE_DIR/scripts/rv6_mrt.py" build \
  --manifest "$RECIPE_DIR/manifest.toml" \
  --data-root "$DATA_ROOT" \
  --jobs "${BUILD_JOBS:-0}"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
