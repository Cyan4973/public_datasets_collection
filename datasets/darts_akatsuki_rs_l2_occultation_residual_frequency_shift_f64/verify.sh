#!/usr/bin/env bash
# Independent re-decode of every selected table (own regex label reader,
# whitespace tokenisation cross-checked against the label byte slice and
# against observed - predicted), same keep rule, byte comparison of every
# sample, selection.tsv and index rows, download checksums, degeneracy guards,
# floors and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="darts_akatsuki_rs_l2_occultation_residual_frequency_shift_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/verify_akatsuki.py" --repo-root "$REPO_ROOT" \
  --data-dir "$DATA_DIR" --products "$RECIPE_DIR/products.tsv" \
  --volumes "$RECIPE_DIR/volumes.tsv" --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
