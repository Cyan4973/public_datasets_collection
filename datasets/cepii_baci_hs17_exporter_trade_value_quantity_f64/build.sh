#!/usr/bin/env bash
# Build exporter-year float64 samples (trade value v in thousand USD, trade
# quantity q in metric tons) from the locally downloaded BACI HS17 V202601
# members. Local files only; see scripts/build_samples.py.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="cepii_baci_hs17_exporter_trade_value_quantity_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

for m in BACI_HS17_Y2019_V202601.csv BACI_HS17_Y2023_V202601.csv country_codes_V202601.csv; do
  if [ ! -s "$DATA_ROOT/downloads/$DATASET_ID/$m.deflate" ] || [ ! -f "$DATA_ROOT/downloads/$DATASET_ID/$m.deflate.ok" ]; then
    echo "FATAL: missing validated download $m.deflate; run download.sh first" >&2
    exit 1
  fi
done

python3 -I "$RECIPE_DIR/scripts/build_samples.py" --data-root "$DATA_ROOT" --pinned "$RECIPE_DIR/members.tsv"
echo "[$(date -Is)] build done dataset=$DATASET_ID"
