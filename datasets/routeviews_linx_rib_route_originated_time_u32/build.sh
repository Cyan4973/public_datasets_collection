#!/usr/bin/env bash
# Build one uint32 Originated-Time sample per pinned RIB prefix from local downloads.
# Resumable per sample; parallel across files (BUILD_JOBS, default 16).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="routeviews_linx_rib_route_originated_time_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

# parser self-test on synthetic truncated multi-block MRT streams (both decoders)
python3 -I "$RECIPE_DIR/scripts/linx_mrt.py" selftest

python3 -I "$RECIPE_DIR/scripts/linx_mrt.py" build \
  --manifest "$RECIPE_DIR/manifest.toml" \
  --data-root "$DATA_ROOT" \
  --jobs "${BUILD_JOBS:-0}"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
