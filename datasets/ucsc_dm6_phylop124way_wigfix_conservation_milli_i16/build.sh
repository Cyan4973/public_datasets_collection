#!/usr/bin/env bash
# Build per-section int16 milli-unit phyloP124way samples from local downloads only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ucsc_dm6_phylop124way_wigfix_conservation_milli_i16"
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
  f="$DOWNLOAD_DIR/$chrom.phyloP124way.wigFix.gz"
  [ -s "$f" ] || { echo "FATAL: missing $f; run download.sh first" >&2; exit 1; }
  [ "$(wc -c < "$f" | tr -d ' ')" = "$size" ] || { echo "FATAL: $f size mismatch" >&2; exit 1; }
  [ "$(md5sum "$f" | cut -d' ' -f1)" = "$md5" ] || { echo "FATAL: $f md5 mismatch" >&2; exit 1; }
done <<'EOF'
chr2L 48601383 9625ddd4fd8f87ad5ae0939c94562812
chr2R 47210354 181e671e35bed1899b8474146d842a7a
chr3L 53965058 d2f9c2c04e49153ea1790da997d59a30
chr3R 63183756 d72a07cb05118a668447efa524c9c919
chr4 2538591 3a87f61a2ee9121dae0fa8470a3fc09e
chrX 47607668 37d57e0a6d510d0ca6e6775c63634ccc
chrY 3319184 3b58a044bd17095840d67742372033e3
EOF
echo "inputs_ok"

rm -rf "$SAMPLES_DIR" "$(dirname "$INDEX")"
mkdir -p "$SAMPLES_DIR" "$(dirname "$INDEX")" "$(dirname "$STATS")"

python3 -I "$RECIPE_DIR/scripts/wigfix_phylop.py" build \
  --downloads "$DOWNLOAD_DIR" \
  --samples-dir "$SAMPLES_DIR" \
  --index "$INDEX" \
  --stats "$STATS" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
