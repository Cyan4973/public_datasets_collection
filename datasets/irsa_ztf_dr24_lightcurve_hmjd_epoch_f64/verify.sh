#!/usr/bin/env bash
# Verify irsa_ztf_dr24_lightcurve_hmjd_epoch_f64 from the pinned local downloads only (no network).
# Re-decodes every pinned hmjd column chunk, re-assembles the lightcurves from their repetition /
# definition levels (same missing-value policy as build: null lists, empty lists and null items
# contribute nothing; non-finite, out-of-range or off-lattice values are fatal), flattens the
# present epochs, compares bytes, checks stored values against the Parquet writer's footer
# statistics, index fields (incl. stored-float64 min/max and SHA-256), manifest totals and
# acceptance floors, and rejects constant, duplicate or degenerate samples.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="irsa_ztf_dr24_lightcurve_hmjd_epoch_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/selftest_ztfpq.py"

python3 -I -B "$RECIPE_DIR/scripts/ztf.py" verify \
  --resources "$RECIPE_DIR/resources.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/ingest_stats.json" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
