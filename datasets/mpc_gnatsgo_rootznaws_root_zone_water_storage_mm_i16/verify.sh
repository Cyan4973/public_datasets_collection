#!/usr/bin/env bash
# Independently re-derive every sample from the local header + IFD-3 span with
# a separate TIFF reader (scripts/verify_samples.py), byte-compare, re-check the
# stride-8 native-value property against the downloaded IFD-0 tile, and
# re-check the -9999 nodata policy, value bounds, width-honesty share,
# degeneracy, index fields and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mpc_gnatsgo_rootznaws_root_zone_water_storage_mm_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
mkdir -p "$LOG_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

python3 -I "$RECIPE_DIR/scripts/gnatsgo_cog.py" check-rights "$DOWNLOAD_DIR/stac/collection.json"
python3 -I "$RECIPE_DIR/scripts/verify_samples.py" selftest
python3 -I "$RECIPE_DIR/scripts/verify_samples.py" "$RECIPE_DIR" "$DOWNLOAD_DIR" "$DATA_ROOT"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
