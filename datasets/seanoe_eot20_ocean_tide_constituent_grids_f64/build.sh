#!/usr/bin/env bash
# Build one float64 amplitude grid sample per EOT20 tidal constituent from the
# local inner zip written by download.sh (no network access).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="seanoe_eot20_ocean_tide_constituent_grids_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

INNER="$DATA_ROOT/downloads/$DATASET_ID/ocean_tides.zip"
if [ ! -s "$INNER" ]; then
  echo "FATAL: missing $INNER; run download.sh first" >&2
  exit 1
fi

python3 "$RECIPE_DIR/scripts/selftest_eot20.py"
python3 "$RECIPE_DIR/scripts/eot20_build.py" \
  --inner "$INNER" \
  --data-root "$DATA_ROOT" \
  --stats "$DATA_ROOT/filtered/$DATASET_ID/build_stats.json"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
