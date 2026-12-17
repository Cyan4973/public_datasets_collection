#!/usr/bin/env bash
# Build one uint8 gc5Base code sample per main chromosome from local downloads only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ucsc_hg38_gc5base_wib_gc_percent_codes_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
SAMPLES_DIR="$DATA_ROOT/samples/$DATASET_ID"
INDEX="$DATA_ROOT/index/$DATASET_ID/samples.jsonl"
STATS="$DATA_ROOT/filtered/$DATASET_ID/build_stats.json"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

[ -s "$DOWNLOAD_DIR/hg38.gc5Base.wig.gz" ] || { echo "FATAL: missing wiggle table; run download.sh first" >&2; exit 1; }
for c in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21 22 X Y; do
  [ -s "$DOWNLOAD_DIR/wib/chr$c.wib.bin" ] || { echo "FATAL: missing $DOWNLOAD_DIR/wib/chr$c.wib.bin; run download.sh first" >&2; exit 1; }
done
printf '%s  %s\n' "63c945a68de779d7b6d621b63fb39c1f4030d2d008f2e4ec4f4739f8c9315412" \
  "$DOWNLOAD_DIR/hg38.gc5Base.wig.gz" | sha256sum --check --status \
  || { echo "FATAL: wiggle table checksum mismatch" >&2; exit 1; }

rm -rf "$SAMPLES_DIR" "$(dirname "$INDEX")"
mkdir -p "$SAMPLES_DIR" "$(dirname "$INDEX")" "$(dirname "$STATS")"

python3 -I "$RECIPE_DIR/scripts/gc5base_wib.py" build \
  --table "$DOWNLOAD_DIR/hg38.gc5Base.wig.gz" \
  --wib-dir "$DOWNLOAD_DIR/wib" \
  --samples-dir "$SAMPLES_DIR" \
  --index "$INDEX" \
  --stats "$STATS" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
