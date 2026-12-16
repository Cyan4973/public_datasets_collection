#!/usr/bin/env bash
# Build: decode REDSHIFTS.COEFF from the locally downloaded redrock files and
# emit one raw little-endian float64 sample (NTARGET x 10, row-major) per file.
# Uses only local files under $DATA_DIR/downloads/<id>/.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="desi_dr1_redrock_template_coeff_f64"
SERIES_ID="desi_redrock_coeff_f64"
PINS="$RECIPE_DIR/pinned_healpix.tsv"
HELPER="$RECIPE_DIR/scripts/redrock_coeff.py"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$HELPER" selftest
if [ ! -f "$DOWNLOAD_DIR/validated.tsv" ]; then
  echo "FATAL: $DOWNLOAD_DIR/validated.tsv missing; run download.sh first" >&2
  exit 1
fi
n_pins=$(($(wc -l < "$PINS") - 1))
n_ok=$(($(wc -l < "$DOWNLOAD_DIR/validated.tsv") - 1))
if [ "$n_pins" != "$n_ok" ]; then
  echo "FATAL: validated.tsv lists $n_ok files, pins list $n_pins" >&2
  exit 1
fi

python3 -I "$HELPER" build --pins "$PINS" --download-dir "$DOWNLOAD_DIR" --data-root "$DATA_ROOT" \
  --dataset-id "$DATASET_ID" --series-id "$SERIES_ID"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
