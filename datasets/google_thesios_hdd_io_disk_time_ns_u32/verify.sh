#!/usr/bin/env bash
# Independently re-derive both series from the local shards and check bytes,
# index, degeneracy, stray files, floors and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="google_thesios_hdd_io_disk_time_ns_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/verify_samples.py" \
  --dataset-id "$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --shards-tsv "$RECIPE_DIR/scripts/shards.tsv" \
  --manifest "$RECIPE_DIR/manifest.toml" \
  --max-mode-share 0.5 \
  --min-distinct 256

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
