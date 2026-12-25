#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="bossdb_white1986_n2u_celegans_archival_tem_sections_u8"
DL="$DATA_ROOT/downloads/$DATASET_ID"
CHUNK_DIR="$DL/1_1_50"
TABLE="$RECIPE_DIR/scripts/chunks.tsv"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

[ -s "$DL/info.json" ] || { echo "FATAL: missing $DL/info.json; run download.sh first" >&2; exit 1; }
[ -s "$DL/chunk_decoded_sha256.tsv" ] || { echo "FATAL: missing decoded-chunk SHA-256 table; run download.sh first" >&2; exit 1; }
nchunks="$(find "$CHUNK_DIR" -maxdepth 1 \( -name '*.gz' -o -name '*.raw' \) | wc -l | tr -d ' ')"
[ "$nchunks" = "490" ] || { echo "FATAL: expected 490 chunk files in $CHUNK_DIR, found $nchunks" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/n2u_sections.py" selftest --workdir "$DATA_ROOT/filtered/$DATASET_ID/selftest"

python3 -I "$RECIPE_DIR/scripts/n2u_sections.py" build \
  --table "$TABLE" \
  --chunk-dir "$CHUNK_DIR" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/build_stats.json" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
