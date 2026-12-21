#!/usr/bin/env bash
# Build per-section uint16 milli-unit phastCons124way samples from local downloads only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ucsc_dm6_phastcons124way_wigfix_posterior_milli_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
SAMPLES_DIR="$DATA_ROOT/samples/$DATASET_ID"
INDEX="$DATA_ROOT/index/$DATASET_ID/samples.jsonl"
STATS="$DATA_ROOT/filtered/$DATASET_ID/build_stats.json"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

while read -r chrom size md5; do
  f="$DOWNLOAD_DIR/$chrom.phastCons124way.wigFix.gz"
  [ -s "$f" ] || { echo "FATAL: missing $f; run download.sh first" >&2; exit 1; }
  [ "$(wc -c < "$f" | tr -d ' ')" = "$size" ] || { echo "FATAL: $f size mismatch" >&2; exit 1; }
  [ "$(md5sum "$f" | cut -d' ' -f1)" = "$md5" ] || { echo "FATAL: $f md5 mismatch" >&2; exit 1; }
done <<'EOF'
chr2L 22096471 6f911a3a245f91f7c4b2ed020831c382
chr2R 22225648 8ed131320fab5c644cb10cf257218424
chr3L 24987773 9d9bde39600261d7bc33eafaed58066f
chr3R 28777304 bb79c9152704245f58e6c19f09649743
chr4 1337207 96b51e38425767c49aa416f6a8b4e6d2
chrX 22751147 c95a243afe22468cb8f7db8010a84578
chrY 1987386 231b27dc95473e4c8f445b7e71d1f97b
EOF
echo "inputs_ok"

rm -rf "$SAMPLES_DIR" "$(dirname "$INDEX")"
mkdir -p "$SAMPLES_DIR" "$(dirname "$INDEX")" "$(dirname "$STATS")"

python3 -I "$RECIPE_DIR/scripts/wigfix_phastcons.py" selftest
python3 -I "$RECIPE_DIR/scripts/wigfix_phastcons.py" build \
  --downloads "$DOWNLOAD_DIR" \
  --samples-dir "$SAMPLES_DIR" \
  --index "$INDEX" \
  --stats "$STATS" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
