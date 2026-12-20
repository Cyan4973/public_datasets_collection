#!/usr/bin/env bash
# Build one uint16 15-minute intensity sample per URB detector-month from the
# three locally downloaded monthly ZIPs. No network access; members are
# streamed with zipfile, never extracted to disk.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="madrid_urb_traffic_detector_15min_intensity_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RESOURCES="$RECIPE_DIR/resources.tsv"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

tail -n +2 "$RESOURCES" | while IFS=$'\t' read -r month resource_id size_bytes md5 rest; do
  [ -n "$month" ] || continue
  zip="$DOWNLOAD_DIR/$month.zip"
  if [ ! -f "$zip" ] || [ "$(stat -c %s "$zip")" != "$size_bytes" ] || [ ! -f "$zip.validated" ]; then
    echo "FATAL: $zip missing, incomplete or not validated; run download.sh" >&2
    exit 1
  fi
done
python3 -I "$RECIPE_DIR/scripts/madrid_build.py" --data-root "$DATA_ROOT" --resources "$RESOURCES"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
