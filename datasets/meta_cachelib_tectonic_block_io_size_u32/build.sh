#!/usr/bin/env bash
# Build one little-endian uint32 io_size sample per pinned 30-minute UTC
# window from the locally downloaded CacheLib storage/202312 windows only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="meta_cachelib_tectonic_block_io_size_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

# Re-run the per-window semantic check on local files (no network).
WIN_DIR="$DATA_ROOT/downloads/$DATASET_ID/windows"
while IFS=$'\t' read -r name label t_start t_end start end etag; do
  [[ "$name" == file ]] && continue
  day=$(date -u -d "@$t_start" +%Y%m%d)
  f="$WIN_DIR/${name%.csv}_${day}T${label}Z.csvwin"
  [[ -f "$f" ]] || { echo "FATAL: missing $f (run download.sh first)" >&2; exit 1; }
  python3 -I "$RECIPE_DIR/scripts/check_window.py" "$f" "$t_start" "$t_end" "$start" "$end" 0.0001
done < "$RECIPE_DIR/scripts/windows.tsv"

python3 -I "$RECIPE_DIR/scripts/build_windows.py" \
  --dataset-id "$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --windows-tsv "$RECIPE_DIR/scripts/windows.tsv" \
  --max-drop-fraction 0.0001

echo "[$(date -Is)] build done dataset=$DATASET_ID"
