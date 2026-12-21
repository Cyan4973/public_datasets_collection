#!/usr/bin/env bash
# Build irsa_neowiser_single_exposure_w1_profile_flux_f64 from the pinned local downloads only
# (no network). Decodes the w1flux column chunk of each of the 66 pinned NEOWISE-R leaf Parquet
# files (6 HEALPix k5 pixels x survey years 1-11), drops null w1flux rows, and writes the
# remaining values in published row order as little-endian IEEE-754 float64, bit-exact as
# stored (one sample per file).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="irsa_neowiser_single_exposure_w1_profile_flux_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

# Synthetic self-test of the pure-stdlib snappy / RLE / thrift / parquet DOUBLE decoding.
python3 -I -B "$RECIPE_DIR/scripts/selftest_neopq.py"

python3 -I -B "$RECIPE_DIR/scripts/neowise.py" build \
  --resources "$RECIPE_DIR/resources.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
