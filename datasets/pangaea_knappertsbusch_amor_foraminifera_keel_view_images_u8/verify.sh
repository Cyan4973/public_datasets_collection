#!/usr/bin/env bash
# Verify: re-check archive checksums, independently re-derive every sample from the TIFF members,
# compare bytes, index fields and manifest totals, and reject constant or degenerate images.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="pangaea_knappertsbusch_amor_foraminifera_keel_view_images_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"
(cd "$DOWNLOAD_DIR" && sha256sum -c --quiet SHA256SUMS)
# verify_samples.py also compares every archive with its whole-file sha256 pin in scripts/selection.tsv.
python3 -I "$RECIPE_DIR/scripts/verify_samples.py" "$DATA_ROOT" "$RECIPE_DIR/manifest.toml" "$RECIPE_DIR/scripts/selection.tsv"
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
