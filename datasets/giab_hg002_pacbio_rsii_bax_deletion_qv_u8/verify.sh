#!/usr/bin/env bash
# Independent verification: a separate HDF5 walker (scripts/verify_samples.py,
# no shared code with the build) re-checks each cell's metadata.xml (HG002,
# P6-C4), re-derives the ZMW selection from NumEvent/HoleStatus/Productivity,
# checks DeletionQV/MergeQV dtype (uint8), dims (== sum NumEvent) and
# chunking, re-slices every selected ZMW and requires byte equality with the
# samples; then checks index rows (value_count == NumEvent, sha256, min/max,
# QV domain 0..100), per-sample non-degeneracy (>= 3 distinct values),
# per-series mode-share bounds and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="giab_hg002_pacbio_rsii_bax_deletion_qv_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/verify_samples.py" --data-root "$DATA_ROOT" \
  --sources "$RECIPE_DIR/sources.tsv" --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
