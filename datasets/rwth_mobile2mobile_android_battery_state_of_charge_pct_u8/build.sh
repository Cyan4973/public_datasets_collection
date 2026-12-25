#!/usr/bin/env bash
# Build per-device uint8 state-of-charge samples from the pinned local downloads only
# (release-1 zip + the 204 validated release-2 parquet members).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="rwth_mobile2mobile_android_battery_state_of_charge_pct_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

# Synthetic self-test of the pure-stdlib thrift / RLE / parquet / zstd decoder (no data needed).
python3 -I -B "$RECIPE_DIR/scripts/selftest_minipq.py"

python3 -I -B "$RECIPE_DIR/scripts/rwth_soc.py" build \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/build_stats.json" \
  --members "$RECIPE_DIR/members.tsv" \
  --members-r2 "$RECIPE_DIR/members_r2.tsv"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
