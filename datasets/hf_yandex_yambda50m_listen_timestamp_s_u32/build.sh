#!/usr/bin/env bash
# Build one little-endian uint32 sample per Yambda-50M user (listen timestamps, seconds on
# a 5-s lattice) from the locally stored footer and timestamp column chunk only (no network).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_yandex_yambda50m_listen_timestamp_s_u32"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

for f in footer.bin timestamp.chunk; do
  [ -f "$DL/$f" ] || { echo "ERROR: missing $DL/$f; run download.sh first" >&2; exit 1; }
done

# Synthetic self-test of the pure-stdlib LZ4 / thrift / parquet decoder (no data needed).
python3 -I -B "$RECIPE_DIR/scripts/selftest_yambdapq.py"

python3 -I -B "$RECIPE_DIR/scripts/yambda_ts.py" build \
  --footer "$DL/footer.bin" \
  --chunk "$DL/timestamp.chunk" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
