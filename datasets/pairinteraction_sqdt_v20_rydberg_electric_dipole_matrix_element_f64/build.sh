#!/usr/bin/env bash
# Local-only build: decode column `val` of the 8 range-fetched
# matrix_elements_d.parquet members (no network access).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="pairinteraction_sqdt_v20_rydberg_electric_dipole_matrix_element_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
command -v zstd >/dev/null || { echo "FATAL: zstd CLI is required" >&2; exit 1; }

# Synthetic self-tests: the repository parquet reader's own test, then this
# recipe's zip-member / page-shape / independent-verifier round trip.
python3 -I -B "$REPO_ROOT/datasets/hf_guitarset_hexpickup_string_f0_contour_hz_f64/scripts/selftest_gsparquet.py"
python3 -I -B "$RECIPE_DIR/scripts/selftest_sqdt_d.py" "$REPO_ROOT"

python3 -I -B "$RECIPE_DIR/scripts/sqdt_d.py" build \
  --repo-root "$REPO_ROOT" \
  --resources "$RECIPE_DIR/resources.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
