#!/usr/bin/env bash
# Build irsa_ztf_dr24_lightcurve_hmjd_epoch_f64 from the pinned local downloads only (no network).
# Decodes the hmjd column chunk of each of the 50 pinned ZTF DR24 lightcurve Parquet files (one
# field / CCD / quadrant / filter each), keeps every present epoch (definition level 3) and writes
# them in stored order (lightcurve by lightcurve, epochs as published) as little-endian IEEE-754
# float64, bit-exact as stored (one sample per file).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="irsa_ztf_dr24_lightcurve_hmjd_epoch_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

# Synthetic self-test of the pure-stdlib snappy / RLE / thrift / nested parquet DOUBLE decoding.
python3 -I -B "$RECIPE_DIR/scripts/selftest_ztfpq.py"

python3 -I -B "$RECIPE_DIR/scripts/ztf.py" build \
  --resources "$RECIPE_DIR/resources.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
