#!/usr/bin/env bash
# Independently re-derive every sample from the local prefixes (sequential CDF
# record scan, own decode), re-check the UTC-day cut, missing-value policy,
# skip rules, degeneracy, duplicates, index fields and manifest totals.
# Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="cdaweb_reach_iridium_dosimeter_dose_rate_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
SOURCES_SHA256="9df78f96a9ba0d48b116f492e38de600a4f858c9945c8e1670a41e7096f28eda"
[ "$(sha256sum "$RECIPE_DIR/sources.tsv" | cut -d' ' -f1)" = "$SOURCES_SHA256" ] \
  || { echo "ERROR: sources.tsv does not match its pinned SHA-256" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/selftest.py" > "$LOG_DIR/selftest.verify.log"
tail -1 "$LOG_DIR/selftest.verify.log"
python3 -I "$RECIPE_DIR/scripts/verify_samples.py" --recipe-dir "$RECIPE_DIR" --data-root "$DATA_ROOT"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
