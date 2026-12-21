#!/usr/bin/env bash
# Build uint16 per-cell BMS voltage samples (one per complete vehicle-day,
# frame-major 102 cells per 10 s frame) from the local byte windows only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_batterydigitaltwin_lfp_ev_bms_cell_voltage_mv_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
WINDOWS_TSV="${WINDOWS_TSV:-$RECIPE_DIR/scripts/windows.tsv}"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID data_root=$DATA_ROOT"

grep -qx "license: apache-2.0" "$DOWNLOAD_DIR/README.md" \
  || { echo "FATAL: missing README.md license front matter (run download.sh first)" >&2; exit 1; }
while IFS=$'\t' read -r vehicle fname fsize lfs offset wlen wsha; do
  case "$vehicle" in ''|'#'*) continue ;; esac
  f="$DOWNLOAD_DIR/windows/vehicle$vehicle.window.csv"
  [ -f "$f" ] && [ "$(stat -c %s "$f")" = "$wlen" ] || { echo "FATAL: missing or short $f" >&2; exit 1; }
  if [ "$wsha" != "-" ]; then
    printf '%s  %s\n' "$wsha" "$f" | sha256sum --check --status || { echo "FATAL: sha256 mismatch $f" >&2; exit 1; }
  fi
done < "$WINDOWS_TSV"
echo "inputs ok"

python3 -I "$RECIPE_DIR/scripts/build_cells.py" \
  --dataset-id "$DATASET_ID" \
  --data-root "$DATA_ROOT" \
  --windows "$WINDOWS_TSV" \
  --min-frames 360 \
  --min-distinct 20 \
  --max-top-share 0.5

echo "[$(date -Is)] build done dataset=$DATASET_ID"
