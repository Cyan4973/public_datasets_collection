#!/usr/bin/env bash
# Build one uint8 EMsoft orientation-similarity-map (OSM, .ctf BC column) raster per
# section from the 51 pinned AM Bench 2022 IN625 EBSD .ctf files (local files only).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="nist_ambench2022_in625_ebsd_dictionary_osm_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/build_osm.py" \
  --data-root "$DATA_ROOT" \
  --sections "$RECIPE_DIR/sections.tsv"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
