#!/usr/bin/env bash
# Build one little-endian uint32 file_offset_u32 sample per pinned shard from
# the local shards only (disk_time is checked for integrity but not emitted).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="google_thesios_hdd_io_disk_time_ns_u32"
SHARD_DIR="$DATA_ROOT/downloads/$DATASET_ID/shards"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

# Re-check every local shard (size, md5, header, row structure); no network.
while IFS=$'\t' read -r cluster day shard object size md5 gen; do
  [[ "$cluster" == cluster ]] && continue
  f="$SHARD_DIR/${cluster}_${day}_${shard}.csv"
  [[ -f "$f" ]] || { echo "FATAL: missing $f (run download.sh first)" >&2; exit 1; }
  python3 -I "$RECIPE_DIR/scripts/check_shard.py" "$f" "$size" "$md5"
done < "$RECIPE_DIR/scripts/shards.tsv"

python3 -I "$RECIPE_DIR/scripts/build_samples.py" \
  --dataset-id "$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --shards-tsv "$RECIPE_DIR/scripts/shards.tsv"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
