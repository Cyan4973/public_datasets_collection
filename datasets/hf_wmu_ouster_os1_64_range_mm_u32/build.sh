#!/usr/bin/env bash
# Decode the 47 pinned range_mm column chunks (local files only) into one raw
# little-endian uint32 sample per Ouster scan (65,536 values, 1024 azimuth
# columns x 64 beams, source order) plus index/<id>/samples.jsonl.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_wmu_ouster_os1_64_range_mm_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

for f in README.md chunk_sha256.tsv; do
  if [ ! -s "$DOWNLOAD_DIR/$f" ]; then
    echo "FATAL: missing $DOWNLOAD_DIR/$f; run download.sh first" >&2
    exit 1
  fi
done

python3 -I "$RECIPE_DIR/scripts/selftest_owpq.py"
python3 -I "$RECIPE_DIR/scripts/ouster_range.py" check-readme "$DOWNLOAD_DIR/README.md"
python3 -I "$RECIPE_DIR/scripts/ouster_range.py" build "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
