#!/usr/bin/env bash
# Build one uint32 POS sample per rice nuclear chromosome (1-12) from the local
# pinned Ensembl Plants release-63 VCF only (no network).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ensemblplants_rel63_oryza_sativa_eva_vcf_variant_pos_u32"
SERIES_ID="variant_pos_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
SAMPLES_DIR="$DATA_ROOT/samples/$DATASET_ID"
INDEX="$DATA_ROOT/index/$DATASET_ID/samples.jsonl"
STATS="$DATA_ROOT/filtered/$DATASET_ID/build_stats.json"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/vcfpos.py"
TABLE="$RECIPE_DIR/scripts/chromosomes.tsv"
VCF="$DOWNLOAD_DIR/oryza_sativa.vcf.gz"
CSI="$DOWNLOAD_DIR/oryza_sativa.vcf.gz.csi"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

for f in "$VCF" "$CSI" "$DOWNLOAD_DIR/CHECKSUMS"; do
  [ -s "$f" ] || { echo "FATAL: missing $f; run download.sh first" >&2; exit 1; }
done
[ "$(wc -c < "$VCF" | tr -d ' ')" = "652908254" ] || { echo "FATAL: VCF size drift" >&2; exit 1; }
[ "$(sha256sum "$VCF" | awk '{print $1}')" = "14a542d6d2a3c9506b432ee80ed089db8682eca87bf9e282360b8cd5372a2474" ] || { echo "FATAL: VCF sha256 drift" >&2; exit 1; }
[ "$(sha256sum "$CSI" | awk '{print $1}')" = "b3ebf2324ce7706fd9d919de26c972c6ce70a4357086ef563be1f5937602760a" ] || { echo "FATAL: CSI sha256 drift" >&2; exit 1; }

python3 -I "$TOOL" selftest
python3 -I "$TOOL" check-checksums --checksums "$DOWNLOAD_DIR/CHECKSUMS"
python3 -I "$TOOL" check-csi --csi "$CSI" --table "$TABLE"
python3 -I "$TOOL" check-header --vcf "$VCF"

rm -rf "$SAMPLES_DIR" "$(dirname "$INDEX")"
mkdir -p "$SAMPLES_DIR" "$(dirname "$INDEX")" "$(dirname "$STATS")"

python3 -I "$TOOL" build \
  --vcf "$VCF" \
  --table "$TABLE" \
  --samples-dir "$SAMPLES_DIR" \
  --index "$INDEX" \
  --stats "$STATS" \
  --data-root "$DATA_ROOT" \
  --dataset-id "$DATASET_ID" \
  --series-id "$SERIES_ID" \
  --expect-dropped 0

echo "[$(date -Is)] build done dataset=$DATASET_ID"
