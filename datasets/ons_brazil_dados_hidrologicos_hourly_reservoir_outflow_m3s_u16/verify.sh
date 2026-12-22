#!/usr/bin/env bash
# verify for ons_brazil_dados_hidrologicos_hourly_reservoir_outflow_m3s_u16;
# independently re-derives every sample from the local parquet files (separate
# value policy and packing), cross-checks three months against the official
# CSV serialization (text + Decimal path, no parquet decoder), and checks
# input pins, index fields, degeneracy and manifest totals. Local files only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ons_brazil_dados_hidrologicos_hourly_reservoir_outflow_m3s_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I -B "$RECIPE_DIR/scripts/selftest_minipq.py"
python3 -I -B "$RECIPE_DIR/scripts/selftest_ons.py"
python3 -I -B "$RECIPE_DIR/scripts/ons_verify.py" --data-root "$DATA_ROOT" \
  --sources "$RECIPE_DIR/sources.tsv" --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
