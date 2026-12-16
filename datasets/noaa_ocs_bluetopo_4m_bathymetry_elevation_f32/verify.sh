#!/usr/bin/env bash
# Verify: local files only. See README.md and scripts/bluetopo.py (verify).
# Re-runs the self-test, then for every pinned tile re-checks size and SHA-256,
# re-derives the Elevation raster with an independent decode path (streaming
# zlib.decompressobj, memoryview uint32 striding, absolute-coordinate row
# placement) and requires byte equality with the emitted sample, spot-checks 64
# random pixels from struct-unpacked interleaved triples, recomputes NaN /
# valid counts and float32 min/max and compares them with the producer's GDAL
# band-1 statistics (STATISTICS_VALID_PERCENT, MINIMUM, MAXIMUM pinned in
# sources.tsv), and re-checks index fields, manifest totals and the
# non-degeneracy rules.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_ocs_bluetopo_4m_bathymetry_elevation_f32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/bluetopo.py" selftest
python3 -I "$RECIPE_DIR/scripts/bluetopo.py" verify --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
