#!/usr/bin/env bash
# Independently re-derive and check the commanded galvo X/Y samples (local files only).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nist_ammt_overhang_x16_xypt_galvo_command_xy_i32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$LOG_DIR" "$DATA_ROOT/filtered/$DATASET_ID"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/selftest.py" "$DATA_ROOT/filtered/$DATASET_ID/selftest"
# Re-check every central directory tail against the pinned members.tsv.
while IFS=$'\t' read -r zname zsize; do
  python3 -I "$RECIPE_DIR/scripts/zipdir.py" check "$RECIPE_DIR/members.tsv" "$zname" "$zsize" \
    "$DATA_ROOT/downloads/$DATASET_ID/zip_tails/$zname.tail"
done < <(awk -F'\t' 'NR > 1 { print $3 "\t" $4 }' "$RECIPE_DIR/members.tsv" | sort -u)
python3 -I "$RECIPE_DIR/scripts/verify.py" "$DATA_ROOT" "$RECIPE_DIR"
echo "[$(date -Is)] verify done"
