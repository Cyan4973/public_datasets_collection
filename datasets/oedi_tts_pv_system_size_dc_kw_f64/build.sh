#!/usr/bin/env bash
# Build oedi_tts_pv_system_size_dc_kw_f64 from local files only: decode the
# downloaded pv_system_size_dc column chunk of each pinned state file and
# write one little-endian float64 sample per state (stored Parquet DOUBLE
# bits, file row order, values <= 0 -- the -1 missing code -- and nulls
# dropped and counted), plus index/<id>/samples.jsonl.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="oedi_tts_pv_system_size_dc_kw_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

while IFS=$'\t' read -r state key size etag flen fsha nrows nrg chunk_b; do
  case "$state" in ''|'#'*) continue ;; esac
  mark="$DOWNLOAD_DIR/$state/.complete"
  if [ ! -f "$mark" ] || [ "$(cat "$mark")" != "$state $etag $fsha $chunk_b" ]; then
    echo "ERROR: $state is not downloaded (run download.sh first)"; exit 1
  fi
done < "$RECIPE_DIR/resources.tsv"

rm -rf "$DATA_ROOT/samples/$DATASET_ID" "$DATA_ROOT/index/$DATASET_ID"
python3 -I -B "$RECIPE_DIR/scripts/tts.py" build "$RECIPE_DIR/resources.tsv" "$DATA_ROOT" "$DATASET_ID"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
