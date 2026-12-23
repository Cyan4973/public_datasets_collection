#!/usr/bin/env bash
# Verify pudl_epacems_hourly_unit_so2_mass_lbs_f64 from the pinned local
# downloads only (no network). Re-decodes every selected row group, re-derives
# each emissions-unit-year with an independent per-row walk, flat arrays, a
# counting-sort grouping and a per-unit time argsort, applies the same
# missing-value and unit-year policy as build (only 'Measured' hours with a
# non-null finite so2_mass_lbs; >= 1,000 hours, non-constant, heat-input share,
# median SO2 rate >= 0.01 lb/mmBtu via statistics.median, constant-rate
# persistence < 0.5, no value >= 50% of hours, 0.1-lb lattice share >= 0.95
# via an independent decimal-string test), and compares sample bytes,
# every index field (stored-float64 min/max, zero count, drop counts, rate
# statistics, SHA-256), manifest totals and the acceptance floors; rejects
# constant samples and samples that are >= 50% zeros.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="pudl_epacems_hourly_unit_so2_mass_lbs_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/selftest_cemspq.py"

python3 -I -B "$RECIPE_DIR/scripts/cems.py" verify \
  --resources "$RECIPE_DIR/resources.tsv" \
  --downloads "$DATA_ROOT/downloads/$DATASET_ID/chunks" \
  --data-root "$DATA_ROOT" \
  --index "$DATA_ROOT/index/$DATASET_ID/samples.jsonl" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
