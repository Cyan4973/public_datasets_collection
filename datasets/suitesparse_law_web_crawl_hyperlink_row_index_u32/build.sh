#!/usr/bin/env bash
# Build one little-endian uint32 sample per pinned LAW web-crawl graph from the local tarballs only:
# the 1-based row index of every stored entry of <name>/<name>.mtx in file (column-major) order;
# cnr-2000, in-2004 and eu-2005 complete, the 7 large graphs cut to their first 12,000,000 entries and
# then back to the last complete column. Decoder A in scripts/law_mm.py (zlib + own tar walker).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="suitesparse_law_web_crawl_hyperlink_row_index_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/law_mm.py"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

python3 -I "$TOOL" selftest
python3 -I "$TOOL" check-download --downloads "$DATA_ROOT/downloads/$DATASET_ID"
python3 -I "$TOOL" build \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
