#!/usr/bin/env bash
# Build per-region uint8 phyloP100way code samples from local downloads only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ucsc_hg38_phylop100way_wib_conservation_codes_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
SAMPLES_DIR="$DATA_ROOT/samples/$DATASET_ID"
INDEX="$DATA_ROOT/index/$DATASET_ID/samples.jsonl"
STATS="$DATA_ROOT/filtered/$DATASET_ID/build_stats.json"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

for f in phyloP100way.txt.gz wib/chr17.wib.bin wib/chr18.wib.bin wib/chr19.wib.bin \
         wib/chr20.wib.bin wib/chr21.wib.bin wib/chr22.wib.bin; do
  [ -s "$DOWNLOAD_DIR/$f" ] || { echo "FATAL: missing $DOWNLOAD_DIR/$f; run download.sh first" >&2; exit 1; }
done
printf '%s  %s\n' "a685fe2b7f2470e3e8cf7357682a8f34a6b0d7b7048b5acefc57b8d22c4bf650" \
  "$DOWNLOAD_DIR/phyloP100way.txt.gz" | sha256sum --check --status \
  || { echo "FATAL: wiggle table checksum mismatch" >&2; exit 1; }

rm -rf "$SAMPLES_DIR" "$(dirname "$INDEX")"
mkdir -p "$SAMPLES_DIR" "$(dirname "$INDEX")" "$(dirname "$STATS")"

python3 "$RECIPE_DIR/scripts/phylop_wib.py" build \
  --table "$DOWNLOAD_DIR/phyloP100way.txt.gz" \
  --wib-dir "$DOWNLOAD_DIR/wib" \
  --samples-dir "$SAMPLES_DIR" \
  --index "$INDEX" \
  --stats "$STATS" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
