#!/usr/bin/env bash
# Verify pudl_vcerare_county_hourly_solar_pv_capacity_factor_f64 from the pinned
# local downloads only (no network). Re-decodes every selected row group,
# re-derives each 2023 place-year by placing values into 8,760 hour slots
# (repeated or missing hours are fatal), applies the same policy as build
# (place-years with a null, NaN/inf or negative value, a constant profile or
# one value >= 80% of hours dropped; exact-duplicate profiles dropped after the
# first in (state, place_name) order), and compares sample bytes, every index
# field (stored-float64 min/max, zero and >1 counts, dropped duplicates,
# SHA-256), manifest totals and the acceptance floors; rejects constant
# samples and samples that are >= 80% zeros.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="pudl_vcerare_county_hourly_solar_pv_capacity_factor_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/selftest_vcepq.py"

python3 -I -B "$RECIPE_DIR/scripts/vce.py" verify \
  --resources "$RECIPE_DIR/resources.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID/chunks" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
