#!/usr/bin/env bash
# Verify irsa_neowiser_single_exposure_w1_profile_flux_f64 from the pinned local downloads only
# (no network). Re-decodes every pinned w1flux column chunk, re-selects the non-null rows via
# the definition levels (same missing-value policy as build: null w1flux dropped, non-finite
# values fatal), compares bytes, checks stored values against the Parquet writer's footer
# statistics (null_count, min_value, max_value), index fields (incl. stored-float64 min/max and
# SHA-256), manifest totals and acceptance floors, and rejects constant, duplicate or
# degenerate samples.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="irsa_neowiser_single_exposure_w1_profile_flux_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/selftest_neopq.py"

python3 -I -B "$RECIPE_DIR/scripts/neowise.py" verify \
  --resources "$RECIPE_DIR/resources.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
