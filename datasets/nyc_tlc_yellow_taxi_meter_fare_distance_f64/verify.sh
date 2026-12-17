#!/usr/bin/env bash
# Verify nyc_tlc_yellow_taxi_meter_fare_distance_f64: re-decode every month's
# column chunks from the downloads, require byte equality with each sample,
# re-check the index (counts, nulls, sha256, min/max from the stored doubles,
# distinct counts), footer statistics, the 0.01 lattice, non-degeneracy, the
# exact (series, month) sample set, the manifest sample_count /
# total_size_bytes, and the 1 GB primary cap.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nyc_tlc_yellow_taxi_meter_fare_distance_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/tlc.py" verify "$RECIPE_DIR/resources.tsv" "$DATA_ROOT" "$DATASET_ID" "$RECIPE_DIR/manifest.toml"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
