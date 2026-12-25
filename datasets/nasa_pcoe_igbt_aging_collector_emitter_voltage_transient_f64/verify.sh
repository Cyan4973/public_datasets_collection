#!/usr/bin/env bash
# Verify (independently re-derive and compare) NASA PCoE IGBT aging collector-emitter voltage transients from the local archive only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pcoe_igbt_aging_collector_emitter_voltage_transient_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
ZIP_PATH="$DATA_ROOT/downloads/$DATASET_ID/IGBTAgingData_04022009.zip"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

if [ ! -f "$ZIP_PATH" ] || [ "$(stat -c %s "$ZIP_PATH")" != "240501751" ]; then
  echo "FATAL: missing or incomplete $ZIP_PATH; run download.sh first" >&2
  exit 1
fi

python3 -I -B "$RECIPE_DIR/scripts/igbt_transients.py" verify \
  --source "$ZIP_PATH" \
  --data-root "$DATA_ROOT" \
  --manifest "$RECIPE_DIR/manifest.toml"

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
