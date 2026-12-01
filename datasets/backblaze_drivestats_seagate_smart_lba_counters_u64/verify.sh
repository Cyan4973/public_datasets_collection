#!/usr/bin/env bash
# Independently re-derive every sample from the fetched members (whole-buffer
# inflate + CRC32, full csv.reader parse, same blank/reject/min-count policy) and
# check bytes, index fields, degeneracy, floors, and manifest totals.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="backblaze_drivestats_seagate_smart_lba_counters_u64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"
python3 -I "$RECIPE_DIR/scripts/verify_samples.py" --data-root "$DATA_ROOT" \
  --members "$RECIPE_DIR/scripts/members.tsv" --manifest "$RECIPE_DIR/manifest.toml"
echo "[$(date -Is)] verify done"
