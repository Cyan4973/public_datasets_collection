#!/usr/bin/env bash
# verify for gwascatalog_gut_microbiome_species_presence_gwas_pvalue_f64 (local files only).
# Re-derives every sample through an independent decode path (gzip.GzipFile +
# struct) and compares bytes, sha256, min/max, counts and manifest totals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="gwascatalog_gut_microbiome_species_presence_gwas_pvalue_f64"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/gwas_pvalue.py" selftest
python3 -I "$RECIPE_DIR/scripts/gwas_pvalue.py" verify \
  --data-root "$DATA_ROOT" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --selection "$RECIPE_DIR/scripts/selected_studies.tsv" \
  --samples-dir "$DATA_ROOT/samples/$DATASET_ID" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/build_stats.json" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
