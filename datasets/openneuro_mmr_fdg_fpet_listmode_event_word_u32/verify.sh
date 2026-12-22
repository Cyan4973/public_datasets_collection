#!/usr/bin/env bash
# Independently re-derive every sample from its downloaded listmode window
# (separate implementation, struct.iter_unpack), compare byte-for-byte, check
# the PETLINK word semantics, non-degeneracy, floors, index fields and the
# manifest totals. Local files only.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="openneuro_mmr_fdg_fpet_listmode_event_word_u32"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/verify_lm.py" --data-root "$DATA_ROOT" \
  --manifest "$RECIPE_DIR/manifest.toml" --pins "$RECIPE_DIR/scripts/pins.tsv"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
