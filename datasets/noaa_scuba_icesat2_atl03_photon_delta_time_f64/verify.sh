#!/usr/bin/env bash
# Independent verification: re-inflate every span (CRC32), re-extract GPS time
# through a different code path (struct.iter_unpack + repack), byte-compare each
# sample, re-check index fields, sha256, stored-float64 min/max, the ATL03
# delta_time signature (granule window, pulse lattice, multi-photon repeats),
# non-degeneracy, floors, the 1 GB cap and the manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_scuba_icesat2_atl03_photon_delta_time_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/scuba.py" verify \
  --download-dir "$DATA_ROOT/downloads/$DATASET_ID" --sources "$RECIPE_DIR/sources.tsv" \
  --data-root "$DATA_ROOT" --recipe-dir "$RECIPE_DIR"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
