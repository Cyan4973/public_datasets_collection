#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_swdi_nexrad_storm_structure_max_dbz_vil_u8"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

for y in 2016 2020 2023; do
  [ -s "$DL/structure-$y.csv.gz" ] || { echo "FATAL: missing $DL/structure-$y.csv.gz; run download.sh" >&2; exit 1; }
done

python3 -I "$RECIPE_DIR/scripts/swdi_build.py" \
  --year-file "2016=$DL/structure-2016.csv.gz" \
  --year-file "2020=$DL/structure-2020.csv.gz" \
  --year-file "2023=$DL/structure-2023.csv.gz" \
  --data-root "$DATA_ROOT"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
