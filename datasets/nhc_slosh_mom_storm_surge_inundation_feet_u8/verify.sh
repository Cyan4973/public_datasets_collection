#!/usr/bin/env bash
# Verify: local files only. Re-runs the decoder self-test, then for every
# sample: re-checks index fields and SHA-256, recounts codes from the emitted
# bytes (only 1..21 allowed: 255 nodata and 100 not-mapped must be absent),
# re-decodes the pinned raster from its zip and requires byte equality,
# requires the per-code counts to equal the producer's .tif.aux.xml HistCounts
# and .tif.vat.dbf Count column, cross-checks up to 200 non-trivial tiles per
# raster with an independent bit-serial LZW decoder, and rejects degenerate
# samples (< 10,000 cells, < 4 distinct codes, mode share >= 0.95), duplicate
# samples, near-identical consecutive categories, a median below 1,000 values
# and totals that differ from manifest.toml (scripts/slosh.py verify).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nhc_slosh_mom_storm_surge_inundation_feet_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/slosh.py" selftest
python3 -I "$RECIPE_DIR/scripts/slosh.py" verify --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
