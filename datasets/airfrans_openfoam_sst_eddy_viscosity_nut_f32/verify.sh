#!/usr/bin/env bash
# Independently re-derive every AirfRANS nut sample from the local prefixes
# (full inflate of the prefix, tag scan, quantum-wise base64 decoding that
# tolerates the separately padded block header), byte-compare it with the
# emitted sample, recompute every index field (min/max from the stored float32
# values, zero/negative/distinct counts, sha256), and reject non-finite,
# out-of-guard, constant, low-diversity or duplicate fields and
# manifest/realized mismatches.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="airfrans_openfoam_sst_eddy_viscosity_nut_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/airfrans_nut.py" selftest
python3 -I "$RECIPE_DIR/scripts/airfrans_nut.py" verify \
  --selection "$RECIPE_DIR/selection.tsv" \
  --download-dir "$DOWNLOAD_DIR" \
  --data-root "$DATA_ROOT" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
