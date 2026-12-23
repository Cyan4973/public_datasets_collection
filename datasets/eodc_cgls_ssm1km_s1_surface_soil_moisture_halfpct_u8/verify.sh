#!/usr/bin/env bash
# Verify: local files only. Re-runs the decoder self-test, then re-derives
# every pinned tile-day from its local COG (size, MD5, SHA-256 re-checked),
# re-applies the same content rule with an independent histogram
# implementation (bytes.count per code), requires that exactly the passing
# tile-days were emitted and are byte-identical to the re-decoded raster,
# cross-checks every 10th object with an independent bit-serial LZW decoder,
# re-checks all index fields, rejects constant/duplicate rasters and
# undocumented codes, and checks the manifest sample_count/total_size_bytes
# against the realized output (scripts/ssm.py verify).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="eodc_cgls_ssm1km_s1_surface_soil_moisture_halfpct_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/ssm.py" selftest
python3 -I "$RECIPE_DIR/scripts/ssm.py" verify --data-dir "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
