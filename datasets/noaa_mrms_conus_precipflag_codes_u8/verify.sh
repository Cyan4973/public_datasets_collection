#!/usr/bin/env bash
# Independently re-derive every sample from the downloaded GRIB2 objects (separate section
# walker and a naive per-byte PNG unfilter) and check index, manifest totals, scope,
# code-table conformance, background semantics and non-degeneracy.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_mrms_conus_precipflag_codes_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"
python3 -I "$RECIPE_DIR/scripts/verify_precipflag.py" "$DATA_ROOT" "$RECIPE_DIR/manifest.toml" "$RECIPE_DIR/scripts/plan.tsv"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
