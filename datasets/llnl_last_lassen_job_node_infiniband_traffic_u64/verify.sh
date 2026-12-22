#!/usr/bin/env bash
# Independently re-derive every sample (csv.DictReader by column name for the
# allocation table, raw line splitting + struct '<Q' for the node table) and
# check bytes, index, missing-value accounting, month retention, degeneracy
# and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="llnl_last_lassen_job_node_infiniband_traffic_u64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL="$DATA_ROOT/downloads/$DATASET_ID"
NODE_CSV="$DL/final_csm_allocation_node_history.csv"
ALLOC_CSV="$DL/final_csm_allocation_history_hashed.csv"
# Keep in sync with download.sh (pinned Git LFS oids).
NODE_SHA256="d521b564f16141296213bc2dba0382e36579f16a54c490252cf03d462aedeccc"
ALLOC_SHA256="8d2429f034f626ee052e50d11f77ff755191a0b480240842fb188c8a3bb7c190"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

printf '%s  %s\n%s  %s\n' "$NODE_SHA256" "$NODE_CSV" "$ALLOC_SHA256" "$ALLOC_CSV" \
  | sha256sum --check --status || { echo "FATAL: input sha256 mismatch" >&2; exit 1; }
echo "input_checksums=ok"

python3 -I "$RECIPE_DIR/scripts/verify_lassen_ib.py" \
  --node-csv "$NODE_CSV" --alloc-csv "$ALLOC_CSV" --data-root "$DATA_ROOT" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
