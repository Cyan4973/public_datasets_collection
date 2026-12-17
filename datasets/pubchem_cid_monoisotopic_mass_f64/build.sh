#!/usr/bin/env bash
# Build one little-endian float64 monoisotopic-mass sample per complete
# 500,000-CID block of the downloaded CID-Mass.gz prefix (local files only).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="pubchem_cid_monoisotopic_mass_f64"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
PREFIX="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID/CID-Mass.prefix.gz"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

[ -s "$PREFIX" ] || { echo "FATAL: missing $PREFIX; run download.sh first" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/pubchem_mass.py" build \
  --prefix "$PREFIX" \
  --samples-dir "$REPO_ROOT/$DATA_DIR/samples/$DATASET_ID" \
  --index "$REPO_ROOT/$DATA_DIR/index/$DATASET_ID/samples.jsonl" \
  --stats "$REPO_ROOT/$DATA_DIR/filtered/$DATASET_ID/ingest_stats.json" \
  --data-root "$REPO_ROOT/$DATA_DIR" \
  --min-blocks 50 \
  --max-primary-bytes 1000000000

echo "[$(date -Is)] build done dataset=$DATASET_ID"
