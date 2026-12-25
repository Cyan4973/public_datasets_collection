#!/usr/bin/env bash
# Independently re-derive every sample from the local bundles (plain line
# splitting, integer fixed-point / 1e6 instead of float(), exact-integer RPM
# definition check), compare bytes, hashes and index statistics, and reject
# degenerate output or manifest/realized mismatches.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gdc_tcga_mirnaseq_mirna_reads_per_million_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/mirna_rpm.py" verify \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" \
  --sources "$RECIPE_DIR/sources.tsv" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
